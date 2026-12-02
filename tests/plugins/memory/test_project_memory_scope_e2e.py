"""FG-39: who reads a memory written inside a project, over real Postgres.

The writer, the project's creator and the instance admins/owner read it; any
other member does not — at the app layer and, as the backstop, under RLS.
"""

from __future__ import annotations

import pytest

from hermes_cli.access import Principal, Role, bind_principal, private
from hermes_cli.project_memory import ProjectScope
from hermes_cli.datastore import get_store
from plugins.memory.supabase_pgvector.store import MEMORY_TABLE, PgvectorMemoryStore
from tests.plugins.memory.test_supabase_pgvector_e2e import (  # noqa: F401
    _reset,
    _store,
    postgres_dsn,
)

ALICE = Principal(user_id="alice", display="Alice", role="member")  # writer
BOB = Principal(user_id="bob", display="Bob", role="member")  # creator
CAROL = Principal(user_id="carol", display="Carol", role="member")
DANA = Principal(user_id="dana", display="Dana", role="admin")
ROOT = Principal(user_id="root", display="Root", role="owner")

TENDER = ProjectScope(id="p1", creator_user_id="bob", name="HKIA tender")
NO_CREATOR = ProjectScope(id="p2", name="Old project")


async def _texts(store, principal: Principal) -> set[str]:
    return {r.text for r in await store.query(principal, "tender memory", top_k=50)}


@pytest.mark.asyncio
async def test_project_memory_readers(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()

    tagged = await store.write(ALICE, "tender memory deadline friday", project=TENDER)
    assert tagged.visibility == "project:p1:bob"
    assert tagged.project_id == "p1"
    mine = await store.write(
        ALICE, "tender memory alice prefers email", project=TENDER, visibility="private"
    )
    assert mine.visibility == private("alice") and mine.project_id == "p1"
    await store.write(ALICE, "tender memory legacy note", project=NO_CREATOR)

    assert await _texts(store, ALICE) == {
        "tender memory deadline friday",
        "tender memory alice prefers email",
        "tender memory legacy note",
    }
    assert await _texts(store, BOB) == {"tender memory deadline friday"}
    assert await _texts(store, CAROL) == set()
    assert await _texts(store, DANA) == {
        "tender memory deadline friday",
        "tender memory legacy note",
    }
    assert len(await _texts(store, ROOT)) == 3
    assert await store.get(CAROL, tagged.id) is None
    assert (await store.get(BOB, tagged.id)).project_id == "p1"


@pytest.mark.asyncio
async def test_project_memory_rls_backstop(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    await store.write(ALICE, "tender memory deadline friday", project=TENDER)

    conn = await store._connect()
    try:
        await conn.execute(
            """
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='app_reader')
                THEN CREATE ROLE app_reader NOLOGIN; END IF;
            END $$;
            GRANT USAGE ON SCHEMA app_dev TO app_reader;
            GRANT SELECT ON app_dev.memories TO app_reader;
            GRANT SELECT ON app_dev.item_grants TO app_reader;
            """
        )

        async def count(user_id: str, role: Role) -> int:
            principal = Principal(user_id=user_id, display=user_id, role=role)
            async with conn.transaction():
                await bind_principal(conn, principal)
                await conn.execute("SET LOCAL ROLE app_reader")
                return await conn.fetchval(f"SELECT COUNT(*) FROM {MEMORY_TABLE}")

        assert await count("alice", "member") == 1
        assert await count("bob", "member") == 1
        assert await count("dana", "admin") == 1
        assert await count("carol", "member") == 0
        # A user id that merely ends like the creator's is not the creator.
        assert await count("ob", "member") == 0
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_deleted_project_memory_is_kept_and_marked(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    tagged = await store.write(ALICE, "tender memory deadline friday", project=TENDER)
    await store.write(ALICE, "personal memory", visibility="private")

    assert await store.mark_project_deleted("p1", "HKIA tender") == 1
    assert await store.mark_project_deleted("p1", "HKIA tender") == 0

    conn = await store._connect()
    try:
        marked = await conn.fetchval(
            f"SELECT project_deleted_name FROM {MEMORY_TABLE} WHERE id = $1", tagged.id
        )
    finally:
        await conn.close()
    assert marked == "HKIA tender"
    assert await _texts(store, BOB) == {"tender memory deadline friday"}


@pytest.mark.asyncio
async def test_role_elevation_does_not_reach_project_rows(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = PgvectorMemoryStore(
        get_store("supabase-app", "dev", config={"datastore": {"supabase_app": {"dsn": postgres_dsn}}}),
        role_reads=True,
    )
    await store.initialize()
    viewer = Principal(user_id="vic", display="Vic", role="viewer")
    conn = await store._connect()
    try:
        for p in (viewer, CAROL, BOB):
            await conn.execute(
                "INSERT INTO principals (user_id, display, role) VALUES ($1, $2, $3) "
                "ON CONFLICT DO NOTHING",
                p.user_id, p.display, p.role,
            )
    finally:
        await conn.close()
    await store.write(viewer, "tender memory from a viewer", project=TENDER)
    await store.write(viewer, "personal memory of a viewer", visibility="private")
    # Carol outranks the viewer: she reads the viewer's personal row by
    # elevation, but not the project row.
    seen = {r.text for r in await store.query(CAROL, "memory viewer", top_k=50)}
    assert seen == {"personal memory of a viewer"}
    assert "tender memory from a viewer" in await _texts(store, BOB)


@pytest.mark.asyncio
async def test_dedup_keeps_the_requested_project(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    personal = await store.write(ALICE, "same words", visibility="private", dedup_threshold=0.97)
    in_project = await store.write(
        ALICE, "same words", visibility="private", project=TENDER, dedup_threshold=0.97
    )
    assert in_project.id != personal.id and in_project.project_id == "p1"
    again = await store.write(
        ALICE, "same words", visibility="private", project=TENDER, dedup_threshold=0.97
    )
    assert again.id == in_project.id


@pytest.mark.asyncio
async def test_backfill_files_one_projects_sessions(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    await store.write(ALICE, "tender memory old private", source_session="s1")
    await store.write(ALICE, "tender memory old shared", source_session="s1", visibility="shared")
    await store.write(ALICE, "tender memory elsewhere", source_session="s2")
    await store.write(
        ALICE, "tender memory kept personal", source_session="s1", opted_out_project="p1"
    )
    # Kept personal later, after deduplicating onto an untagged row.
    await store.write(ALICE, "tender memory said twice", source_session="s1")
    await store.write(
        ALICE,
        "tender memory said twice",
        source_session="s1",
        opted_out_project="p1",
        dedup_threshold=0.9,
    )

    assert await store.backfill_project(TENDER, ["s1"]) == {"memories": 2, "private": 1}
    assert await _texts(store, BOB) == {"tender memory old shared"}

    assert await store.backfill_project(TENDER, ["s1"], apply=True) == {
        "memories": 2,
        "private": 1,
    }
    assert await _texts(store, BOB) == {
        "tender memory old private",
        "tender memory old shared",
    }
    assert await store.backfill_project(TENDER, ["s1"]) == {"memories": 0, "private": 0}
    assert "tender memory elsewhere" not in await _texts(store, BOB)


@pytest.mark.asyncio
async def test_inside_a_project_its_memories_rank_first(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    await store.write(ALICE, "tender deadline friday noon", visibility="private")
    await store.write(ALICE, "tender deadline friday", project=TENDER)
    await store.write(ALICE, "tender deadline friday afternoon", visibility="private")
    query = "tender deadline friday noon"

    outside = await store.query(ALICE, query, top_k=2)
    assert outside[0].text == "tender deadline friday noon"

    inside = await store.query(ALICE, query, top_k=2, project_id="p1")
    assert [r.text for r in inside] == [
        "tender deadline friday",
        "tender deadline friday noon",
    ]
    # Ranking never widens the scope: a reader of no project row gets no project row.
    carol = await store.query(CAROL, query, top_k=5, project_id="p1")
    assert all(r.project_id is None for r in carol)


@pytest.mark.asyncio
async def test_writer_moves_a_memory_between_project_and_personal(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    tagged = await store.write(ALICE, "tender memory deadline friday", project=TENDER)
    mine = await store.write(ALICE, "tender memory my own note", visibility="private")
    assert await store.count_project("p1") == 1

    # Only the writer moves it; the creator reads it but cannot take it.
    assert await store.move_memory(BOB, tagged.id) is None
    moved = await store.move_memory(ALICE, tagged.id)
    assert moved.project_id is None and moved.visibility == "private:alice"
    assert await store.count_project("p1") == 0
    assert await _texts(store, BOB) == set()
    # Kept personal on purpose, so a backfill of its session leaves it alone.
    assert (await store.backfill_project(TENDER, [tagged.source_session or ""]))["memories"] == 0

    filed = await store.move_memory(ALICE, mine.id, project=TENDER)
    assert filed.project_id == "p1" and filed.visibility == TENDER.visibility
    assert await _texts(store, BOB) == {"tender memory my own note"}
    assert await _texts(store, CAROL) == set()


@pytest.mark.asyncio
async def test_moving_a_shared_memory_keeps_it_shared(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    shared = await store.write(ALICE, "tender memory shared fact", visibility="shared")
    filed = await store.move_memory(ALICE, shared.id, project=TENDER)
    assert filed.project_id == "p1" and filed.visibility == "shared"
    back = await store.move_memory(ALICE, shared.id)
    assert back.project_id is None and back.visibility == "shared"


@pytest.mark.asyncio
async def test_moving_a_personal_memory_again_keeps_its_opt_out(postgres_dsn: str) -> None:  # noqa: F811
    await _reset(postgres_dsn)
    store = _store(postgres_dsn)
    await store.initialize()
    tagged = await store.write(ALICE, "tender memory twice moved", project=TENDER)
    await store.move_memory(ALICE, tagged.id)
    await store.move_memory(ALICE, tagged.id)
    conn = await store._connect()
    try:
        opted_out = await conn.fetchval(
            f"SELECT opted_out_project FROM {MEMORY_TABLE} WHERE id = $1", tagged.id
        )
    finally:
        await conn.close()
    assert opted_out == "p1"
