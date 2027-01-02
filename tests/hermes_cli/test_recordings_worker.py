"""recordings_worker — the folder-drop scan, end to end on a temp dir.

SenseVoice, ffmpeg, and the memory tier are all absent in CI, so the three
seams (``decode``, ``transcribe``, ``ingest``) are stubbed; the directory
moves, recordings.db transitions, and sidecar files are real.
"""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import pytest

from hermes_cli import recordings_db, recordings_stt, recordings_worker


def _wav_bytes(seconds: float = 0.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buf.getvalue()


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "recordings"
    recordings_db.ensure_layout(root)
    return root


@pytest.fixture
def decode(monkeypatch):
    """ffmpeg stand-in: emit a real wav at the dst path it was asked for."""

    def fake_decode(src, dst, **kwargs):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(_wav_bytes())
        return Path(dst)

    return fake_decode


@pytest.fixture
def transcribe():
    calls = []

    def fake(stt_url, *, path=None, data=None, language="auto", **kwargs):
        calls.append({"path": path, "language": language, "stt_url": stt_url})
        return {
            "text": "the price is forty",
            "segments": [
                {"start_s": 0.0, "end_s": 4.2, "text": "the price is forty",
                 "lang": "en", "emotion": "HAPPY", "event": None},
            ],
            "duration_s": 4.2,
            "elapsed_s": 0.3,
            "model": "sense-voice-int8",
        }

    fake.calls = calls
    return fake


def _drop(root, name="memo.wav"):
    path = Path(root) / "incoming" / name
    path.write_bytes(_wav_bytes())
    return path


def test_scan_folder_drop_end_to_end(root, decode, transcribe):
    path = _drop(root, "meeting.m4a")
    ingested = []

    def _ingest(p):
        ingested.append(p)
        return True

    summary = recordings_worker.scan(
        root,
        stt_url="http://127.0.0.1:8792",
        language="auto",
        decode=decode,
        transcribe=transcribe,
        ingest=_ingest,
    )
    assert summary.seen == 1
    assert summary.transcribed == 1
    assert summary.ingested == 1
    assert not summary.failed

    # Row created as a folder drop, flipped to ready.
    rows, total = recordings_db.list_recordings(root)
    assert total == 1
    rec = rows[0]
    assert rec["source"] == "folder"
    assert rec["status"] == "ready"
    assert rec["title"] == "meeting.m4a"
    assert rec["duration_s"] == pytest.approx(4.2)
    assert rec["lang"] == "en"

    date = rec["started_at"][:10]
    # Audio moved out of incoming into the dated processed dir.
    assert not path.exists()
    moved = root / "processed" / date / "meeting.m4a"
    assert moved.is_file()
    assert rec["audio_path"] == str(moved)
    # Sidecars written.
    txt = root / "transcripts" / date / f"{rec['id']}.txt"
    assert txt.is_file()
    assert "the price is forty" in txt.read_text()
    meta = json.loads((txt.with_suffix(".json")).read_text())
    assert meta["model"] == "sense-voice-int8"
    assert meta["segments"][0]["lang"] == "en"
    assert rec["transcript_path"] == str(txt)
    # The ingest callback got the transcript file.
    assert ingested == [txt]
    # Segment rows landed.
    segments = recordings_db.segments_for(root, rec["id"])
    assert len(segments) == 1 and segments[0]["t1_s"] == 4.2
    # The sidecar saw a wav path and the language hint.
    assert transcribe.calls[0]["language"] == "auto"
    assert str(transcribe.calls[0]["path"]).endswith(".wav")


def test_scan_continues_an_import_row(root, decode, transcribe):
    """An API import already owns a row — the scan continues it, not dupes."""
    target = _drop(root, "rec_imp.wav")
    rec = recordings_db.create_recording(
        root, source="upload", status="processing", title="my upload",
        audio_path=str(target),
    )
    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=transcribe
    )
    assert summary.transcribed == 1
    rows, total = recordings_db.list_recordings(root)
    assert total == 1
    assert rows[0]["id"] == rec["id"]
    assert rows[0]["source"] == "upload"  # not rewritten to folder
    assert rows[0]["title"] == "my upload"
    assert rows[0]["status"] == "ready"


def test_engine_refusal_marks_failed_and_is_not_retried(root, decode):
    _drop(root, "broken.webm")

    def refusing(stt_url, **kwargs):
        raise recordings_stt.SttError("engine said no", status=400)

    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=refusing
    )
    assert summary.transcribed == 0
    assert len(summary.failed) == 1
    rows, _ = recordings_db.list_recordings(root)
    assert rows[0]["status"] == "failed"
    # File stays in incoming/ for an operator to inspect…
    assert (root / "incoming" / "broken.webm").is_file()
    # …but a later scan does not hammer it again.
    again = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=refusing
    )
    assert again.seen == 1
    assert again.transcribed == 0
    assert again.skipped == 1
    assert not again.failed


def test_unreachable_engine_aborts_the_pass(root, decode):
    _drop(root, "a.wav")
    _drop(root, "b.wav")

    def down(stt_url, **kwargs):
        raise recordings_stt.SttUnavailableError("connection refused")

    with pytest.raises(recordings_stt.SttUnavailableError):
        recordings_worker.scan(root, stt_url="x", decode=decode, transcribe=down)
    # The row stays "processing" — the next timer run retries it.
    rows, _ = recordings_db.list_recordings(root)
    assert rows and all(r["status"] == "processing" for r in rows)
    assert (root / "incoming" / "a.wav").is_file()


def test_keep_audio_false_removes_source(root, decode, transcribe):
    path = _drop(root, "tmp.m4a")
    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=transcribe,
        keep_audio=False,
    )
    assert summary.transcribed == 1
    assert not path.exists()
    rec = recordings_db.list_recordings(root)[0][0]
    assert rec["audio_path"] is None
    assert rec["status"] == "ready"


def test_ingest_skip_is_not_counted(root, decode, transcribe):
    _drop(root, "meeting.m4a")
    seen = []

    def _ingest(p):
        seen.append(p)
        return False  # principal missing — callback skipped, like _make_ingest

    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=transcribe, ingest=_ingest,
    )
    assert summary.transcribed == 1
    assert summary.ingested == 0
    assert seen  # the callback still ran


def test_non_audio_files_are_skipped(root, decode, transcribe):
    (root / "incoming" / "notes.txt").write_text("not audio")
    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=transcribe
    )
    assert summary.seen == 0
    assert summary.skipped == 1
    assert recordings_db.list_recordings(root)[1] == 0


def test_empty_incoming_is_a_noop(root, decode, transcribe):
    summary = recordings_worker.scan(
        root, stt_url="x", decode=decode, transcribe=transcribe
    )
    assert summary == recordings_worker.ScanSummary()
