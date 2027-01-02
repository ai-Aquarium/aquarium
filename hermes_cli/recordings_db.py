"""The recordings store: ``recordings.db`` plus the on-disk layout around it.

One sqlite database per recordings directory holds the two frozen-schema
tables the audio-archive pipeline (plans/2027-01-02-audio-archive-pipeline.md,
PR2) defined for the web API and the batch worker:

    recordings(id PK, title, source, status, language_hint, started_at,
               duration_s, lang, audio_path, transcript_path,
               starred DEFAULT 0, created_at, updated_at)
    recording_segments(id PK, recording_id FK, seq, t0_s, t1_s, text,
                       lang, emotion, event)

Everything else on disk hangs off the same root:

    <dir>/incoming/                  drop zone the batch worker scans
    <dir>/live/<id>.pcm              buffered s16le of an open session
    <dir>/processed/YYYY-MM-DD/      kept audio, dated by started_at
    <dir>/transcripts/YYYY-MM-DD/    <id>.txt + <id>.json sidecars
    <dir>/recordings.db              this file

The directory defaults to ``/opt/data/recordings`` (the deployment layout);
``recordings.dir`` in ``config.yaml`` overrides it — which is also how tests
and off-box development point the feature somewhere writable. Every setting
lives under the ``recordings:`` block (``enabled``, ``dir``, ``stt_url``,
``language``, ``keep_audio``, ``segment_seconds``); no env vars.

The db is deliberately principal-free: recordings are box-local artifacts,
and the only consumer that needs an identity — the RAG ingest at finalize —
resolves one at call time. Access control happens at the API middleware and
the filesystem modes (``root:hermes`` / ``hermes:hermes`` 0700-0750, closed
by ``deploy/hermes-close-data``), not in rows.
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger(__name__)

#: Where the archive lives when ``recordings.dir`` is not set. The deployment
#: layout (/opt/data/...) matches the other box-local stores the pollers and
#: timers share.
DEFAULT_RECORDINGS_DIR = "/opt/data/recordings"
DEFAULT_STT_URL = "http://127.0.0.1:8792"
DEFAULT_LANGUAGE = "auto"

#: The frozen enumerations from the plan's API contract.
SOURCES = ("widget", "upload", "folder", "gateway")
STATUSES = ("recording", "processing", "ready", "failed")
LANGUAGES = ("auto", "en", "zh", "yue", "ja", "ko")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id              TEXT PRIMARY KEY,
    title           TEXT,
    source          TEXT NOT NULL,
    status          TEXT NOT NULL,
    language_hint   TEXT,
    started_at      TEXT NOT NULL,
    duration_s      REAL,
    lang            TEXT,
    audio_path      TEXT,
    transcript_path TEXT,
    starred         INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recording_segments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id    TEXT NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    t0_s            REAL NOT NULL,
    t1_s            REAL NOT NULL,
    text            TEXT NOT NULL,
    lang            TEXT,
    emotion         TEXT,
    event           TEXT
);
CREATE INDEX IF NOT EXISTS idx_recording_segments_rec
    ON recording_segments(recording_id, seq);
CREATE INDEX IF NOT EXISTS idx_recordings_started ON recordings(started_at);
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings(status);
"""

_INIT_LOCK = threading.Lock()
_INITIALIZED: set[str] = set()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def settings(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The ``recordings:`` block with defaults applied.

    ``load_config()`` deep-merges ``DEFAULT_CONFIG``, so on a normal read the
    keys are already there; the fallbacks keep this safe for callers holding a
    partial dict (tests, a stripped config).
    """
    if config is None:
        from hermes_cli.config import load_config

        config = load_config()
    raw = config.get("recordings")
    block = raw if isinstance(raw, dict) else {}
    return {
        "enabled": bool(block.get("enabled", True)),
        "dir": str(block.get("dir") or DEFAULT_RECORDINGS_DIR),
        "stt_url": str(block.get("stt_url") or DEFAULT_STT_URL).rstrip("/"),
        "language": str(block.get("language") or DEFAULT_LANGUAGE),
        "keep_audio": bool(block.get("keep_audio", True)),
        "segment_seconds": float(block.get("segment_seconds") or 30),
        "stt_timeout_seconds": float(block.get("stt_timeout_seconds") or 1800),
    }


def enabled(config: Optional[Dict[str, Any]] = None) -> bool:
    return settings(config)["enabled"]


def recordings_dir(config: Optional[Dict[str, Any]] = None) -> Path:
    return Path(settings(config)["dir"]).expanduser()


def ensure_layout(root: Path) -> None:
    """Create the storage tree, private to the owning account (0700).

    Box installs pre-create the root via the unit's ``install -d`` so the
    ownership is exact; this is the safety net for first-run and off-box.
    Existing directories are left alone — the mode on the deployed root is
    owned by ``deploy/hermes-close-data`` (0750 root/hermes:hermes), and
    re-chmod'ing here would fight it on every API call.
    """
    for child in (root, root / "incoming", root / "live",
                  root / "processed", root / "transcripts"):
        if child.exists():
            continue
        child.mkdir(parents=True, exist_ok=True)
        try:
            child.chmod(0o700)
        except OSError:  # best-effort on filesystems without modes
            pass


# ---------------------------------------------------------------------------
# IDs and time
# ---------------------------------------------------------------------------

#: Crockford base32 — ULID's alphabet, so ids sort by creation time.
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_recording_id() -> str:
    """``rec_<ulid>``: 48-bit ms timestamp + 80-bit randomness, base32."""
    ms = int(time.time() * 1000) & ((1 << 48) - 1)
    value = (ms << 80) | secrets.randbits(80)
    chars: List[str] = []
    for _ in range(26):
        value, rem = divmod(value, 32)
        chars.append(_CROCKFORD[rem])
    return "rec_" + "".join(reversed(chars))


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def iso_from_timestamp(ts: float) -> str:
    """A POSIX mtime as the ISO string rows carry (worker: file drops)."""
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------


def db_path(root: Path) -> Path:
    return Path(root) / "recordings.db"


@contextmanager
def connect(root: Path) -> Iterator[sqlite3.Connection]:
    """Open the store under ``root``, creating the schema on first use.

    WAL + busy_timeout like the other box sqlite stores: the API appends
    segments while a scan is mid-transcribe, so readers must not serialize
    against a writer.
    """
    path = db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        key = str(path.resolve())
        if key not in _INITIALIZED:
            with _INIT_LOCK:
                if key not in _INITIALIZED:
                    try:
                        conn.execute("PRAGMA journal_mode=WAL")
                    except sqlite3.DatabaseError:
                        pass
                    conn.executescript(_SCHEMA)
                    _INITIALIZED.add(key)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _row_to_recording(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "source": row["source"],
        "status": row["status"],
        "language_hint": row["language_hint"],
        "started_at": row["started_at"],
        "duration_s": row["duration_s"],
        "lang": row["lang"],
        "audio_path": row["audio_path"],
        "transcript_path": row["transcript_path"],
        "starred": bool(row["starred"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_segment(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "seq": row["seq"],
        "t0_s": row["t0_s"],
        "t1_s": row["t1_s"],
        "text": row["text"],
        "lang": row["lang"],
        "emotion": row["emotion"],
        "event": row["event"],
    }


# ---------------------------------------------------------------------------
# Recordings CRUD
# ---------------------------------------------------------------------------


def create_recording(
    root: Path,
    *,
    recording_id: Optional[str] = None,
    source: str,
    status: str = "recording",
    title: Optional[str] = None,
    language_hint: Optional[str] = None,
    started_at: Optional[str] = None,
    audio_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Insert a new row and return it. ``id``/``started_at`` default sanely."""
    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    if status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    rid = recording_id or new_recording_id()
    now = utcnow_iso()
    started = started_at or now
    with connect(root) as conn:
        conn.execute(
            """
            INSERT INTO recordings
                (id, title, source, status, language_hint, started_at,
                 audio_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (rid, title, source, status, language_hint, started,
             audio_path, now, now),
        )
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (rid,)
        ).fetchone()
    assert row is not None  # just inserted
    return _row_to_recording(row)


def get_recording(root: Path, recording_id: str) -> Optional[Dict[str, Any]]:
    with connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
    return _row_to_recording(row) if row is not None else None


def find_by_audio_path(root: Path, audio_path: str) -> Optional[Dict[str, Any]]:
    """The row an incoming/ file already belongs to (import), if any."""
    with connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE audio_path = ?", (str(audio_path),)
        ).fetchone()
    return _row_to_recording(row) if row is not None else None


_UPDATEABLE = (
    "title", "status", "language_hint", "started_at", "duration_s", "lang",
    "audio_path", "transcript_path", "starred",
)


def update_recording(
    root: Path, recording_id: str, **fields: Any
) -> Optional[Dict[str, Any]]:
    """Set the given columns; returns the updated row, or None if absent."""
    bad = set(fields) - set(_UPDATEABLE)
    if bad:
        raise ValueError(f"cannot update columns: {', '.join(sorted(bad))}")
    assignments = [f"{name} = ?" for name in fields]
    params = [
        int(v) if name == "starred" else v for name, v in fields.items()
    ]
    assignments.append("updated_at = ?")
    params.append(utcnow_iso())
    params.append(recording_id)
    with connect(root) as conn:
        conn.execute(
            f"UPDATE recordings SET {', '.join(assignments)} WHERE id = ?",
            params,
        )
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
    return _row_to_recording(row) if row is not None else None


def delete_recording(root: Path, recording_id: str) -> Optional[Dict[str, Any]]:
    """Remove the row (segments cascade) and return what was deleted."""
    with connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))
    return _row_to_recording(row)


def list_recordings(
    root: Path,
    *,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    lang: Optional[str] = None,
    source: Optional[str] = None,
    query: Optional[str] = None,
    starred: Optional[bool] = None,
    limit: int = 50,
    offset: int = 0,
) -> Tuple[List[Dict[str, Any]], int]:
    """A page of rows matching the filters, newest first, plus the total.

    ``query`` matches the title or any segment's text — the recall search the
    archive exists for. Each row carries ``segment_count`` and ``emotions``
    (the distinct SenseVoice emotion tags its segments collected).
    """
    clauses: List[str] = []
    params: List[Any] = []
    if date_from:
        clauses.append("substr(r.started_at, 1, 10) >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("substr(r.started_at, 1, 10) <= ?")
        params.append(date_to)
    if lang:
        clauses.append("r.lang = ?")
        params.append(lang)
    if source:
        clauses.append("r.source = ?")
        params.append(source)
    if starred is not None:
        clauses.append("r.starred = ?")
        params.append(1 if starred else 0)
    if query:
        clauses.append(
            "(r.title LIKE ? ESCAPE '\\' OR EXISTS ("
            "SELECT 1 FROM recording_segments s"
            " WHERE s.recording_id = r.id AND s.text LIKE ? ESCAPE '\\'))"
        )
        needle = f"%{_escape_like(query)}%"
        params.extend((needle, needle))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with connect(root) as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM recordings r {where}", params
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT r.*,
                   (SELECT COUNT(*) FROM recording_segments s
                     WHERE s.recording_id = r.id) AS segment_count,
                   (SELECT GROUP_CONCAT(DISTINCT s2.emotion)
                      FROM recording_segments s2
                     WHERE s2.recording_id = r.id AND s2.emotion IS NOT NULL
                       AND s2.emotion != '') AS emotions_csv
            FROM recordings r
            {where}
            ORDER BY r.started_at DESC
            LIMIT ? OFFSET ?
            """,
            (*params, max(1, int(limit)), max(0, int(offset))),
        ).fetchall()

    out: List[Dict[str, Any]] = []
    for row in rows:
        rec = _row_to_recording(row)
        rec["segment_count"] = int(row["segment_count"])
        rec["emotions"] = [
            e for e in (row["emotions_csv"] or "").split(",") if e
        ]
        out.append(rec)
    return out, int(total)


def _escape_like(value: str) -> str:
    return (
        value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )


# ---------------------------------------------------------------------------
# Segments
# ---------------------------------------------------------------------------


def append_segments(
    root: Path, recording_id: str, segments: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Append rows after the current max ``seq``; returns them with ids."""
    if not segments:
        return []
    with connect(root) as conn:
        seq = (
            conn.execute(
                "SELECT COALESCE(MAX(seq), -1) + 1 FROM recording_segments"
                " WHERE recording_id = ?",
                (recording_id,),
            ).fetchone()[0]
        )
        inserted: List[Dict[str, Any]] = []
        for segment in segments:
            cursor = conn.execute(
                """
                INSERT INTO recording_segments
                    (recording_id, seq, t0_s, t1_s, text, lang, emotion, event)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    recording_id,
                    seq,
                    float(segment["t0_s"]),
                    float(segment["t1_s"]),
                    str(segment["text"]),
                    segment.get("lang"),
                    segment.get("emotion"),
                    segment.get("event"),
                ),
            )
            inserted.append(
                {
                    "id": cursor.lastrowid,
                    "seq": seq,
                    "t0_s": float(segment["t0_s"]),
                    "t1_s": float(segment["t1_s"]),
                    "text": str(segment["text"]),
                    "lang": segment.get("lang"),
                    "emotion": segment.get("emotion"),
                    "event": segment.get("event"),
                }
            )
            seq += 1
    return inserted


def segments_for(root: Path, recording_id: str) -> List[Dict[str, Any]]:
    with connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM recording_segments WHERE recording_id = ?"
            " ORDER BY seq",
            (recording_id,),
        ).fetchall()
    return [_row_to_segment(row) for row in rows]


def dominant_lang(root: Path, recording_id: str) -> Optional[str]:
    """The language covering the most segment seconds, for the row's ``lang``."""
    with connect(root) as conn:
        row = conn.execute(
            """
            SELECT lang, SUM(t1_s - t0_s) AS covered
            FROM recording_segments
            WHERE recording_id = ? AND lang IS NOT NULL AND lang != ''
            GROUP BY lang ORDER BY covered DESC LIMIT 1
            """,
            (recording_id,),
        ).fetchone()
    return str(row["lang"]) if row is not None else None
