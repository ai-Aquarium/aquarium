"""/api/recordings — the frozen live-capture + library contract, end to end.

Runs the real FastAPI app and the real ``recordings.db`` under a throwaway
``recordings.dir`` (a real ``config.yaml`` in the isolated ``HERMES_HOME``);
only the hermes-stt HTTP call, ffmpeg's decode, and the RAG ingest are
stubbed — none of those exist in CI.
"""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import pytest

from hermes_cli import recordings_api, recordings_db, recordings_stt


def _wav_bytes(seconds: float = 0.1, rate: int = 16000) -> bytes:
    """A real 16 kHz mono s16le WAV — decodable without ffmpeg."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


@pytest.fixture
def rec_dir(tmp_path, monkeypatch):
    """Point ``recordings.dir`` at a temp dir through real config.yaml."""
    from hermes_constants import get_hermes_home

    rec = tmp_path / "recordings"
    home = Path(get_hermes_home())
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        f'recordings:\n  dir: "{rec}"\n', encoding="utf-8"
    )
    return rec


@pytest.fixture
def stt(monkeypatch):
    """Stub the sidecar; remember every call."""

    state = {"calls": [], "result": None, "error": None}

    def fake_transcribe(stt_url, *, path=None, data=None, language="auto",
                        use_itn=True, timeout=None):
        state["calls"].append(
            {"stt_url": stt_url, "path": path, "data": data,
             "language": language, "use_itn": use_itn}
        )
        if state["error"] is not None:
            raise state["error"]
        return state["result"] or {
            "text": "hello world",
            "segments": [
                {"start_s": 0.0, "end_s": 1.2, "text": "hello world",
                 "lang": "en", "emotion": "HAPPY", "event": None}
            ],
            "duration_s": 1.2,
            "elapsed_s": 0.05,
            "model": "sense-voice-int8",
        }

    monkeypatch.setattr(recordings_stt, "transcribe", fake_transcribe)
    return state


@pytest.fixture
def ingest(monkeypatch):
    calls = []

    async def fake_ingest(request, rec, text):
        calls.append({"id": rec["id"], "text": text})

    monkeypatch.setattr(recordings_api, "_ingest_transcript", fake_ingest)
    return calls


@pytest.fixture
def client(rec_dir, stt, ingest):
    from starlette.testclient import TestClient

    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    c = TestClient(app)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return c


def _start(client, **kwargs):
    resp = client.post("/api/recordings", json=kwargs or {"source": "widget"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _post_chunk(client, rid, wav=None, **body):
    payload = {
        "audio": base64.b64encode(wav if wav is not None else _wav_bytes()).decode(),
        "mime_type": "audio/wav",
    }
    payload.update(body)
    return client.post(f"/api/recordings/{rid}/segments", json=payload)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def test_lifecycle_start_segments_finalize(client, rec_dir, stt, ingest):
    rec = _start(client, language_hint="yue", title="standup")
    rid = rec["id"]
    assert rid.startswith("rec_")
    assert rec["status"] == "recording"

    resp = _post_chunk(client, rid)
    assert resp.status_code == 200, resp.text
    segments = resp.json()["segments"]
    assert len(segments) == 1
    assert segments[0]["seq"] == 0
    assert segments[0]["t0_s"] == 0.0
    assert segments[0]["t1_s"] == 1.2
    assert segments[0]["text"] == "hello world"
    assert segments[0]["lang"] == "en"
    assert segments[0]["emotion"] == "HAPPY"
    assert stt["calls"][0]["language"] == "yue"  # hint forwarded

    # Second chunk: seq increments and t0 continues from buffered pcm
    # (the wav we post decodes to 0.1s of pcm, but the engine reports the
    # segment offsets — base is prior pcm length).
    resp = _post_chunk(client, rid)
    assert resp.status_code == 200, resp.text
    assert resp.json()["segments"][0]["seq"] == 1

    resp = client.post(f"/api/recordings/{rid}/finalize", json={})
    assert resp.status_code == 200, resp.text
    final = resp.json()
    assert final["status"] == "ready"
    assert final["id"] == rid
    assert final["segment_count"] == 2
    # Second chunk's pcm base is the first chunk's 0.1s of buffered audio, so
    # its reported 0.0-1.2s engine segment lands at 0.1-1.3s → max t1_s = 1.3.
    assert final["duration_s"] == pytest.approx(1.3)

    # Storage layout: dated wav + txt/json sidecars; live pcm is gone.
    date = rec["started_at"][:10]
    wav_path = rec_dir / "processed" / date / f"{rid}.wav"
    txt_path = rec_dir / "transcripts" / date / f"{rid}.txt"
    json_path = rec_dir / "transcripts" / date / f"{rid}.json"
    assert wav_path.is_file()
    assert txt_path.is_file() and "hello world" in txt_path.read_text()
    meta = json.loads(json_path.read_text())
    assert meta["id"] == rid and meta["lang"] == "en"
    assert len(meta["segments"]) == 2
    assert not (rec_dir / "live" / f"{rid}.pcm").exists()

    # RAG ingest went through once, with the transcript text.
    assert len(ingest) == 1
    assert "hello world" in ingest[0]["text"]

    # Detail: segments + audio_url per contract.
    resp = client.get(f"/api/recordings/{rid}")
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["status"] == "ready"
    assert detail["audio_url"] == f"/api/recordings/{rid}/audio"
    assert len(detail["segments"]) == 2
    assert detail["title"] == "standup"

    resp = client.get(detail["audio_url"])
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content[:4] == b"RIFF"

    # List: the row with count + emotions.
    resp = client.get("/api/recordings")
    assert resp.status_code == 200
    listing = resp.json()
    assert listing["total"] == 1
    row = listing["recordings"][0]
    assert row["id"] == rid
    assert row["segment_count"] == 2
    assert row["emotions"] == ["HAPPY"]
    assert row["source"] == "widget"


def test_finalize_is_idempotent(client):
    rid = _start(client)["id"]
    _post_chunk(client, rid)
    first = client.post(f"/api/recordings/{rid}/finalize", json={})
    assert first.status_code == 200
    again = client.post(f"/api/recordings/{rid}/finalize", json={})
    assert again.status_code == 200
    assert again.json()["status"] == "ready"
    assert again.json()["segment_count"] == first.json()["segment_count"]


def test_segments_404_on_non_recording_session(client):
    rid = _start(client)["id"]
    _post_chunk(client, rid)
    client.post(f"/api/recordings/{rid}/finalize", json={})
    resp = _post_chunk(client, rid)
    assert resp.status_code == 404


def test_abort_discards_session(client, rec_dir):
    rid = _start(client)["id"]
    _post_chunk(client, rid)
    assert (rec_dir / "live" / f"{rid}.pcm").exists()
    resp = client.post(f"/api/recordings/{rid}/abort")
    assert resp.status_code == 204
    assert not (rec_dir / "live" / f"{rid}.pcm").exists()
    assert client.get(f"/api/recordings/{rid}").status_code == 404
    # Aborting a finished session is also a 404.
    rid2 = _start(client)["id"]
    client.post(f"/api/recordings/{rid2}/finalize", json={})
    assert client.post(f"/api/recordings/{rid2}/abort").status_code == 404


def test_finalize_title_and_duration_override(client):
    rid = _start(client)["id"]
    _post_chunk(client, rid)
    resp = client.post(
        f"/api/recordings/{rid}/finalize",
        json={"title": "Vicky call", "duration_s": 111.5},
    )
    assert resp.status_code == 200
    assert resp.json()["duration_s"] == 111.5
    assert client.get(f"/api/recordings/{rid}").json()["title"] == "Vicky call"


def test_empty_transcription_returns_empty_segments(client, stt):
    stt["result"] = {"text": "", "segments": [], "duration_s": 0.4}
    rid = _start(client)["id"]
    resp = _post_chunk(client, rid)
    assert resp.status_code == 200
    assert resp.json() == {"segments": []}


def test_multipart_chunk(client):
    rid = _start(client)["id"]
    resp = client.post(
        f"/api/recordings/{rid}/segments",
        files={"audio": ("chunk.wav", _wav_bytes(), "audio/wav")},
    )
    assert resp.status_code == 200
    assert len(resp.json()["segments"]) == 1


def test_client_t0_s_positions_segment(client, stt):
    stt["result"] = {
        "text": "late", "duration_s": 1.0,
        "segments": [{"start_s": 0.0, "end_s": 1.0, "text": "late",
                      "lang": "en", "emotion": None, "event": None}],
    }
    rid = _start(client)["id"]
    resp = _post_chunk(client, rid, client_t0_s=42.5)
    seg = resp.json()["segments"][0]
    assert seg["t0_s"] == 42.5 and seg["t1_s"] == 43.5


def test_non_wav_chunk_decoded_via_ffmpeg(client, monkeypatch):
    """mp4 chunks go through decode_to_wav16 — stubbed here (no ffmpeg in CI)."""
    calls = []

    def fake_decode(src, dst, **kwargs):
        calls.append(src)
        Path(dst).write_bytes(_wav_bytes())
        return dst

    monkeypatch.setattr(recordings_stt, "decode_to_wav16", fake_decode)
    rid = _start(client)["id"]
    resp = _post_chunk(
        client, rid, wav=b"\x00\x00\x00\x1cftypM4A fake-mp4",
        mime_type="audio/mp4",
    )
    assert resp.status_code == 200
    assert calls  # ffmpeg path taken


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_start_validation(client):
    assert (
        client.post("/api/recordings", json={"source": "pigeon"}).status_code
        == 400
    )
    assert (
        client.post(
            "/api/recordings",
            json={"source": "widget", "language_hint": "klingon"},
        ).status_code
        == 400
    )


def test_segments_404_on_missing_id(client):
    resp = client.post(
        "/api/recordings/rec_missing/segments",
        json={"audio": base64.b64encode(_wav_bytes()).decode(),
              "mime_type": "audio/wav"},
    )
    assert resp.status_code == 404


def test_segments_bad_mime(client):
    rid = _start(client)["id"]
    resp = _post_chunk(client, rid, mime_type="application/zip")
    assert resp.status_code == 400


def test_segments_bad_base64(client):
    rid = _start(client)["id"]
    resp = client.post(
        f"/api/recordings/{rid}/segments",
        json={"audio": "!!!not-base64!!!", "mime_type": "audio/wav"},
    )
    assert resp.status_code == 400


def test_segments_oversize(client, monkeypatch):
    monkeypatch.setattr(recordings_api, "MAX_CHUNK_BYTES", 64)
    rid = _start(client)["id"]
    resp = _post_chunk(client, rid, wav=b"x" * 128)
    assert resp.status_code == 413


def test_stt_unreachable_is_503(client, stt):
    stt["error"] = recordings_stt.SttUnavailableError("down")
    rid = _start(client)["id"]
    assert _post_chunk(client, rid).status_code == 503


def test_stt_client_error_maps_400(client, stt):
    stt["error"] = recordings_stt.SttError("bad audio", status=400)
    rid = _start(client)["id"]
    assert _post_chunk(client, rid).status_code == 400


def test_missing_recording_404s(client):
    assert client.get("/api/recordings/rec_nope").status_code == 404
    assert client.patch(
        "/api/recordings/rec_nope", json={"starred": True}
    ).status_code == 404
    assert client.delete("/api/recordings/rec_nope").status_code == 404
    assert (
        client.post("/api/recordings/rec_nope/finalize", json={}).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------


def test_patch_and_delete(client, rec_dir):
    rid = _start(client)["id"]
    _post_chunk(client, rid)
    client.post(f"/api/recordings/{rid}/finalize", json={})
    date = client.get(f"/api/recordings/{rid}").json()["started_at"][:10]

    resp = client.patch(f"/api/recordings/{rid}",
                        json={"title": "renamed", "starred": True})
    assert resp.status_code == 200
    assert resp.json()["title"] == "renamed"
    assert resp.json()["starred"] is True
    assert client.patch(f"/api/recordings/{rid}", json={}).status_code == 400

    rows = client.get("/api/recordings", params={"starred": "1"}).json()
    assert rows["total"] == 1
    rows = client.get(
        "/api/recordings", params={"q": "hello world"}
    ).json()
    assert rows["total"] == 1  # segment text search

    resp = client.delete(f"/api/recordings/{rid}")
    assert resp.status_code == 204
    assert client.get(f"/api/recordings/{rid}").status_code == 404
    assert not (rec_dir / "processed" / date / f"{rid}.wav").exists()
    assert not (rec_dir / "transcripts" / date / f"{rid}.txt").exists()
    assert not (rec_dir / "transcripts" / date / f"{rid}.json").exists()


def test_list_filters(client):
    a = _start(client, source="widget")["id"]
    _post_chunk(client, a)
    client.post(f"/api/recordings/{a}/finalize", json={})

    resp = client.post(
        "/api/recordings/import",
        files={"file": ("memo.m4a", b"\x00fake", "audio/mp4")},
    )
    assert resp.status_code == 201
    imp = resp.json()
    assert imp["status"] == "processing"

    rows = client.get("/api/recordings", params={"source": "upload"}).json()
    assert rows["total"] == 1
    assert rows["recordings"][0]["id"] == imp["id"]
    assert rows["recordings"][0]["title"] == "memo.m4a"

    rows = client.get("/api/recordings", params={"source": "widget"}).json()
    assert rows["total"] == 1 and rows["recordings"][0]["id"] == a

    today = recordings_db.utcnow_iso()[:10]
    rows = client.get("/api/recordings", params={"from": today}).json()
    assert rows["total"] == 2
    rows = client.get("/api/recordings", params={"to": "1999-01-01"}).json()
    assert rows["total"] == 0
    # The contract's param is literally `from` — not `from_`.
    rows = client.get(f"/api/recordings?from={today}").json()
    assert rows["total"] == 2


def test_import_validation(client, rec_dir):
    resp = client.post(
        "/api/recordings/import",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert resp.status_code == 400
    resp = client.post("/api/recordings/import", data={})
    assert resp.status_code == 400


def test_audio_404_when_none_stored(client):
    # An unfinalized session has no audio_path.
    rid = _start(client)["id"]
    assert client.get(f"/api/recordings/{rid}/audio").status_code == 404
    assert client.get(f"/api/recordings/{rid}").json()["audio_url"] is None


def test_disabled_feature_404s(client, tmp_path):
    from hermes_constants import get_hermes_home

    home = Path(get_hermes_home())
    (home / "config.yaml").write_text(
        'recordings:\n  enabled: false\n  dir: "/tmp/nowhere"\n',
        encoding="utf-8",
    )
    assert client.get("/api/recordings").status_code == 404
    assert (
        client.post("/api/recordings", json={"source": "widget"}).status_code
        == 404
    )
