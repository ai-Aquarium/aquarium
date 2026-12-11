"""Per-user list of recently finished chats, project chats and project runs.

Powers agent-home's ``FinishedView`` bar: items that finished while the user
was away (or on another device) stay listed until opened (``/seen``),
dismissed (``/dismiss``), cleared (``/clear``), or 24 hours old.

Stored in a small SQLite database under ``<root>/auth/activity_finished.db``
(WAL mode, ``busy_timeout``) so both the web server (chat turns) and any
worker/CLI process closing project runs can write safely. ``<root>`` is the
box root (:func:`hermes_constants.get_default_hermes_root`), matching
:mod:`hermes_cli.user_prefs`: finished items belong to the signed-in login
across profiles.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

import hermes_constants

logger = logging.getLogger(__name__)

#: Entries older than 24 hours are dropped and pruned.
TTL_SECONDS = 24 * 60 * 60
#: Maximum rows returned by ``GET /api/activity/finished``.
MAX_ITEMS = 50

VALID_KINDS = ("chat", "project_chat", "project_run")
VALID_OUTCOMES = ("done", "error", "failed", "cancelled")

_NON_HUMAN_TRIGGERS = frozenset({"projects", "system"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_finished (
    user_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    item_id     TEXT NOT NULL,
    name        TEXT NOT NULL,
    finished_at REAL NOT NULL,
    href        TEXT,
    profile     TEXT,
    outcome     TEXT NOT NULL,
    PRIMARY KEY (user_id, kind, item_id)
);
CREATE INDEX IF NOT EXISTS idx_activity_finished_user_time
    ON activity_finished (user_id, finished_at DESC);
"""


def db_path() -> Path:
    """Path to the box-wide finished-activity SQLite database."""
    return hermes_constants.get_default_hermes_root() / "auth" / "activity_finished.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_SCHEMA)
    return conn


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "kind": row["kind"],
        "id": row["item_id"],
        "name": row["name"],
        "finished_at": float(row["finished_at"]),
        "href": row["href"],
        "profile": row["profile"] or None,
        "outcome": row["outcome"],
    }


def record(
    user_id: str,
    *,
    kind: str,
    item_id: str,
    name: str,
    href: Optional[str],
    profile: Optional[str] = None,
    outcome: str = "done",
    finished_at: Optional[float] = None,
) -> dict[str, Any]:
    """Record or update a finished item for ``user_id``."""
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("user_id is required")
    if kind not in VALID_KINDS:
        raise ValueError(f"kind must be one of {', '.join(VALID_KINDS)}")
    if not isinstance(item_id, str) or not item_id.strip():
        raise ValueError("item_id is required")
    if outcome not in VALID_OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(VALID_OUTCOMES)}")

    clean_name = (name or "").strip()[:120] or kind
    ts = float(finished_at if finished_at is not None else time.time())
    clean_profile = profile or None

    with closing(_connect()) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO activity_finished
                    (user_id, kind, item_id, name, finished_at, href, profile, outcome)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, kind, item_id) DO UPDATE SET
                    name = excluded.name,
                    finished_at = excluded.finished_at,
                    href = excluded.href,
                    profile = excluded.profile,
                    outcome = excluded.outcome
                """,
                (user_id, kind, item_id, clean_name, ts, href, clean_profile, outcome),
            )
    return {
        "kind": kind,
        "id": item_id,
        "name": clean_name,
        "finished_at": ts,
        "href": href,
        "profile": clean_profile,
        "outcome": outcome,
    }


def list_items(user_id: str, *, now: Optional[float] = None) -> list[dict[str, Any]]:
    """Return ``user_id``'s unfinished-to-view items, newest first (max 50).

    Entries older than :data:`TTL_SECONDS` (24 h) are pruned and omitted.
    """
    if not isinstance(user_id, str) or not user_id.strip():
        return []
    cutoff = float(now if now is not None else time.time()) - TTL_SECONDS
    with closing(_connect()) as conn:
        with conn:
            conn.execute(
                "DELETE FROM activity_finished WHERE finished_at < ?", (cutoff,)
            )
        rows = conn.execute(
            """
            SELECT kind, item_id, name, finished_at, href, profile, outcome
            FROM activity_finished
            WHERE user_id = ? AND finished_at >= ?
            ORDER BY finished_at DESC
            LIMIT ?
            """,
            (user_id, cutoff, MAX_ITEMS),
        ).fetchall()
    return [_row_to_item(r) for r in rows]


def remove(user_id: str, kind: str, item_id: str) -> bool:
    """Remove one item for ``user_id`` (idempotent; used by seen & dismiss)."""
    if not user_id or not kind or not item_id:
        return False
    with closing(_connect()) as conn:
        with conn:
            cur = conn.execute(
                "DELETE FROM activity_finished WHERE user_id = ? AND kind = ? AND item_id = ?",
                (user_id, kind, item_id),
            )
    return cur.rowcount > 0


def clear(user_id: str) -> int:
    """Remove all finished items for ``user_id``."""
    if not user_id:
        return 0
    with closing(_connect()) as conn:
        with conn:
            cur = conn.execute(
                "DELETE FROM activity_finished WHERE user_id = ?", (user_id,)
            )
    return cur.rowcount


def record_chat_finished(
    session_id: str,
    *,
    profile: Optional[str] = None,
    outcome: str = "done",
    fallback_user_id: Optional[str] = None,
    open_db: Optional[Callable[[Optional[str]], Any]] = None,
    finished_at: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Record a finished agent-home chat turn (``chat`` or ``project_chat``)."""
    from hermes_cli import activity_running as act

    owner: Optional[str] = fallback_user_id
    title = "Chat"
    lineage = [session_id]
    db = None
    try:
        if open_db is not None:
            db = open_db(profile)
        else:
            from hermes_state import SessionDB

            db = SessionDB()
        owner = db.session_owner_user_id(session_id) or fallback_user_id
        title = db.get_session_title(session_id) or "Chat"
        lineage = act._compression_lineage(db, session_id)
    except Exception:
        logger.debug("activity_finished: session DB lookup failed for %s", session_id, exc_info=True)
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass

    if not owner:
        return None

    proj = None
    try:
        projects = act._project_chat_projects(lineage)
        proj = next((projects[r] for r in lineage if r in projects), None)
    except Exception:
        logger.debug("activity_finished: project chat lookup failed", exc_info=True)

    if proj is not None:
        return record(
            owner,
            kind="project_chat",
            item_id=proj["id"],
            name=proj["name"],
            href=act._project_href(proj["slug"]) + "?chat=open",
            profile=profile,
            outcome=outcome,
            finished_at=finished_at,
        )
    return record(
        owner,
        kind="chat",
        item_id=session_id,
        name=title,
        href=act._chat_href(session_id, profile),
        profile=profile,
        outcome=outcome,
        finished_at=finished_at,
    )


def _run_owner(triggered_by: Optional[str], project_owner: Optional[str]) -> Optional[str]:
    """Who a finished project run belongs to: the human who started it, else
    the project owner (cron/system triggers fall back to the project owner)."""
    raw = (triggered_by or "").strip()
    if raw and not raw.startswith("cron:") and raw not in _NON_HUMAN_TRIGGERS:
        return raw
    return (project_owner or "").strip() or None


def record_project_run_finished(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    status: str,
    finished_at: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Record a project run reaching a terminal status (``done``/``failed``/``cancelled``)."""
    if status not in ("done", "failed", "cancelled"):
        return None
    from hermes_cli import activity_running as act
    from hermes_cli import projects_db

    run = projects_db.get_project_run_by_id(conn, run_id)
    if run is None:
        return None
    project = projects_db.get_project(conn, run["project_id"])
    if project is None:
        return None
    owner = _run_owner(run.get("triggered_by"), project.owner_user_id)
    if not owner:
        return None
    ts = finished_at if finished_at is not None else (run.get("ended_at") or time.time())
    return record(
        owner,
        kind="project_run",
        item_id=run["id"],
        name=f"{project.name} · run {run['run_no']}",
        href=act._project_href(project.slug, "runs", run["run_no"]),
        profile=run.get("profile"),
        outcome=status,
        finished_at=float(ts),
    )
