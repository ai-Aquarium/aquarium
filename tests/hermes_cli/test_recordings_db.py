"""recordings.db — schema, CRUD, and the list filters the contract exposes.

Everything runs against a throwaway directory under tmp_path; no postgres,
no config — ``recordings_db`` takes the root it is given.
"""

from __future__ import annotations

import stat

import pytest

from hermes_cli import recordings_db


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "recordings"
    recordings_db.ensure_layout(root)
    return root


def _mk(root, **kwargs):
    kwargs.setdefault("source", "widget")
    return recordings_db.create_recording(root, **kwargs)


def test_id_is_rec_prefixed_ulid():
    a = recordings_db.new_recording_id()
    b = recordings_db.new_recording_id()
    assert a.startswith("rec_") and b.startswith("rec_")
    assert len(a) == len("rec_") + 26
    assert a != b
    # The leading characters are the millisecond timestamp, so ids sort by
    # creation time at any granularity coarser than a millisecond (same-ms
    # order is random — that is plain ULID behavior, not a bug).


def test_create_defaults_and_roundtrip(root):
    rec = _mk(root, title="standup", language_hint="yue")
    got = recordings_db.get_recording(root, rec["id"])
    assert got is not None
    assert got["id"] == rec["id"]
    assert got["title"] == "standup"
    assert got["status"] == "recording"
    assert got["source"] == "widget"
    assert got["language_hint"] == "yue"
    assert got["starred"] is False
    assert got["started_at"]
    assert recordings_db.get_recording(root, "rec_missing") is None


def test_create_rejects_unknown_source_and_status(root):
    with pytest.raises(ValueError):
        _mk(root, source="pigeon")
    with pytest.raises(ValueError):
        _mk(root, status="vibes")


def test_update_and_starred(root):
    rec = _mk(root)
    updated = recordings_db.update_recording(
        root, rec["id"], title="call", starred=True, status="ready"
    )
    assert updated is not None
    assert updated["title"] == "call"
    assert updated["starred"] is True
    assert updated["status"] == "ready"
    assert updated["updated_at"] >= rec["updated_at"]
    assert (
        recordings_db.update_recording(root, "rec_missing", title="x") is None
    )
    with pytest.raises(ValueError):
        recordings_db.update_recording(root, rec["id"], nonsense=1)


def test_segments_append_increments_seq(root):
    rec = _mk(root)
    first = recordings_db.append_segments(
        root, rec["id"], [{"t0_s": 0.0, "t1_s": 1.5, "text": "hello", "lang": "en"}]
    )
    second = recordings_db.append_segments(
        root,
        rec["id"],
        [
            {"t0_s": 1.5, "t1_s": 3.0, "text": "world", "lang": "en",
             "emotion": "HAPPY"},
        ],
    )
    assert [s["seq"] for s in first] == [0]
    assert [s["seq"] for s in second] == [1]
    assert first[0]["id"] != second[0]["id"]

    stored = recordings_db.segments_for(root, rec["id"])
    assert [s["text"] for s in stored] == ["hello", "world"]
    assert stored[1]["emotion"] == "HAPPY"
    assert stored[1]["event"] is None


def test_delete_cascades_segments(root):
    rec = _mk(root)
    recordings_db.append_segments(
        root, rec["id"], [{"t0_s": 0.0, "t1_s": 1.0, "text": "x"}]
    )
    removed = recordings_db.delete_recording(root, rec["id"])
    assert removed is not None and removed["id"] == rec["id"]
    assert recordings_db.get_recording(root, rec["id"]) is None
    assert recordings_db.segments_for(root, rec["id"]) == []
    assert recordings_db.delete_recording(root, rec["id"]) is None


def test_dominant_lang_picks_most_covered(root):
    rec = _mk(root)
    recordings_db.append_segments(
        root,
        rec["id"],
        [
            {"t0_s": 0.0, "t1_s": 10.0, "text": "a", "lang": "en"},
            {"t0_s": 10.0, "t1_s": 40.0, "text": "b", "lang": "yue"},
            {"t0_s": 40.0, "t1_s": 45.0, "text": "c", "lang": "en"},
        ],
    )
    assert recordings_db.dominant_lang(root, rec["id"]) == "yue"
    empty = _mk(root)
    assert recordings_db.dominant_lang(root, empty["id"]) is None


def test_find_by_audio_path(root):
    rec = recordings_db.create_recording(
        root, source="upload", status="processing",
        audio_path="/x/incoming/rec_1.wav",
    )
    found = recordings_db.find_by_audio_path(root, "/x/incoming/rec_1.wav")
    assert found is not None and found["id"] == rec["id"]
    assert recordings_db.find_by_audio_path(root, "/x/incoming/other.wav") is None


@pytest.fixture
def populated(root):
    def add(**kwargs):
        segments = kwargs.pop("_segments", [])
        rec = _mk(root, **kwargs)
        recordings_db.append_segments(root, rec["id"], segments)
        return rec

    a = add(title="pricing call", started_at="2027-01-02T10:00:00+00:00",
            _segments=[{"t0_s": 0, "t1_s": 5, "text": "the price is forty",
                        "lang": "en", "emotion": "HAPPY"}])
    recordings_db.update_recording(root, a["id"], status="ready", lang="en")
    b = add(title="standup", source="folder",
            started_at="2027-01-03T09:00:00+00:00",
            _segments=[{"t0_s": 0, "t1_s": 5, "text": "下個月", "lang": "yue",
                        "emotion": "SAD"}])
    recordings_db.update_recording(root, b["id"], status="ready", lang="yue",
                                   starred=True)
    return root, a, b


def test_list_newest_first_and_total(populated):
    root, a, b = populated
    rows, total = recordings_db.list_recordings(root)
    assert total == 2
    assert [r["id"] for r in rows] == [b["id"], a["id"]]
    assert rows[0]["segment_count"] == 1
    assert rows[0]["emotions"] == ["SAD"]


def test_list_date_filters(populated):
    root, a, b = populated
    rows, total = recordings_db.list_recordings(root, date_from="2027-01-03")
    assert total == 1 and rows[0]["id"] == b["id"]
    rows, total = recordings_db.list_recordings(root, date_to="2027-01-02")
    assert total == 1 and rows[0]["id"] == a["id"]
    _, total = recordings_db.list_recordings(
        root, date_from="2027-02-01"
    )
    assert total == 0


def test_list_lang_source_starred_filters(populated):
    root, a, b = populated
    rows, _ = recordings_db.list_recordings(root, lang="yue")
    assert [r["id"] for r in rows] == [b["id"]]
    rows, _ = recordings_db.list_recordings(root, source="folder")
    assert [r["id"] for r in rows] == [b["id"]]
    rows, _ = recordings_db.list_recordings(root, starred=True)
    assert [r["id"] for r in rows] == [b["id"]]
    rows, _ = recordings_db.list_recordings(root, starred=False)
    assert [r["id"] for r in rows] == [a["id"]]


def test_list_query_matches_title_and_segment_text(populated):
    root, a, b = populated
    rows, _ = recordings_db.list_recordings(root, query="pricing")
    assert [r["id"] for r in rows] == [a["id"]]
    rows, _ = recordings_db.list_recordings(root, query="forty")
    assert [r["id"] for r in rows] == [a["id"]]
    rows, _ = recordings_db.list_recordings(root, query="下個月")
    assert [r["id"] for r in rows] == [b["id"]]
    rows, _ = recordings_db.list_recordings(root, query="nomatch")
    assert rows == []
    # LIKE metacharacters in q are literal, not wildcards.
    rows, _ = recordings_db.list_recordings(root, query="100%")
    assert rows == []


def test_list_pagination(populated):
    root, a, b = populated
    rows, total = recordings_db.list_recordings(root, limit=1, offset=0)
    assert total == 2 and rows[0]["id"] == b["id"]
    rows, total = recordings_db.list_recordings(root, limit=1, offset=1)
    assert total == 2 and rows[0]["id"] == a["id"]


def test_ensure_layout_modes(tmp_path):
    root = tmp_path / "rec"
    recordings_db.ensure_layout(root)
    for name in ("", "incoming", "live", "processed", "transcripts"):
        mode = stat.S_IMODE((root / name).stat().st_mode)
        assert mode == 0o700


def test_settings_defaults_and_override():
    merged = recordings_db.settings({})
    assert merged["enabled"] is True
    assert merged["dir"] == recordings_db.DEFAULT_RECORDINGS_DIR
    assert merged["stt_url"] == recordings_db.DEFAULT_STT_URL
    assert merged["language"] == "auto"
    merged = recordings_db.settings(
        {"recordings": {"dir": "/tmp/r", "enabled": False,
                        "stt_url": "http://x:1/", "language": "yue",
                        "keep_audio": False}}
    )
    assert merged["enabled"] is False
    assert merged["dir"] == "/tmp/r"
    assert merged["stt_url"] == "http://x:1"
    assert merged["language"] == "yue"
    assert merged["keep_audio"] is False
