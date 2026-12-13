"""Unit tests for project-linked memory inclusion in memory explorer scope."""

from types import SimpleNamespace

import pytest

from hermes_cli import memory_explorer


def test_map_scope_sql_includes_linked_memory_ids():
    sql, params = memory_explorer._map_scope_sql(
        "project:proj-1",
        "point_proj",
        3,
        id_column="p.id",
        linked_ids=["mem-a", "mem-b"],
    )
    assert sql == "(point_proj = $3 OR p.id::text = ANY($4::text[]))"
    assert params == ["proj-1", ["mem-a", "mem-b"]]


def test_map_scope_sql_without_linked_ids_keeps_simple_predicate():
    sql, params = memory_explorer._map_scope_sql(
        "project:proj-1",
        "point_proj",
        2,
        id_column="p.id",
        linked_ids=[],
    )
    assert sql == "point_proj = $2"
    assert params == ["proj-1"]


def test_record_in_scope_accepts_linked_personal_memory():
    linked_personal = SimpleNamespace(id="mem-linked", project_id=None, visibility="private:alice")
    unlinked_personal = SimpleNamespace(id="mem-other", project_id=None, visibility="private:alice")
    project_filed = SimpleNamespace(id="mem-proj", project_id="proj-1", visibility="project:proj-1")

    linked_set = {"mem-linked"}
    assert memory_explorer._record_in_scope(linked_personal, "project:proj-1", linked_ids=linked_set)
    assert memory_explorer._record_in_scope(project_filed, "project:proj-1", linked_ids=linked_set)
    assert not memory_explorer._record_in_scope(unlinked_personal, "project:proj-1", linked_ids=linked_set)


@pytest.mark.asyncio
async def test_project_linked_memory_ids_checks_project_read_access(tmp_path, monkeypatch):
    from hermes_cli import projects_api, projects_db

    db_path = tmp_path / "projects.db"
    monkeypatch.setattr(projects_db, "projects_db_path", lambda: db_path)

    with projects_db.connect_closing(db_path) as conn:
        proj_id = projects_db.create_project(
            conn,
            name="Auction",
            slug="auction",
            owner_user_id="alice",
        )
        proj = projects_db.get_project(conn, proj_id)
        assert proj is not None
        projects_db.add_project_link(
            conn,
            project_id=proj.id,
            kind="memory",
            ref="mem-111",
            profile="default",
            label="Pricing note",
            added_by="alice",
        )
        projects_db.add_project_link(
            conn,
            project_id=proj.id,
            kind="file",
            ref="file-222",
            profile="default",
            label="Raw.xlsx",
            added_by="alice",
        )

    async def fake_enrolled(_uid: str):
        return set()

    monkeypatch.setattr(projects_api, "_enrolled_profiles", fake_enrolled)
    monkeypatch.setattr(
        projects_api,
        "_load_ctx_sync",
        lambda slug, _uid: (proj, None, []) if slug == "auction" else None,
    )

    alice = SimpleNamespace(user_id="alice", role="member")
    bob = SimpleNamespace(user_id="bob", role="member")

    monkeypatch.setattr(projects_api, "_can_read", lambda _p, _b, principal, _e, _m: principal.user_id == "alice")

    assert await memory_explorer._project_linked_memory_ids(proj.id, alice) == ["mem-111"]
    assert await memory_explorer._project_linked_memory_ids(proj.id, bob) == []
