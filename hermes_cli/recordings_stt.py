"""Audio decode + the thin HTTP client for the ``hermes-stt`` sidecar.

``hermes-stt`` (``scripts/stt_server.py``, port 8792) accepts exactly two
inputs: a 16-bit PCM WAV, or a raw s16le 16 kHz mono stream. Browsers and
folder drops arrive as mp4/m4a/webm/opus, so anything that is not already a
WAV goes through ffmpeg first — which this module owns, for both the live
segment path (``recordings_api``) and the batch worker (``recordings_worker``).

Two seams are here on purpose:

* :func:`decode_to_wav16` is one function shelling out to ``ffmpeg`` — the
  only place ffmpeg is invoked — so tests (where ffmpeg is not guaranteed)
  stub or monkeypatch a single symbol.
* :func:`transcribe` is the whole HTTP surface — one ``POST /v1/transcribe``
  over ``urllib`` (the same way the embedding sidecar is called in
  ``plugins/memory/supabase_pgvector/embedding.py``; no new dependency). Tests
  stub it, and a transport failure is a distinct :class:`SttUnavailableError`
  from a transcript the engine refused (:class:`SttError`): the first is
  retriable, the second is not.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: ffmpeg/PCM targets — SenseVoice and silero-vad both run 16 kHz mono s16le.
TARGET_SAMPLE_RATE = 16000

#: Generous ceiling: at ~0.3x realtime a two-hour memo takes ~40 minutes.
#: The ``recordings.stt_timeout_seconds`` config key can push it further.
DEFAULT_TIMEOUT_SECONDS = 1800.0


class AudioDecodeError(ValueError):
    """The bytes cannot be turned into audio the engine accepts."""


class SttError(RuntimeError):
    """hermes-stt answered, but with an error (4xx/5xx body)."""

    def __init__(self, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


class SttUnavailableError(SttError):
    """hermes-stt could not be reached at all — transient, worth retrying."""


def wav_is_pcm16(path: Path) -> bool:
    """Whether the WAV is already s16le 16 kHz mono (no ffmpeg needed)."""
    try:
        with wave.open(str(path), "rb") as handle:
            return (
                handle.getnchannels() == 1
                and handle.getsampwidth() == 2
                and handle.getframerate() == TARGET_SAMPLE_RATE
            )
    except (wave.Error, EOFError, OSError):
        return False


def decode_to_wav16(src: Path, dst: Path, *, ffmpeg: str = "ffmpeg") -> Path:
    """Decode ``src`` into a s16le 16 kHz mono WAV at ``dst``; returns ``dst``.

    A WAV that is already in target format is copied untouched — judged by
    content, not extension, since callers store uploads under opaque temp
    names (``.src``, ``.bin``). Anything else goes through
    ``ffmpeg -i src -f wav -ac 1 -ar 16000``. A missing ffmpeg or a file it
    cannot read raises :class:`AudioDecodeError` — the caller's 400, not a
    retryable failure.
    """
    src = Path(src)
    dst = Path(dst)
    if wav_is_pcm16(src):
        if src != dst:
            dst.write_bytes(src.read_bytes())
        return dst
    binary = shutil.which(ffmpeg)
    if binary is None:
        raise AudioDecodeError(
            f"ffmpeg is required to decode {src.name!r} to 16 kHz PCM WAV"
        )
    dst.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            binary, "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(src), "-f", "wav", "-ac", "1", "-ar",
            str(TARGET_SAMPLE_RATE), str(dst),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if proc.returncode != 0 or not dst.exists():
        detail = (proc.stderr or "").strip().splitlines()
        raise AudioDecodeError(
            f"ffmpeg could not decode {src.name!r}"
            + (f": {detail[-1]}" if detail else "")
        )
    return dst


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(exc.read() or b"{}")
        detail = payload.get("error") or payload.get("detail")
        if detail:
            return str(detail)
    except Exception:  # noqa: BLE001 - the HTTP status alone still tells plenty
        pass
    return f"HTTP {exc.code}"


def transcribe(
    stt_url: str,
    *,
    path: Optional[Path] = None,
    data: Optional[bytes] = None,
    language: str = "auto",
    use_itn: bool = True,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """``POST /v1/transcribe`` and return the decoded JSON result.

    Exactly one of ``path`` (a file the sidecar can read — JSON body) or
    ``data`` (WAV or s16le bytes — raw body) is required. Result shape:
    ``{"text", "segments": [{start_s, end_s, text, lang, emotion, event}],
    "duration_s", "elapsed_s", "model"}``.
    """
    if (path is None) == (data is None):
        raise ValueError("exactly one of path or data is required")
    base = str(stt_url or "").rstrip("/") or "http://127.0.0.1:8792"
    query = urllib.parse.urlencode(
        {"language": language, "use_itn": "true" if use_itn else "false"}
    )
    url = f"{base}/v1/transcribe?{query}"
    if path is not None:
        body = json.dumps({"path": str(path)}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    else:
        body = bytes(data or b"")
        headers = {"Content-Type": "application/octet-stream"}
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - loopback sidecar
            payload = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise SttError(_http_error_detail(exc), status=exc.code) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SttUnavailableError(f"hermes-stt unreachable at {base}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SttError("hermes-stt returned a non-object response")
    return payload
