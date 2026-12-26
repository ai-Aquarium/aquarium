"""Optimistic locking (`lock_version`) for Kanban tasks and Projects.

Covers:
- Fresh & migrated SQLite schemas for `kanban.db` and `projects.db`
- `lock_version` increments on editable-field updates
- HTTP 409 Conflict on stale `lock_version` / `expected_lock_version`
- Backward compatibility when `lock_version` is omitted
"""

from __future__ import annotations

import sqlite3
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import (
    kanban_db,
    kanban_view,
    projects_api,
    projects_board_api,
    projects_db,
)
from hermes_cli.access import Principal

OWNER = Principal(user_id="leo", display="Leo", role="owner")  # type: ignore[arg-type]


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    """Isolated projects + kanban stores wired into FastAPI TestClient."""
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))

    state = {"actor": OWNER, "enrolled": set(), "subject": "user:leo"}

    async def _resolve(request, *, allow_as=True):
        return state["actor"]

    async def _enrolled(user_id):
        return set(state["enrolled"])

    async def _subject(request):
        return state["subject"]

    monkeypatch.setattr(
        "hermes_cli.web_server._comms_resolve_principal", _resolve, raising=False
    )
    monkeypatch.setattr(projects_api, "_enrolled_profiles", _enrolled)
    monkeypatch.setattr(projects_api, "_interactive_subject", _subject)

    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(projects_board_api.router)
    return TestClient(app), state


# ---------------------------------------------------------------------------
# Schema & migration tests
# ---------------------------------------------------------------------------


def test_kanban_fresh_and_migrated_db_have_lock_version(tmp_path, monkeypatch):
    fresh_path = tmp_path / "fresh_kanban.db"
    monkeypatch.setenv("HERMES_KANBAN_DB", str(fresh_path))
    with kanban_db.connect_closing() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
        assert "lock_version" in cols
        tid = kanban_db.create_task(conn, title="Fresh task")
        task = kanban_db.get_task(conn, tid)
        assert task is not None
        assert task.lock_version == 0
        assert kanban_view.task_dict(task)["lock_version"] == 0

    # Legacy DB without lock_version column upgrades in place.
    legacy_path = tmp_path / "legacy_kanban.db"
    raw = sqlite3.connect(str(legacy_path))
    raw.execute(
        """
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT,
            assignee TEXT,
            status TEXT NOT NULL,
            priority INTEGER DEFAULT 0,
            created_by TEXT,
            created_at INTEGER NOT NULL,
            started_at INTEGER,
            completed_at INTEGER,
            workspace_kind TEXT NOT NULL DEFAULT 'scratch',
            workspace_path TEXT,
            claim_lock TEXT,
            claim_expires INTEGER,
            tenant TEXT
        )
        """
    )
    raw.execute(
        "INSERT INTO tasks (id, title, status, created_at) VALUES ('t_legacy', 'Old task', 'todo', ?)",
        (int(time.time()),),
    )
    raw.commit()
    raw.close()

    monkeypatch.setenv("HERMES_KANBAN_DB", str(legacy_path))
    with kanban_db.connect_closing() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
        assert "lock_version" in cols
        migrated = kanban_db.get_task(conn, "t_legacy")
        assert migrated is not None
        assert migrated.lock_version == 0


def test_projects_fresh_and_migrated_db_have_lock_version(tmp_path, monkeypatch):
    fresh_path = tmp_path / "fresh_projects.db"
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(fresh_path))
    with projects_db.connect_closing() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)")}
        assert "lock_version" in cols
        pid = projects_db.create_project(conn, name="Fresh Project")
        proj = projects_db.get_project(conn, pid)
        assert proj is not None
        assert proj.lock_version == 0
        assert proj.to_dict()["lock_version"] == 0

    # Legacy DB without lock_version column upgrades in place.
    legacy_path = tmp_path / "legacy_projects.db"
    raw = sqlite3.connect(str(legacy_path))
    raw.execute(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT,
            created_at INTEGER NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    raw.execute(
        "INSERT INTO projects (id, slug, name, created_at) VALUES ('prj_old', 'old-proj', 'Old Proj', ?)",
        (int(time.time()),),
    )
    raw.commit()
    raw.close()

    monkeypatch.setenv("HERMES_PROJECTS_DB", str(legacy_path))
    with projects_db.connect_closing() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)")}
        assert "lock_version" in cols
        migrated = projects_db.get_project(conn, "prj_old")
        assert migrated is not None
        assert migrated.lock_version == 0


# ---------------------------------------------------------------------------
# DB-level write semantics
# ---------------------------------------------------------------------------


def test_kanban_db_update_and_assign_lock_version(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_DB", str(tmp_path / "kanban.db"))
    with kanban_db.connect_closing() as conn:
        tid = kanban_db.create_task(conn, title="Initial title", body="v0")
        task = kanban_db.get_task(conn, tid)
        assert task is not None
        assert task.lock_version == 0

        # Matching expected_lock_version succeeds and increments.
        assert kanban_db.update_task(
            conn,
            task.id,
            title="Updated title",
            priority=5,
            skills=["python"],
            model_override="gpt-5",
            expected_lock_version=0,
        )
        t1 = kanban_db.get_task(conn, task.id)
        assert t1 is not None
        assert t1.lock_version == 1
        assert t1.title == "Updated title"
        assert t1.priority == 5
        assert t1.skills == ["python"]
        assert t1.model_override == "gpt-5"

        # Stale expected_lock_version raises ConflictError and does not mutate.
        with pytest.raises(kanban_db.ConflictError):
            kanban_db.update_task(
                conn, task.id, title="Stale overwrite", expected_lock_version=0
            )
        t_after_conflict = kanban_db.get_task(conn, task.id)
        assert t_after_conflict is not None
        assert t_after_conflict.title == "Updated title"
        assert t_after_conflict.lock_version == 1

        # assign_task enforces expected_lock_version and increments lock_version.
        with pytest.raises(kanban_db.ConflictError):
            kanban_db.assign_task(conn, task.id, "worker", expected_lock_version=0)
        assert kanban_db.assign_task(conn, task.id, "worker", expected_lock_version=1)
        t2 = kanban_db.get_task(conn, task.id)
        assert t2 is not None
        assert t2.assignee == "worker"
        assert t2.lock_version == 2

        # Omitting expected_lock_version succeeds (backward-compat) and still increments.
        assert kanban_db.update_task(conn, task.id, body="unversioned edit")
        t3 = kanban_db.get_task(conn, task.id)
        assert t3 is not None
        assert t3.body == "unversioned edit"
        assert t3.lock_version == 3


def test_projects_db_update_lock_version(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(tmp_path / "projects.db"))
    with projects_db.connect_closing() as conn:
        pid = projects_db.create_project(conn, name="Alpha")
        proj = projects_db.get_project(conn, pid)
        assert proj is not None
        assert proj.lock_version == 0

        assert projects_db.update_project(
            conn, proj.id, name="Alpha v2", expected_lock_version=0
        )
        p1 = projects_db.get_project(conn, proj.id)
        assert p1 is not None
        assert p1.lock_version == 1
        assert p1.name == "Alpha v2"

        # Stale expected_lock_version raises ConflictError.
        with pytest.raises(projects_db.ConflictError):
            projects_db.update_project(
                conn, proj.id, name="Stale", expected_lock_version=0
            )
        with pytest.raises(projects_db.ConflictError):
            projects_db.update_project_fields(
                conn,
                proj.id,
                {"target_audience": "founders"},
                expected_lock_version=0,
            )

        # Matching expected_lock_version succeeds on update_project_fields.
        assert projects_db.update_project_fields(
            conn,
            proj.id,
            {"target_audience": "founders", "definition_of_done": "shipped"},
            expected_lock_version=1,
        )
        p2 = projects_db.get_project(conn, proj.id)
        assert p2 is not None
        assert p2.lock_version == 2
        assert p2.target_audience == "founders"

        # Omitting expected_lock_version remains backward-compatible and increments.
        assert projects_db.update_project(conn, proj.id, description="No lock sent")
        p3 = projects_db.get_project(conn, proj.id)
        assert p3 is not None
        assert p3.description == "No lock sent"
        assert p3.lock_version == 3


# ---------------------------------------------------------------------------
# HTTP API tests
# ---------------------------------------------------------------------------


def _create_project(client: TestClient) -> dict:
    resp = client.post(
        "/api/registry/projects",
        json={
            "goal": "Ship optimistic locking cleanly",
            "description": "Initial brief",
            "host_profile": "default",
            "outputs": [{"title": "Release notes"}],
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_patch_project_api_optimistic_locking(api_env):
    client, _state = api_env
    proj = _create_project(client)
    slug = proj["slug"]
    initial_ver = proj["lock_version"]
    assert isinstance(initial_ver, int)

    # Matching lock_version succeeds and increments.
    r1 = client.patch(
        f"/api/registry/projects/{slug}",
        json={"description": "Edited by human", "lock_version": initial_ver},
    )
    assert r1.status_code == 200, r1.text
    v1 = r1.json()["lock_version"]
    assert v1 == initial_ver + 1

    # Stale lock_version returns 409 Conflict without overwriting.
    r_stale = client.patch(
        f"/api/registry/projects/{slug}",
        json={"description": "Stale overwrite", "lock_version": initial_ver},
    )
    assert r_stale.status_code == 409
    assert "conflict" in r_stale.json()["detail"].lower()

    # expected_lock_version alias also returns 409 when stale.
    r_stale_alias = client.patch(
        f"/api/registry/projects/{slug}",
        json={"target_audience": "stale", "expected_lock_version": initial_ver},
    )
    assert r_stale_alias.status_code == 409

    # Omitting lock_version succeeds (backward-compat) and still increments.
    r_compat = client.patch(
        f"/api/registry/projects/{slug}",
        json={"target_audience": "everyone"},
    )
    assert r_compat.status_code == 200, r_compat.text
    assert r_compat.json()["lock_version"] == v1 + 1
    assert r_compat.json()["description"] == "Edited by human"
    assert r_compat.json()["target_audience"] == "everyone"

    # PATCH /autonomy enforces optional lock_version as well.
    v2 = r_compat.json()["lock_version"]
    r_auto_stale = client.patch(
        f"/api/registry/projects/{slug}/autonomy",
        json={"autonomy": "autonomous", "lock_version": v1},
    )
    assert r_auto_stale.status_code == 409
    r_auto_ok = client.patch(
        f"/api/registry/projects/{slug}/autonomy",
        json={"autonomy": "autonomous", "lock_version": v2},
    )
    assert r_auto_ok.status_code == 200, r_auto_ok.text
    assert r_auto_ok.json()["lock_version"] == v2 + 1


def test_patch_card_api_optimistic_locking(api_env):
    client, _state = api_env
    proj = _create_project(client)
    slug = proj["slug"]

    # Create a card on the project.
    created = client.post(
        f"/api/registry/projects/{slug}/cards",
        json={"title": "Draft card", "body": "Initial body"},
    )
    assert created.status_code == 200, created.text
    task_id = created.json()["task_id"]

    card = client.get(f"/api/registry/projects/{slug}/cards/{task_id}").json()
    assert card["lock_version"] == 0

    # Matching lock_version succeeds and increments.
    r1 = client.patch(
        f"/api/registry/projects/{slug}/cards/{task_id}",
        json={"title": "Updated card", "lock_version": 0},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["title"] == "Updated card"
    assert r1.json()["lock_version"] == 1

    # Stale lock_version returns 409 Conflict and preserves the existing title.
    r_stale = client.patch(
        f"/api/registry/projects/{slug}/cards/{task_id}",
        json={"title": "Stale card title", "lock_version": 0},
    )
    assert r_stale.status_code == 409
    assert "conflict" in r_stale.json()["detail"].lower()

    after = client.get(f"/api/registry/projects/{slug}/cards/{task_id}").json()
    assert after["title"] == "Updated card"
    assert after["lock_version"] == 1

    # Omitting lock_version succeeds (backward-compat) and still increments.
    r_compat = client.patch(
        f"/api/registry/projects/{slug}/cards/{task_id}",
        json={"body": "Unversioned edit"},
    )
    assert r_compat.status_code == 200, r_compat.text
    assert r_compat.json()["body"] == "Unversioned edit"
    assert r_compat.json()["lock_version"] == 2
