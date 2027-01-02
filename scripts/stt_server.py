#!/usr/bin/env python3
"""Loopback speech-to-text service — the engine half of the audio-archive plan.

The archive pipeline (plans/2027-01-02-audio-archive-pipeline.md, P1) wants
recordings — meetings, calls, voice memos — transcribed on the deployment, not
shipped to a cloud STT API. This service holds SenseVoice-Small (int8 ONNX,
via sherpa-onnx) and silero-vad warm in RAM behind a small HTTP surface, so the
gateway's event loop never blocks on audio and the failure domain stays
isolated, exactly like ``scripts/embedding_server.py`` does for embeddings.

    GET  /health
        -> {"ok": true, "model": ..., "revision": ..., "loaded": true,
            "vad": true}

    POST /v1/transcribe
        JSON:    {"path": "/abs/file.wav", "language": "auto", "use_itn": true}
        or raw:  WAV/PCM body (RIFF is sniffed; anything else is treated as
                 s16le 16 kHz mono) with ?language=&use_itn= query params
        -> {"text": "...", "segments": [{"start_s": 0.0, "end_s": 4.2,
            "text": "...", "lang": "en", "emotion": "...", "event": "..."}],
            "elapsed_s": 0.31, "model": ..., "duration_s": 4.2}

SenseVoice is a **batch** encoder — there is no streaming variant — so long
input is segmented by silero-vad before inference (utterance boundaries, capped
at ``--max-segment-seconds``); each segment is decoded independently and the
per-segment language/emotion/event tags SenseVoice emits are reported per
segment rather than flattened into the text.

Design constraints that are not incidental:

* **Loopback by default.** Binding 127.0.0.1 keeps the model off the network
  even if a firewall rule is wrong; there is no auth here precisely because
  there is no remote listener to authenticate.
* **The weights are pinned by what's on disk.** ``--model-dir`` points at a
  downloaded model directory; ``/health`` reports the resolved directory plus
  the SHA-256 of the model file that is actually loaded, so a transcript can be
  tied to the exact weights that produced it. A model swap is a deliberate act
  (edit the unit file, redeploy), never a restart pulling new weights.
* **A bad ``language`` hint is refused**, not quietly ignored. SenseVoice's
  auto-detect is the default precisely because a wrong hint produces a wrong
  transcript that *looks* right; only the documented values are accepted.
* **Offline after the first setup.** Weights arrive via a one-time download
  (see docs/deployment/local-stt.md); ``--offline`` then forbids any hub
  network access so a service restart can never fetch different weights.
* **Single worker, bounded input.** The box shares its cores with the gateway;
  one lock serialises every inference and ``--num-threads`` caps onnxruntime's
  intra-op threads, so a folder-drop batch job cannot starve live chat. Input
  is bounded twice — ``MAX_AUDIO_BYTES`` on the wire and ``MAX_AUDIO_SECONDS``
  on the decoded waveform — because a runaway caller must not pin the CPU for
  hours.

``sherpa-onnx`` is imported lazily inside the engine so this file — argument
parsing, model-path resolution, audio decoding, the HTTP layer — is fully
exercisable in CI where the native wheel is not installed. A missing
dependency surfaces as a clear startup error, not an opaque traceback.

Usage:

    stt_server.py --model-dir /opt/data/hermes-stt/models/sense-voice-int8 \
        --vad-model /opt/data/hermes-stt/models/silero_vad.onnx \
        --cache-dir /opt/data/hermes-stt/models \
        --host 127.0.0.1 --port 8792 --num-threads 4 --offline
"""

from __future__ import annotations

import argparse
import array
import hashlib
import io
import json
import logging
import os
import re
import sys
import tarfile
import threading
import time
import urllib.parse
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

logger = logging.getLogger("hermes.stt")

#: SenseVoice and silero-vad both operate at 16 kHz mono.
TARGET_SAMPLE_RATE = 16000

#: Hard ceiling on one request's wire size — a runaway caller must not be able
#: to pin the CPUs for hours. 256 MiB of s16le mono is ~2.2 hours at 16 kHz.
MAX_AUDIO_BYTES = 256 * 1024 * 1024

#: Ceiling on decoded audio. Rejected, not truncated: a silently truncated
#: transcript claims to represent audio it does not.
MAX_AUDIO_SECONDS = 7200

#: Longest single inference. SenseVoice degrades on long uninterrupted input;
#: VAD segmentation keeps each decode bounded, and this is the fallback cap
#: when no VAD is configured.
MAX_SEGMENT_SECONDS = 30

#: Language hints SenseVoice understands. "auto" is the default on purpose —
#: a wrong hint produces a plausible-looking wrong transcript.
LANGUAGES = ("auto", "en", "zh", "yue", "ja", "ko")

_TAG_RE = re.compile(r"<\|[^|]*\|>")


class AudioDecodeError(ValueError):
    """The request body or file is not audio we can decode.

    Surfaced to the caller as a 400 — the fix is on the caller's side
    (wrong format), so it is not a 500 and not retried blindly.
    """


class ModelResolutionError(ValueError):
    """--model/--model-dir/--vad-model did not resolve to usable weights."""


def _unwrap_tag(value: str) -> str:
    """``"<|HAPPY|>"`` -> ``"HAPPY"``; anything else passes through."""
    value = (value or "").strip()
    match = re.fullmatch(r"<\|?(.*?)\|?>", value)
    return match.group(1) if match else value


def _strip_tags(text: str) -> str:
    """Remove residual ``<|...|>`` meta tokens from recognised text."""
    return _TAG_RE.sub("", text or "")


def pcm_s16le_to_float(data: bytes) -> List[float]:
    """Decode little-endian signed-16-bit PCM to floats in [-1.0, 1.0].

    Pure stdlib — the HTTP path is exercised in tests without numpy or
    sherpa-onnx installed.
    """
    if len(data) % 2:
        raise AudioDecodeError("odd byte count: expected interleaved s16le PCM")
    ints = array.array("h")
    ints.frombytes(data)
    if sys.byteorder == "big":
        ints.byteswap()
    return [sample / 32768.0 for sample in ints]


def decode_wav(data: bytes) -> Tuple[List[float], int]:
    """Decode a RIFF/WAVE buffer to (mono float samples, sample rate).

    Only uncompressed 16-bit PCM is accepted; mulaw/alaw/8-bit inputs are
    rejected rather than misdecoded — the caller converts first (``ffmpeg -i
    in.m4a -f s16le -acodec pcm_s16le -ar 16000 -ac 1``).
    """
    try:
        reader = wave.open(io.BytesIO(data))
    except (wave.Error, EOFError) as exc:
        raise AudioDecodeError(f"not a PCM WAV file: {exc}") from exc
    with reader:
        if reader.getcomptype() != "NONE":
            raise AudioDecodeError(
                f"compressed WAV ({reader.getcomptype()}) is not supported; "
                "convert to pcm_s16le first"
            )
        if reader.getsampwidth() != 2:
            raise AudioDecodeError(
                f"{reader.getsampwidth() * 8}-bit WAV is not supported; "
                "convert to pcm_s16le first"
            )
        channels = reader.getnchannels()
        rate = reader.getframerate()
        frames = reader.readframes(reader.getnframes())
    samples = pcm_s16le_to_float(frames)
    if channels == 1:
        return samples, rate
    if channels > 1:
        # Downmix by averaging — cheaper than refusing, and stereo recordings
        # are the common case (calls, meetings).
        mono = [
            sum(samples[i : i + channels]) / channels
            for i in range(0, len(samples) - channels + 1, channels)
        ]
        return mono, rate
    raise AudioDecodeError("WAV file has zero channels")


def decode_audio(data: bytes) -> Tuple[List[float], int]:
    """Sniff the container: RIFF -> WAV; anything else -> raw s16le 16 kHz.

    The raw path exists for callers that already have PCM (ffmpeg pipes,
    browser MediaRecorder re-encodes) and should not pay for a WAV header.
    """
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return decode_wav(data)
    return pcm_s16le_to_float(data), TARGET_SAMPLE_RATE


def resample_linear(samples: Sequence[float], src_rate: int, dst_rate: int) -> List[float]:
    """Linear-interpolation resampler. Adequate for ASR input (the model only
    needs intelligible speech, not hi-fi) and dependency-free."""
    if src_rate == dst_rate:
        return list(samples)
    if not samples:
        return []
    out_len = max(1, round(len(samples) * dst_rate / src_rate))
    scale = (len(samples) - 1) / max(1, out_len - 1)
    out = []
    for i in range(out_len):
        pos = i * scale
        lo = int(pos)
        hi = min(lo + 1, len(samples) - 1)
        frac = pos - lo
        out.append(samples[lo] + (samples[hi] - samples[lo]) * frac)
    return out


def resolve_model_file(model_dir: Path) -> Path:
    """Pick the ONNX weights inside a model directory.

    Prefers the int8 quantised export, then a plain ``model.onnx``, then any
    ``*.int8.onnx``, then any ``*.onnx`` — the release tarballs are not
    consistent about naming.
    """
    candidates = [
        model_dir / "model.int8.onnx",
        model_dir / "model.onnx",
    ]
    candidates += sorted(model_dir.glob("*.int8.onnx"))
    candidates += sorted(model_dir.glob("*.onnx"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise ModelResolutionError(f"no *.onnx model file found in {model_dir}")


def _extract_archive(archive: Path, cache_dir: Path) -> Path:
    """Unpack a model tarball under ``<cache_dir>/extracted/<stem>/`` once."""
    stem = archive.name
    for suffix in (".tar.bz2", ".tar.gz", ".tgz", ".tar"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    dest = cache_dir / "extracted" / stem
    if dest.is_dir():
        # Already extracted — reuse it (the tarball nests one directory).
        nested = [d for d in dest.iterdir() if d.is_dir() and (d / "tokens.txt").exists()]
        if (dest / "tokens.txt").exists():
            return dest
        if len(nested) == 1:
            return nested[0]
    dest.mkdir(parents=True, exist_ok=True)
    logger.info("extracting %s to %s", archive, dest)
    with tarfile.open(archive) as tar:
        # Filter strips absolute paths and ".." members — the tarball comes
        # from a release page, but a traversal should not get a free write.
        tar.extractall(dest, filter="data")
    # Release tarballs usually nest everything under a top-level directory
    # matching the release name; if tokens.txt is one level deeper, use that.
    if not (dest / "tokens.txt").exists():
        nested = [d for d in dest.iterdir() if d.is_dir() and (d / "tokens.txt").exists()]
        if len(nested) == 1:
            return nested[0]
    return dest



class ResolvedModel(NamedTuple):
    model_dir: Path
    model_file: Path
    tokens: Path


def resolve_model(
    model: Optional[str], model_dir: Optional[str], cache_dir: Optional[str]
) -> ResolvedModel:
    """Turn --model/--model-dir into (dir, onnx file, tokens.txt).

    Accepted shapes: a directory containing the weights; an ``.onnx`` file
    (tokens.txt is taken from the same directory); or a ``.tar[.gz|.bz2|.tgz]``
    release archive, extracted once under ``--cache-dir``.
    """
    raw = model_dir or model
    if not raw:
        raise ModelResolutionError("one of --model-dir or --model is required")
    path = Path(raw).expanduser()
    if not path.exists():
        raise ModelResolutionError(f"model path does not exist: {path}")
    if path.is_file() and (
        path.suffix in {".tar", ".tgz"}
        or path.name.endswith((".tar.gz", ".tar.bz2"))
    ):
        if not cache_dir:
            raise ModelResolutionError(
                "--cache-dir is required to unpack a model archive"
            )
        path = _extract_archive(path, Path(cache_dir).expanduser())
    if path.is_file() and path.suffix == ".onnx":
        path = path.parent
    if not path.is_dir():
        raise ModelResolutionError(
            f"--model must be a directory, an .onnx file, or a tar archive: {path}"
        )
    tokens = path / "tokens.txt"
    if not tokens.is_file():
        raise ModelResolutionError(f"tokens.txt not found in {path}")
    return ResolvedModel(path, resolve_model_file(path), tokens)


class SenseVoiceEngine:
    """Loads SenseVoice + silero-vad once and serialises all inference.

    ``sherpa_onnx`` forward passes are not guaranteed thread-safe and, on a
    box shared with the gateway, parallel decodes would fight for the same
    cores anyway — one lock keeps latency predictable.

    Language and ITN are construction-time options in sherpa-onnx, so a
    recognizer is built lazily per ``(language, use_itn)`` combination the
    first time one is requested. That is bounded (6 languages x 2) but not
    free — each extra recognizer is another copy of the weights resident in
    RAM — so operators should let ``auto`` carry the common case.
    """

    def __init__(
        self,
        resolved: ResolvedModel,
        vad_model: Optional[str],
        num_threads: int,
        max_segment_seconds: int = MAX_SEGMENT_SECONDS,
        lock: Optional[threading.Lock] = None,
    ) -> None:
        self._resolved = resolved
        self._vad_model = vad_model
        self._num_threads = num_threads
        self._max_segment_seconds = max_segment_seconds
        self._lock = lock or threading.Lock()
        self._recognizers: Dict[Tuple[str, bool], Any] = {}
        self._vad: Any = None
        self._revision: Optional[str] = None

    @property
    def model_dir(self) -> Path:
        return self._resolved.model_dir

    @property
    def model_file(self) -> Path:
        return self._resolved.model_file

    @property
    def loaded(self) -> bool:
        return bool(self._recognizers)

    @property
    def vad_loaded(self) -> bool:
        return self._vad is not None

    @property
    def revision(self) -> Optional[str]:
        """SHA-256 (first 16 hex) of the model file actually loaded."""
        return self._revision

    def _build_recognizer(self, sherpa_onnx: Any, language: str, use_itn: bool) -> Any:
        return sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(self._resolved.model_file),
            tokens=str(self._resolved.tokens),
            num_threads=self._num_threads,
            sample_rate=TARGET_SAMPLE_RATE,
            language=language,
            use_itn=use_itn,
            provider="cpu",
        )

    def load(self) -> None:
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise RuntimeError(
                "sherpa-onnx is not installed in this interpreter — create a "
                "venv and install it (pip install 'sherpa-onnx>=1.13,<3'), see "
                "docs/deployment/local-stt.md"
            ) from exc

        digest = hashlib.sha256()
        with open(self._resolved.model_file, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        self._revision = digest.hexdigest()[:16]
        logger.info(
            "loading %s (sha256=%s..., threads=%d)",
            self._resolved.model_file,
            self._revision,
            self._num_threads,
        )
        # The default recognizer warms the model; other (language, use_itn)
        # combinations are built on first use.
        self._recognizers[("auto", True)] = self._build_recognizer(
            sherpa_onnx, "auto", True
        )
        if self._vad_model:
            config = sherpa_onnx.VadModelConfig()
            config.silero_vad.model = self._vad_model
            config.silero_vad.threshold = 0.5
            config.silero_vad.min_speech_duration = 0.25
            config.silero_vad.min_silence_duration = 0.5
            # Keeps any single inference under --max-segment-seconds.
            config.silero_vad.max_speech_duration = float(self._max_segment_seconds)
            config.sample_rate = TARGET_SAMPLE_RATE
            config.num_threads = 1
            self._vad = sherpa_onnx.VoiceActivityDetector(
                config,
                buffer_size_in_seconds=max(60.0, self._max_segment_seconds * 2),
            )
            logger.info("loaded silero-vad from %s", self._vad_model)
        logger.info("stt engine ready: %s", self._resolved.model_dir)

    def _recognizer_for(self, language: str, use_itn: bool) -> Any:
        import sherpa_onnx

        key = (language, use_itn)
        recognizer = self._recognizers.get(key)
        if recognizer is None:
            logger.info("building recognizer for language=%s use_itn=%s", *key)
            recognizer = self._build_recognizer(sherpa_onnx, language, use_itn)
            self._recognizers[key] = recognizer
        return recognizer

    def _segment_with_vad(self, samples: Sequence[float]) -> List[Tuple[int, int]]:
        """Return (start, end) sample offsets of speech, at 16 kHz."""
        import numpy

        vad = self._vad
        # VoiceActivityDetector consumes fixed-size windows at the model's own
        # sample rate; segments come back with .start/.samples at 16 kHz.
        window_size = 512
        pcm = numpy.asarray(samples, dtype=numpy.float32)
        segments: List[Tuple[int, int]] = []
        for offset in range(0, len(pcm), window_size):
            chunk = pcm[offset : offset + window_size]
            if len(chunk) < window_size:
                chunk = numpy.pad(chunk, (0, window_size - len(chunk)))
            vad.accept_waveform(chunk)
            while not vad.empty():
                segment = vad.front
                segments.append((segment.start, segment.start + len(segment.samples)))
                vad.pop()
        vad.flush()
        while not vad.empty():
            segment = vad.front
            segments.append((segment.start, segment.start + len(segment.samples)))
            vad.pop()
        vad.reset()  # state carries across calls — clear so the next file starts clean
        return segments

    def transcribe(
        self,
        samples: Sequence[float],
        sample_rate: int,
        language: str = "auto",
        use_itn: bool = True,
    ) -> Dict[str, Any]:
        """Transcribe one waveform; returns {"text", "segments"}.

        Runs under the engine lock: HTTP concurrency is fine (threads queue),
        but two decodes never compete for the same cores.
        """
        if not self.loaded:
            raise RuntimeError("model is still loading")
        import numpy

        with self._lock:
            pcm = resample_linear(samples, sample_rate, TARGET_SAMPLE_RATE)
            if self._vad is not None:
                spans = self._segment_with_vad(pcm)
            else:
                step = self._max_segment_seconds * TARGET_SAMPLE_RATE
                spans = [(i, min(i + step, len(pcm))) for i in range(0, len(pcm), step)]

            recognizer = self._recognizer_for(language, use_itn)
            segments: List[Dict[str, Any]] = []
            for start, end in spans:
                chunk = numpy.asarray(pcm[start:end], dtype=numpy.float32)
                if len(chunk) == 0:
                    continue
                stream = recognizer.create_stream()
                stream.accept_waveform(TARGET_SAMPLE_RATE, chunk)
                recognizer.decode_stream(stream)
                result = stream.result
                text = _strip_tags(getattr(result, "text", "") or "").strip()
                segments.append(
                    {
                        "start_s": round(start / TARGET_SAMPLE_RATE, 3),
                        "end_s": round(end / TARGET_SAMPLE_RATE, 3),
                        "text": text,
                        "lang": _unwrap_tag(getattr(result, "lang", "") or ""),
                        "emotion": _unwrap_tag(getattr(result, "emotion", "") or ""),
                        "event": _unwrap_tag(getattr(result, "event", "") or ""),
                    }
                )
        text = " ".join(s["text"] for s in segments if s["text"])
        return {"text": text, "segments": segments}


def _parse_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    lowered = str(raw).strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"not a boolean: {raw!r}")


class Handler(BaseHTTPRequestHandler):
    server_version = "hermes-stt/1.0"
    engine: SenseVoiceEngine

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # Route through logging so systemd's StandardOutput captures it in the
        # same file as everything else, instead of stderr's own format.
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("/health", ""):
            self._send(
                200,
                {
                    "ok": self.engine.loaded,
                    "model": str(self.engine.model_dir),
                    "model_file": str(self.engine.model_file),
                    "revision": self.engine.revision,
                    "loaded": self.engine.loaded,
                    "vad": self.engine.vad_loaded,
                },
            )
            return
        self._send(404, {"error": f"no such path: {self.path}"})

    def do_POST(self) -> None:  # noqa: N802
        split = urllib.parse.urlsplit(self.path)
        if split.path.rstrip("/") != "/v1/transcribe":
            self._send(404, {"error": f"no such path: {self.path}"})
            return
        query = urllib.parse.parse_qs(split.query)

        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_AUDIO_BYTES:
            self._send(
                413,
                {"error": f"body exceeds the {MAX_AUDIO_BYTES}-byte limit"},
            )
            return
        raw = self.rfile.read(length) if length else b""

        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        params: Dict[str, Any] = {}
        path_arg: Any = None
        audio_bytes = raw
        if content_type == "application/json" or (not content_type and raw[:1] == b"{"):
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError) as exc:
                self._send(400, {"error": f"invalid JSON body: {exc}"})
                return
            if not isinstance(body, dict):
                self._send(400, {"error": "JSON body must be an object"})
                return
            params = body
            audio_bytes = b""
            path_arg = body.get("path")

        # Cheap validation before any file I/O: a bad hint must be refused
        # before we touch the disk, so a 400 never depends on whether the
        # file happens to exist.
        try:
            language = str(
                params.get("language", query.get("language", ["auto"])[0])
            ).strip() or "auto"
        except (KeyError, IndexError):
            language = "auto"
        if language not in LANGUAGES:
            self._send(
                400,
                {
                    "error": (
                        f"language must be one of {', '.join(LANGUAGES)}; "
                        f"got {language!r} — a wrong hint transcribes wrong, "
                        "so it is refused rather than ignored"
                    )
                },
            )
            return
        try:
            use_itn = _parse_bool(
                params.get("use_itn", query.get("use_itn", [None])[0]), True
            )
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
            return

        if path_arg is not None:
            audio_bytes = self._read_file(path_arg)
            if audio_bytes is None:
                return  # _read_file already sent the error

        if not audio_bytes:
            self._send(
                400,
                {
                    "error": (
                        "no audio: send {\"path\": \"/abs/file.wav\"} JSON, or a "
                        "raw WAV/PCM body"
                    )
                },
            )
            return

        try:
            samples, rate = decode_audio(audio_bytes)
        except AudioDecodeError as exc:
            self._send(400, {"error": str(exc)})
            return
        duration_s = len(samples) / rate if rate else 0.0
        if duration_s > MAX_AUDIO_SECONDS:
            self._send(
                413,
                {
                    "error": (
                        f"{duration_s:.0f}s of audio exceeds the "
                        f"{MAX_AUDIO_SECONDS}s limit; split the file first"
                    )
                },
            )
            return

        if not self.engine.loaded:
            self._send(503, {"error": "model is still loading"})
            return
        started = time.monotonic()
        try:
            result = self.engine.transcribe(samples, rate, language, use_itn)
        except Exception as exc:  # pragma: no cover - model/runtime dependent
            logger.exception("transcription failed")
            self._send(500, {"error": f"transcription failed: {exc}"})
            return
        self._send(
            200,
            {
                "text": result.get("text", ""),
                "segments": result.get("segments", []),
                "duration_s": round(duration_s, 3),
                "elapsed_s": round(time.monotonic() - started, 3),
                "model": str(self.engine.model_dir),
            },
        )

    def _read_file(self, raw_path: Any) -> Optional[bytes]:
        path = Path(str(raw_path)).expanduser()
        if not path.is_absolute():
            self._send(400, {"error": f"path must be absolute: {raw_path!r}"})
            return None
        if not path.is_file():
            self._send(400, {"error": f"no such audio file: {path}"})
            return None
        try:
            size = path.stat().st_size
        except OSError as exc:
            self._send(400, {"error": f"cannot stat {path}: {exc}"})
            return None
        if size > MAX_AUDIO_BYTES:
            self._send(
                413,
                {"error": f"{path} exceeds the {MAX_AUDIO_BYTES}-byte limit"},
            )
            return None
        try:
            return path.read_bytes()
        except OSError as exc:
            self._send(400, {"error": f"cannot read {path}: {exc}"})
            return None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        default=None,
        help="SenseVoice weights: a model directory, a model*.onnx file, or a "
        "release .tar[.gz|.bz2] archive (extracted once under --cache-dir).",
    )
    parser.add_argument(
        "--model-dir",
        default=None,
        help="Explicit directory containing model.int8.onnx + tokens.txt. "
        "Takes precedence over --model.",
    )
    parser.add_argument(
        "--vad-model",
        default=None,
        help="Path to silero-vad ONNX weights. Without it, audio is decoded "
        "in fixed --max-segment-seconds windows.",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Where --model archives extract; also the download target during "
        "first-time setup.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8792)
    parser.add_argument(
        "--num-threads",
        type=int,
        default=4,
        help="onnxruntime intra-op threads. Capped so a batch transcription "
        "cannot starve the gateway's CPUs.",
    )
    parser.add_argument(
        "--max-segment-seconds",
        type=int,
        default=MAX_SEGMENT_SECONDS,
        help="Longest single inference window (VAD cap, or the fixed window "
        "used when no VAD is configured).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Refuse any hub network access (sets HF_HUB_OFFLINE). Use once "
        "the weights are on disk, so a restart cannot fetch different ones.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"

    try:
        resolved = resolve_model(args.model, args.model_dir, args.cache_dir)
    except ModelResolutionError as exc:
        logger.error("model resolution failed: %s", exc)
        return 1

    engine = SenseVoiceEngine(
        resolved,
        vad_model=args.vad_model,
        num_threads=max(1, args.num_threads),
        max_segment_seconds=max(1, args.max_segment_seconds),
    )
    try:
        engine.load()
    except Exception as exc:
        logger.error("could not load the stt engine: %s", exc)
        return 1

    Handler.engine = engine
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    logger.info("serving on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
