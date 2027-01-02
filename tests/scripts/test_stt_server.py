"""Request-boundary invariants for scripts/stt_server.py (audio-archive P1).

The service is what turns dropped recordings into searchable transcripts, and
its dangerous failures are not crashes — they are requests it *should* refuse
but quietly serves:

  1. **A bad language hint.** SenseVoice happily transcribes zh audio with an
     ``en`` hint and produces plausible-looking wrong text. A hint outside the
     model's vocabulary is refused (400), never passed through.
  2. **A missing file.** The batch worker drops files into a watched folder and
     POSTs paths; a vanished/typo'd path is a caller bug, so it is a 400 with
     the offending path named, not a 500 stack.
  3. **An unbounded request** pinning the shared vCPUs for hours while the
     gateway is trying to answer a message — capped on both the wire
     (``MAX_AUDIO_BYTES``) and the decoded waveform (``MAX_AUDIO_SECONDS``).

sherpa-onnx is never imported here — a stub engine stands in — so these run in
milliseconds without the native wheel, while still driving the real HTTP
handler over a real socket. The one real-engine path exercised is the
absent-dependency contract: ``load()`` must fail with a clear "install
sherpa-onnx" error, not an opaque ImportError traceback.
"""

from __future__ import annotations

import importlib.util
import io
import json
import struct
import threading
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "stt_server.py"
_spec = importlib.util.spec_from_file_location("stt_server", _MODULE_PATH)
assert _spec and _spec.loader
stt_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stt_server)


class _StubEngine:
    """A loaded SenseVoice engine, without a model."""

    def __init__(
        self,
        *,
        loaded: bool = True,
        vad: bool = True,
        revision: str = "abc123def4567890",
    ) -> None:
        self.loaded = loaded
        self.vad_loaded = vad
        self.revision = revision
        self.model_dir = Path("/models/sense-voice-int8")
        self.model_file = Path("/models/sense-voice-int8/model.int8.onnx")
        self.calls: List[Tuple[int, int, str, bool]] = []

    def transcribe(
        self, samples: list, sample_rate: int, language: str, use_itn: bool
    ) -> Dict[str, Any]:
        self.calls.append((len(samples), sample_rate, language, use_itn))
        return {
            "text": "hello world",
            "segments": [
                {
                    "start_s": 0.0,
                    "end_s": 1.5,
                    "text": "hello world",
                    "lang": "en",
                    "emotion": "HAPPY",
                    "event": "",
                }
            ],
        }


@pytest.fixture
def server(request):
    engine = getattr(request, "param", None) or _StubEngine()

    class Handler(stt_server.Handler):
        pass

    Handler.engine = engine
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    try:
        yield f"http://{host}:{port}", engine
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post_json(base: str, payload: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    request = urllib.request.Request(
        f"{base}/v1/transcribe",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_raw(
    base: str, body: bytes, *, content_type: str = "application/octet-stream",
    query: str = "",
) -> Tuple[int, Dict[str, Any]]:
    request = urllib.request.Request(
        f"{base}/v1/transcribe{query}",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get(base: str, path: str) -> Tuple[int, Dict[str, Any]]:
    try:
        with urllib.request.urlopen(f"{base}{path}", timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _wav_bytes(*, rate: int = 16000, channels: int = 1, seconds: float = 0.5) -> bytes:
    """A tiny mono/stereo s16le WAV — a 220 Hz tone, all we need for plumbing."""
    frames = int(rate * seconds)
    pcm = b"".join(
        struct.pack("<h", 1000 if i % 10 < 5 else -1000) * channels
        for i in range(frames)
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def test_health_reports_model_revision_and_vad(server) -> None:
    base, _ = server
    status, body = _get(base, "/health")
    assert status == 200
    # The revision is what ties a stored transcript to the weights that made it.
    assert body["ok"] is True
    assert body["loaded"] is True
    assert body["vad"] is True
    assert body["model"] == "/models/sense-voice-int8"
    assert body["model_file"] == "/models/sense-voice-int8/model.int8.onnx"
    assert body["revision"] == "abc123def4567890"


@pytest.mark.parametrize("server", [_StubEngine(loaded=False)], indirect=True)
def test_health_degrades_to_not_ok_before_load(server) -> None:
    base, _ = server
    status, body = _get(base, "/health")
    assert status == 200
    assert body["ok"] is False
    assert body["loaded"] is False


@pytest.mark.parametrize("server", [_StubEngine(loaded=False)], indirect=True)
def test_transcribe_during_model_load_gets_503_not_a_wrong_answer(server) -> None:
    base, engine = server
    status, body = _post_raw(base, _wav_bytes())
    assert status == 503
    assert "still loading" in body["error"]
    assert engine.calls == [], "nothing may be transcribed before load finishes"


def test_raw_wav_body_transcribes(server) -> None:
    base, engine = server
    status, body = _post_raw(base, _wav_bytes())
    assert status == 200
    assert body["text"] == "hello world"
    assert body["segments"][0]["lang"] == "en"
    assert body["elapsed_s"] >= 0
    assert body["duration_s"] == pytest.approx(0.5)
    # Decoded 16 kHz mono floats reach the engine at the target rate.
    assert engine.calls == [(8000, 16000, "auto", True)]


def test_raw_pcm_body_is_treated_as_s16le_16khz(server) -> None:
    base, engine = server
    pcm = struct.pack("<160h", *([500] * 160))  # 10 ms of constant samples
    status, body = _post_raw(base, pcm)
    assert status == 200
    assert body["text"] == "hello world"
    assert engine.calls == [(160, 16000, "auto", True)]


def test_json_path_transcribes(server, tmp_path: Path) -> None:
    base, engine = server
    wav_file = tmp_path / "clip.wav"
    wav_file.write_bytes(_wav_bytes(rate=8000))
    status, body = _post_json(base, {"path": str(wav_file)})
    assert status == 200
    assert body["text"] == "hello world"
    # The wav's own rate reaches the engine; resampling is the engine's job.
    assert engine.calls == [(4000, 8000, "auto", True)]


def test_language_and_use_itn_are_forwarded(server) -> None:
    base, engine = server
    wav_file = _wav_bytes()
    status, _ = _post_raw(base, wav_file, query="?language=yue&use_itn=false")
    assert status == 200
    assert engine.calls[-1][2:] == ("yue", False)


def test_an_unknown_language_hint_is_refused(server) -> None:
    """The corruption case. A hint the model does not know must not reach the
    recognizer — SenseVoice would transcribe anyway and it would look right."""
    base, engine = server
    status, body = _post_json(base, {"path": "/tmp/x.wav", "language": "fr"})
    assert status == 400
    assert "language" in body["error"]
    assert engine.calls == [], "nothing may be transcribed on a bad hint"


@pytest.mark.parametrize("language", list(stt_server.LANGUAGES))
def test_every_documented_language_is_accepted(server, language: str) -> None:
    base, _ = server
    assert _post_raw(base, _wav_bytes(), query=f"?language={language}")[0] == 200


def test_a_missing_file_is_a_400_naming_the_path(server) -> None:
    base, engine = server
    status, body = _post_json(base, {"path": "/nonexistent/gone.wav"})
    assert status == 400
    assert "/nonexistent/gone.wav" in body["error"]
    assert engine.calls == []


def test_a_relative_path_is_refused(server) -> None:
    base, engine = server
    status, body = _post_json(base, {"path": "relative/clip.wav"})
    assert status == 400
    assert "absolute" in body["error"]
    assert engine.calls == []


def test_no_audio_at_all_is_a_400(server) -> None:
    base, _ = server
    assert _post_json(base, {})[0] == 400
    assert _post_json(base, {"language": "en"})[0] == 400
    status, body = _post_raw(base, b"")
    assert status == 400
    assert "no audio" in body["error"]


def test_bad_input_shapes_are_rejected(server) -> None:
    base, _ = server
    assert _post_raw(base, b"not json", content_type="application/json")[0] == 400
    status, body = _post_raw(base, b"[1,2]", content_type="application/json")
    assert status == 400
    assert "object" in body["error"]


def test_garbage_audio_is_a_decode_error_not_a_crash(server) -> None:
    base, engine = server
    # Valid RIFF/WAVE header over a non-WAV payload.
    status, body = _post_raw(base, b"RIFF\x00\x00\x00\x00WAVEgarbage")
    assert status == 400
    assert engine.calls == []


def test_an_oversized_body_is_refused(
    server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stt_server, "MAX_AUDIO_BYTES", 1024)
    base, engine = server
    status, body = _post_raw(base, b"\x00\x00" * 1024)
    assert status == 413
    assert "1024" in body["error"]
    assert engine.calls == []


def test_an_oversized_file_is_refused(
    server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stt_server, "MAX_AUDIO_BYTES", 1024)
    base, engine = server
    big = tmp_path / "big.wav"
    big.write_bytes(_wav_bytes(seconds=1.0))  # ~32 KB
    status, body = _post_json(base, {"path": str(big)})
    assert status == 413
    assert str(big) in body["error"]
    assert engine.calls == []


def test_overlong_audio_is_refused_rather_than_truncated(
    server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stt_server, "MAX_AUDIO_SECONDS", 1)
    base, engine = server
    status, body = _post_raw(base, _wav_bytes(seconds=1.5))
    assert status == 413
    assert "split the file" in body["error"]
    assert engine.calls == []


def test_unknown_paths_404(server) -> None:
    base, _ = server
    assert _get(base, "/metrics")[0] == 404
    assert _post_raw(base, b"\x00" * 64, query="")[0] == 200  # control: route exists
    request = urllib.request.Request(
        f"{base}/transcribe",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(request, timeout=10)
    assert caught.value.code == 404


# --- model-path resolution (pure, no sherpa-onnx) ---------------------------


def _make_model_dir(root: Path, *, name: str = "sense-voice-int8") -> Path:
    model_dir = root / name
    model_dir.mkdir(parents=True)
    (model_dir / "model.int8.onnx").write_bytes(b"onnx")
    (model_dir / "tokens.txt").write_text("a 0\n", encoding="utf-8")
    return model_dir


def test_resolve_model_accepts_a_directory(tmp_path: Path) -> None:
    model_dir = _make_model_dir(tmp_path)
    resolved = stt_server.resolve_model(None, str(model_dir), None)
    assert resolved.model_dir == model_dir
    assert resolved.model_file == model_dir / "model.int8.onnx"
    assert resolved.tokens == model_dir / "tokens.txt"


def test_resolve_model_accepts_an_onnx_file(tmp_path: Path) -> None:
    model_dir = _make_model_dir(tmp_path)
    resolved = stt_server.resolve_model(
        str(model_dir / "model.int8.onnx"), None, None
    )
    assert resolved.model_dir == model_dir


def test_resolve_model_missing_tokens_is_an_error(tmp_path: Path) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "model.onnx").write_bytes(b"onnx")
    with pytest.raises(stt_server.ModelResolutionError, match="tokens.txt"):
        stt_server.resolve_model(str(bare), None, None)


def test_resolve_model_missing_path_and_missing_arg_are_errors(
    tmp_path: Path,
) -> None:
    with pytest.raises(stt_server.ModelResolutionError, match="does not exist"):
        stt_server.resolve_model(str(tmp_path / "nope"), None, None)
    with pytest.raises(stt_server.ModelResolutionError, match="required"):
        stt_server.resolve_model(None, None, None)


def test_resolve_model_extracts_a_tarball_once(tmp_path: Path) -> None:
    import tarfile

    model_dir = _make_model_dir(tmp_path / "src", name="pack")
    archive = tmp_path / "sense-voice.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        tar.add(model_dir, arcname="pack")
    cache = tmp_path / "cache"
    resolved = stt_server.resolve_model(str(archive), None, str(cache))
    assert resolved.tokens.is_file()
    # A second call reuses the extraction instead of re-unpacking.
    resolved_again = stt_server.resolve_model(str(archive), None, str(cache))
    assert resolved_again.model_dir == resolved.model_dir


def test_resolve_model_archive_requires_cache_dir(tmp_path: Path) -> None:
    archive = tmp_path / "m.tar"
    archive.write_bytes(b"")
    with pytest.raises(stt_server.ModelResolutionError, match="cache-dir"):
        stt_server.resolve_model(str(archive), None, None)


# --- audio decode helpers (pure) --------------------------------------------


def test_decode_wav_downmixes_stereo() -> None:
    samples, rate = stt_server.decode_wav(_wav_bytes(channels=2))
    assert rate == 16000
    assert len(samples) == 8000  # frames, not samples-per-channel


def test_decode_wav_rejects_non_pcm(tmp_path: Path) -> None:
    # sampwidth=1 is a valid WAV but not the s16le we accept.
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(1)
        wf.setframerate(16000)
        wf.writeframes(b"\x80" * 100)
    with pytest.raises(stt_server.AudioDecodeError, match="bit WAV"):
        stt_server.decode_wav(buf.getvalue())


def test_resample_linear_doubles_then_halves() -> None:
    samples = [float(i) for i in range(160)]
    doubled = stt_server.resample_linear(samples, 16000, 32000)
    assert len(doubled) == 320
    halved = stt_server.resample_linear(doubled, 32000, 16000)
    assert halved == pytest.approx(samples)


# --- the absent-dependency contract -----------------------------------------


def test_load_without_sherpa_onnx_fails_clearly(tmp_path: Path) -> None:
    """The native wheel is deliberately absent in CI; the engine must fail
    with an actionable message, not an opaque ModuleNotFoundError."""
    try:
        import sherpa_onnx  # noqa: F401

        pytest.skip("sherpa-onnx is installed here; the missing-dep path is "
                    "only meaningful where it is absent")
    except ImportError:
        pass
    model_dir = _make_model_dir(tmp_path)
    engine = stt_server.SenseVoiceEngine(
        stt_server.resolve_model(str(model_dir), None, None),
        vad_model=None,
        num_threads=1,
    )
    with pytest.raises(RuntimeError, match="sherpa-onnx is not installed"):
        engine.load()
