"""FG-39 P1b: documents ingested inside a project, over real Postgres."""

from __future__ import annotations

import pytest

from hermes_cli.access import private
from hermes_cli.project_memory import ProjectScope
from plugins.memory.supabase_pgvector.rag import RAG_CHUNKS_TABLE, RAG_DOCUMENTS_TABLE
from tests.plugins.memory.test_rag_store_e2e import (  # noqa: F401
    ADMIN,
    MEMBER,
    MEMBER2,
    TENDER,
    _fresh,
    postgres_dsn,
)

# MEMBER (mia) ingests; MEMBER2 (moe) created the project.
PROJECT = ProjectScope(id="p1", creator_user_id="moe", name="HKIA tender")


async def _doc_scope(rag, document_id: str) -> tuple[str, str | None, set[str]]:
    conn = await rag._connect()
    try:
        doc = await conn.fetchrow(
            f"SELECT visibility, project_id FROM {RAG_DOCUMENTS_TABLE} WHERE id = $1",
            document_id,
        )
        chunks = await conn.fetch(
            f"SELECT DISTINCT visibility FROM {RAG_CHUNKS_TABLE} WHERE document_id = $1",
            document_id,
        )
    finally:
        await conn.close()
    return doc["visibility"], doc["project_id"], {r["visibility"] for r in chunks}


@pytest.mark.asyncio
async def test_project_document_is_read_by_writer_creator_and_admin(
    postgres_dsn: str,  # noqa: F811
) -> None:
    rag = await _fresh(postgres_dsn)
    result = await rag.ingest(
        MEMBER, source_kind="file", source_ref="a1", title="Tender", text=TENDER,
        project=PROJECT,
    )
    assert result.project_id == "p1"
    assert await _doc_scope(rag, result.document_id) == (
        "project:p1:moe", "p1", {"project:p1:moe"},
    )
    for reader in (MEMBER, MEMBER2, ADMIN):
        assert await rag.search(reader, "Tender 2026-0418", min_score=0.0), reader
    outsider = MEMBER.__class__(user_id="zed", display="Zed", role="member")
    assert await rag.search(outsider, "Tender 2026-0418", min_score=0.0) == []

    assert await rag.mark_project_deleted("p1", "HKIA tender") == 1
    assert await rag.search(MEMBER2, "Tender 2026-0418", min_score=0.0)


@pytest.mark.asyncio
async def test_personal_document_read_in_a_project_stays_personal(
    postgres_dsn: str,  # noqa: F811
) -> None:
    rag = await _fresh(postgres_dsn)
    first = await rag.ingest(
        MEMBER, source_kind="file", source_ref="a1", title="Tender", text=TENDER
    )
    again = await rag.ingest(
        MEMBER, source_kind="file", source_ref="a1", title="Tender", text=TENDER,
        project=PROJECT,
    )
    assert again.skipped and again.project_id is None
    edited = await rag.ingest(
        MEMBER, source_kind="file", source_ref="a1", title="Tender",
        text=TENDER + "\n\nAddendum.", project=PROJECT,
    )
    assert edited.project_id is None
    assert await _doc_scope(rag, first.document_id) == (
        private("mia"), None, {private("mia")},
    )
