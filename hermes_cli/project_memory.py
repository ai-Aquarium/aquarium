"""Which project a session belongs to, for project-scoped memory (FG-39).

Resolved once when a session starts, so the system prompt and tool schema stay
the same for the whole conversation. Every lookup is a read: a box with no
projects store resolves nothing and creates nothing.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping, Optional

from hermes_cli.access import project_visibility

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectScope:
    """The project a memory is written under."""

    id: str
    creator_user_id: Optional[str] = None
    name: str = ""

    @property
    def visibility(self) -> str:
        return project_visibility(self.id, self.creator_user_id)


def _kanban_task_project(environ: Mapping[str, str]) -> Optional[str]:
    task_id = environ.get("HERMES_KANBAN_TASK")
    if not task_id:
        return None
    from hermes_cli import kanban_db

    with kanban_db.connect_closing(board=environ.get("HERMES_KANBAN_BOARD") or None) as conn:
        task = kanban_db.get_task(conn, task_id)
    return getattr(task, "project_id", None) if task is not None else None


def _parent_sessions(session_id: str) -> list[str]:
    """The sessions ``session_id`` continues after compression.

    Only a compression continuation inherits its parent's project: a /branch
    or a subagent is a new conversation, and filing it under the parent's
    project would let that project's creator read it.
    """
    try:
        from hermes_state import SessionDB

        db = SessionDB(read_only=True)
    except Exception:
        return []
    parents: list[str] = []
    try:
        current = session_id
        for _ in range(50):
            row = db.get_session(current) or {}
            parent = row.get("parent_session_id")
            if not parent or parent in parents:
                break
            if (db.get_session(parent) or {}).get("end_reason") != "compression":
                break
            parents.append(parent)
            current = parent
    finally:
        db.close()
    return parents


def _session_project(conn, session_id: str) -> Optional[str]:
    for candidate in (session_id, *_parent_sessions(session_id)):
        project_id = _recorded_project(conn, candidate)
        if project_id:
            return project_id
    return None


def _recorded_project(conn, session_id: str) -> Optional[str]:
    for sql in (
        "SELECT project_id FROM project_runs WHERE session_id = ? "
        "ORDER BY started_at DESC LIMIT 1",
        "SELECT project_id FROM project_chat_prepares WHERE session_id = ? "
        "ORDER BY snapshot_at DESC LIMIT 1",
    ):
        row = conn.execute(sql, (session_id,)).fetchone()
        if row is not None:
            return row[0]
    return None


def _scope(project) -> ProjectScope:
    return ProjectScope(
        id=project.id,
        creator_user_id=getattr(project, "owner_user_id", None) or None,
        name=project.name or project.slug,
    )


def resolve_project(ref: str) -> Optional[ProjectScope]:
    """The project named by id or slug, or ``None`` when there is none."""
    from hermes_cli import projects_db

    if not ref or not projects_db.projects_db_path().exists():
        return None
    with projects_db.connect_closing() as conn:
        project = projects_db.get_project(conn, ref)
    return _scope(project) if project is not None else None


def project_session_ids(project_id: str) -> list[str]:
    """Every session recorded as working in the project: runs and project chats."""
    from hermes_cli import projects_db

    if not projects_db.projects_db_path().exists():
        return []
    with projects_db.connect_closing() as conn:
        rows = conn.execute(
            "SELECT session_id FROM project_runs WHERE project_id = ? "
            "AND session_id IS NOT NULL "
            "UNION SELECT session_id FROM project_chat_prepares WHERE project_id = ?",
            (project_id, project_id),
        ).fetchall()
    sessions = {row[0] for row in rows if row[0]}
    return sorted(sessions | _compression_continuations(sessions))


def _compression_continuations(session_ids: set[str]) -> set[str]:
    """Every session continuing one of ``session_ids`` after compression."""
    if not session_ids:
        return set()
    try:
        from hermes_state import SessionDB

        db = SessionDB(read_only=True)
    except Exception:
        return set()
    found: set[str] = set()
    try:
        frontier = set(session_ids)
        for _ in range(100):
            if not frontier:
                break
            marks = ",".join("?" for _ in frontier)
            with db._lock:
                rows = db._conn.execute(
                    "SELECT child.id FROM sessions parent "
                    "JOIN sessions child ON child.parent_session_id = parent.id "
                    f"WHERE parent.id IN ({marks}) AND parent.end_reason = 'compression' "
                    "AND json_extract(COALESCE(child.model_config, '{}'), '$._branched_from') IS NULL "
                    "AND json_extract(COALESCE(child.model_config, '{}'), '$._delegate_from') IS NULL "
                    "AND COALESCE(child.source, '') != 'tool'",
                    tuple(frontier),
                ).fetchall()
            frontier = {row[0] for row in rows} - found - session_ids
            found |= frontier
    except Exception:
        return found
    finally:
        db.close()
    return found


def current_session_project(
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[ProjectScope]:
    """The project of the agent session this process runs under, if any.

    A command the agent runs from its terminal inherits ``HERMES_SESSION_ID``
    (and, on a kanban worker, ``HERMES_KANBAN_TASK``) from the session.
    """
    env = os.environ if environ is None else environ
    return resolve_session_project(env.get("HERMES_SESSION_ID") or None, environ=env)


def resolve_session_project(
    session_id: Optional[str],
    *,
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[ProjectScope]:
    """Return the project ``session_id`` works in, or ``None`` for a personal one.

    Checked in order: the kanban card a worker runs (``HERMES_KANBAN_TASK``),
    a project run's seeded session, then a project chat turn.
    """
    env = os.environ if environ is None else environ
    try:
        from hermes_cli import projects_db

        project_id = _kanban_task_project(env)
        if not projects_db.projects_db_path().exists():
            return None
        with projects_db.connect_closing() as conn:
            if not project_id and session_id:
                project_id = _session_project(conn, session_id)
            if not project_id:
                return None
            project = projects_db.get_project(conn, project_id)
        return _scope(project) if project is not None else None
    except Exception:
        logger.debug("could not resolve the project of session %s", session_id, exc_info=True)
        return None
