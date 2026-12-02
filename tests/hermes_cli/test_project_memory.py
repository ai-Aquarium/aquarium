"""FG-39: which project a session belongs to, and the project visibility tag."""

from __future__ import annotations

import time

import pytest

from hermes_cli import project_memory, projects_db
from hermes_cli.access import (
    Principal,
    parse_project_visibility,
    project_visibility,
    scope_filter,
)


def test_project_visibility_round_trip() -> None:
    assert project_visibility("p1", "bob") == "project:p1:bob"
    assert project_visibility("p1") == "project:p1"
    assert parse_project_visibility("project:p1:tg:42") == ("p1", "tg:42")
    assert parse_project_visibility("project:p1") == ("p1", None)
    assert parse_project_visibility("private:bob") is None
    with pytest.raises(ValueError):
        project_visibility("bad:id", "bob")


def test_scope_filter_project_clause_is_opt_in() -> None:
    member = Principal(user_id="bob", display="Bob", role="member")
    admin = Principal(user_id="dana", display="Dana", role="admin")
    assert "project:" not in scope_filter(member).sql
    clause = scope_filter(member, project_scope=True)
    assert "project:" in clause.sql and clause.params == ("private:bob", "bob")
    # Admins read every project row, but not in the "Whose data" personal view.
    assert scope_filter(admin, project_scope=True).params == ("private:dana",)
    assert scope_filter(admin, project_scope=True, personal=True).params == (
        "private:dana",
        "dana",
    )


@pytest.fixture
def projects(tmp_path, monkeypatch):
    path = tmp_path / "projects.db"
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(path))
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    return path


def test_no_projects_store_resolves_nothing_and_creates_nothing(projects) -> None:
    assert project_memory.resolve_session_project("s1") is None
    assert not projects.exists()


def test_project_run_and_chat_sessions_resolve(projects) -> None:
    with projects_db.connect_closing() as conn:
        pid = projects_db.create_project(conn, name="HKIA tender", owner_user_id="bob")
        conn.execute(
            "INSERT INTO project_runs (id, project_id, run_no, trigger, profile, "
            "status, started_at, session_id) VALUES (?, ?, 1, 'manual', 'default', "
            "'running', ?, 'run-session')",
            ("r1", pid, int(time.time())),
        )
        conn.execute(
            "INSERT INTO project_chat_prepares (project_id, session_id, snapshot_at) "
            "VALUES (?, 'chat-session', ?)",
            (pid, time.time()),
        )
        conn.commit()

    for session in ("run-session", "chat-session"):
        scope = project_memory.resolve_session_project(session)
        assert scope is not None and scope.id == pid
        assert scope.visibility == f"project:{pid}:bob"
        assert scope.name == "HKIA tender"
    assert project_memory.resolve_session_project("personal-session") is None
    assert project_memory.resolve_session_project(None) is None
    assert project_memory.project_session_ids(pid) == ["chat-session", "run-session"]
    assert project_memory.resolve_project("hkia-tender").id == pid
    assert project_memory.current_session_project({"HERMES_SESSION_ID": "run-session"}).id == pid


def test_kanban_card_wins(projects, monkeypatch) -> None:
    with projects_db.connect_closing() as conn:
        pid = projects_db.create_project(conn, name="Board project")
        conn.commit()
    monkeypatch.setattr(project_memory, "_kanban_task_project", lambda env: pid)
    scope = project_memory.resolve_session_project("any")
    assert scope is not None and scope.id == pid and scope.creator_user_id is None
    assert scope.visibility == f"project:{pid}"


def test_compressed_continuation_keeps_its_project(projects, monkeypatch) -> None:
    with projects_db.connect_closing() as conn:
        pid = projects_db.create_project(conn, name="Chat project")
        conn.execute(
            "INSERT INTO project_chat_prepares (project_id, session_id, snapshot_at) "
            "VALUES (?, 'original', ?)",
            (pid, time.time()),
        )
        conn.commit()
    monkeypatch.setattr(
        project_memory, "_parent_sessions",
        lambda sid: ["original"] if sid == "continuation" else [],
    )
    assert project_memory.resolve_session_project("continuation").id == pid


def test_ingest_project_flags(projects, monkeypatch) -> None:
    import argparse

    from hermes_cli import rag_cmd

    monkeypatch.setenv("HERMES_SESSION_ID", "nobody")
    assert rag_cmd._project_for(argparse.Namespace(personal=True, project="x")) is None
    with pytest.raises(SystemExit):
        rag_cmd._project_for(argparse.Namespace(personal=False, project="missing"))
    assert rag_cmd._project_for(argparse.Namespace(personal=False, project=None)) is None
