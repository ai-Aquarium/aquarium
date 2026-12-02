"""FG-39: a project session files its writes and intent signals under the project."""

from __future__ import annotations

import asyncio
import json

from hermes_cli.access import Principal
from hermes_cli.project_memory import ProjectScope
from hermes_cli.task_registry import LiveMemoryIntentSignals
from plugins.memory.supabase_pgvector import SupabasePgvectorMemoryProvider
from plugins.memory.supabase_pgvector.store import MemoryRecord

TENDER = ProjectScope(id="p1", creator_user_id="bob", name="HKIA tender")
ALICE = Principal(user_id="alice", display="Alice", role="member")


class _RecordingStore:
    dim = 256

    def __init__(self) -> None:
        self.writes: list[dict] = []
        self.queries: list[dict] = []

    async def write(self, principal, text, **kwargs):
        self.writes.append(kwargs)
        return MemoryRecord(
            id="m1", owner_user_id=principal.user_id, visibility="x", kind="fact",
            text=text, topic=None, source_session=None, created_at=None,
        )

    async def query(self, principal, query_text, **kwargs):
        self.queries.append(kwargs)
        return []


def _provider(project) -> tuple[SupabasePgvectorMemoryProvider, _RecordingStore]:
    provider = SupabasePgvectorMemoryProvider()
    store = _RecordingStore()
    provider._store = store  # type: ignore[assignment]
    provider._principal = ALICE
    provider._session_id = "s1"
    provider._project = project
    return provider, store


def test_project_session_writes_to_the_project_unless_personal() -> None:
    provider, store = _provider(TENDER)
    provider.handle_tool_call("memory_write", {"content": "deadline friday"})
    provider.handle_tool_call(
        "memory_write", {"content": "alice likes email", "scope": "personal"}
    )
    assert store.writes[0]["project"] is TENDER
    assert "project" not in store.writes[1]
    assert store.writes[1]["opted_out_project"] == "p1"


def test_personal_session_writes_carry_no_project() -> None:
    provider, store = _provider(None)
    result = provider.handle_tool_call("memory_write", {"content": "a fact"})
    assert "stored" in json.loads(result)
    assert "project" not in store.writes[0]


def test_write_schema_is_the_same_in_every_session() -> None:
    in_project, _ = _provider(TENDER)
    personal, _ = _provider(None)
    assert json.dumps(in_project.get_tool_schemas(), sort_keys=True) == json.dumps(
        personal.get_tool_schemas(), sort_keys=True
    )


def test_intent_signals_in_a_project_are_tagged() -> None:
    store = _RecordingStore()
    asyncio.run(LiveMemoryIntentSignals(store, project=TENDER).record(ALICE, "draft the bid"))
    asyncio.run(LiveMemoryIntentSignals(store).record(ALICE, "draft the bid"))
    assert store.writes[0]["project"] is TENDER and store.writes[0]["visibility"] is None
    assert "project" not in store.writes[1] and store.writes[1]["visibility"] == "private"


def test_recall_inside_a_project_ranks_its_memories_first() -> None:
    provider, store = _provider(TENDER)
    provider.handle_tool_call("memory_query", {"query": "deadline"})
    provider._recall_block("when is the tender deadline")
    personal, personal_store = _provider(None)
    personal.handle_tool_call("memory_query", {"query": "deadline"})
    assert [q["project_id"] for q in store.queries] == ["p1", "p1"]
    assert "project_id" not in personal_store.queries[0]


def test_session_switch_re_resolves_the_project(monkeypatch) -> None:
    import hermes_cli.project_memory as project_memory

    provider, store = _provider(TENDER)
    signals = LiveMemoryIntentSignals(store, project=TENDER)
    provider._intent_signals = signals
    monkeypatch.setattr(project_memory, "resolve_session_project", lambda sid: None)
    provider.on_session_switch("s2", reset=True)
    provider.handle_tool_call("memory_query", {"query": "deadline"})
    provider.handle_tool_call("memory_write", {"content": "a fact"})
    assert provider._session_id == "s2" and "project_id" not in store.queries[0]
    assert "project" not in store.writes[0] and signals._project is None
