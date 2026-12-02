"""Supabase + pgvector memory provider — the live tier of hybrid memory (D2).

This provider is the **live, queryable** half of Hermes' hybrid memory model.
The curated tier (``tools/memory_tool.py``) stays exactly as-is: a frozen
``MEMORY.md`` / ``USER.md`` snapshot loaded once at session start, so the system
prompt prefix is byte-stable for the life of a conversation and prompt caching
is preserved. This provider adds a second tier the agent reaches **only through
tool calls mid-turn** — ``memory_write`` to persist a volatile/coordination fact
or embedding, ``memory_query`` to recall by meaning. Their results come back as
ordinary *appended tool-result messages*; nothing here is ever spliced into the
system prompt, so a mid-session write never invalidates the cache (proven by the
cache-safety test).

Rows are visibility-scoped by contract **C2** (owner + ``shared`` /
``private:<user_id>``, filtered by principal, RLS as the DB backstop) and routed
through contract **C3** (``app_dev`` / ``app_prod`` Postgres schema by mode).
Many concurrent ``(user, task)`` sessions can write at once because each write
is an independent transaction under Postgres MVCC — no SQLite single-writer
bottleneck.

Activate via ``config.yaml``::

    memory:
      provider: supabase_pgvector

The Postgres DSN is read from contract C3's ``datastore.supabase_app.dsn`` (the
one secret; ``.env`` holds it as ``${DATABASE_URL}``). No new ``HERMES_*`` env
vars are introduced for behaviour.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional

from agent.memory_provider import MemoryProvider
from hermes_cli.access import Principal, normalize_role
from hermes_cli.changes import ChangeLog, initialize_changes
from hermes_cli.config import load_config
from hermes_cli.datastore import SupabaseAppStore, get_store
from hermes_cli.task_registry import (
    LiveMemoryIntentSignals,
    TaskDiscoveryEngine,
    TaskRegistryStore,
)

from .embedding import DEFAULT_DIM
from .rag import DEFAULT_MIN_SCORE as RAG_MIN_SCORE
from .rag import RagStore
from .store import MemoryRecord, PgvectorMemoryStore

logger = logging.getLogger(__name__)

#: Automatic-recall budget. Defaults chosen to be affordable on every turn:
#: one vector search, a handful of rows, and a hard character cap so recall can
#: never crowd out the user's actual message.
RECALL_DEFAULTS = {
    "auto": True,
    "top_k": 5,
    "min_score": 0.35,
    "max_chars": 1200,
    "min_query_chars": 8,
    # Near-identical memories collapse into the existing row. High on purpose:
    # 0.97 catches a re-statement, not two related facts.
    "dedup_threshold": 0.97,
}


#: Document retrieval (FG-21 P4). Off until an instance has ingested something:
#: a ``rag_search`` tool on an empty corpus costs a tool slot on every API call
#: and can only answer "nothing found".
RAG_DEFAULTS = {
    "enabled": False,
    "top_k": 5,
    "min_score": RAG_MIN_SCORE,
}


def _rag_settings(config: Optional[dict]) -> Dict[str, Any]:
    memory = (config or {}).get("memory")
    section = memory.get("rag") if isinstance(memory, dict) else None
    settings = dict(RAG_DEFAULTS)
    if isinstance(section, dict):
        settings.update(section)
    return settings


def _recall_settings(config: Optional[dict]) -> Dict[str, Any]:
    memory = (config or {}).get("memory")
    section = memory.get("recall") if isinstance(memory, dict) else None
    settings = dict(RECALL_DEFAULTS)
    if isinstance(section, dict):
        settings.update(section)
    return settings


def _format_recall(records: List[MemoryRecord], max_chars: int) -> str:
    """Render recalled rows compactly, newest-relevance first.

    Truncation drops whole memories rather than cutting one mid-sentence: half a
    fact is worse than no fact, because the model cannot tell it is reading a
    fragment.
    """
    lines: List[str] = []
    used = 0
    for record in records:
        label = record.topic or record.kind
        # A memory read out of somebody else's private tier arrives labelled, so
        # the model attributes the fact to them rather than to the user it is
        # talking to.
        if record.provenance:
            label = f"{label}, {record.provenance}"
        line = f"- ({label}) {record.text}"
        if used + len(line) > max_chars:
            continue
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    return "<live-memory-recall>\n" + "\n".join(lines) + "\n</live-memory-recall>"


async def _initialize_stores(
    app_store: SupabaseAppStore,
    memory_store: PgvectorMemoryStore,
) -> tuple[TaskRegistryStore, Optional[ChangeLog]]:
    change_log: Optional[ChangeLog] = None
    if app_store.mode == "prod":
        connection = await app_store.connect()
        try:
            await initialize_changes(connection)
        finally:
            await connection.close()
        change_log = ChangeLog(app_store)
    registry = TaskRegistryStore(app_store)
    await memory_store.initialize()
    await registry.initialize()
    return registry, change_log


# ---------------------------------------------------------------------------
# Tool schemas (frozen at session start; results are appended messages)
# ---------------------------------------------------------------------------

QUERY_SCHEMA = {
    "name": "memory_query",
    "description": (
        "Search the live, shared memory store by meaning and get back the most "
        "relevant facts. Use this mid-turn BEFORE answering anything that may "
        "depend on volatile or coordination state, on facts other sessions may "
        "have written, or on what you recorded earlier this conversation — it "
        "reflects writes made moments ago, unlike the frozen memory snapshot in "
        "your system prompt. Results are scoped to what you're allowed to see."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to recall, in natural language.",
            },
            "top_k": {
                "type": "integer",
                "description": "Max results to return (default 10, max 100).",
            },
            "topic": {
                "type": "string",
                "description": "Optional exact-match topic filter.",
            },
            "kind": {
                "type": "string",
                "description": "Optional exact-match kind filter (e.g. 'fact').",
            },
        },
        "required": ["query"],
    },
}

WRITE_SCHEMA = {
    "name": "memory_write",
    "description": (
        "Store a fact in the live, shared memory store so it (and other "
        "sessions) can recall it later via memory_query. Use for volatile or "
        "coordination state and anything worth remembering mid-conversation. "
        "By default the fact is PRIVATE to the current user; pass "
        "visibility='shared' only for org-wide knowledge everyone should see. "
        "This does NOT edit your system prompt — durable, curated facts still go "
        "through the separate 'memory' snapshot tool."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "description": "The fact to store, stated plainly.",
            },
            "visibility": {
                "type": "string",
                "enum": ["private", "shared"],
                "description": "'private' (default, only this user) or 'shared'.",
            },
            "topic": {
                "type": "string",
                "description": "Optional short topic label for later filtering.",
            },
            "kind": {
                "type": "string",
                "description": "Optional category (default 'fact').",
            },
            "scope": {
                "type": "string",
                "enum": ["project", "personal"],
                "description": (
                    "Only matters in a project session, where 'project' is the "
                    "default and files the fact under the project. Use "
                    "'personal' for a fact about the user themselves."
                ),
            },
        },
        "required": ["content"],
    },
}


RAG_SEARCH_SCHEMA = {
    "name": "rag_search",
    "description": (
        "Search the user's ingested documents (Google Drive files, notes, "
        "transcripts) by meaning AND by exact text, and get back the passages "
        "that answer the question, each with the document and section it came "
        "from. Use this whenever a question may be answered by a document — "
        "including when the user has not named a file. ALWAYS cite the "
        "'citation' field of any passage you rely on, verbatim, so the user can "
        "check it. Results are scoped to what this user is allowed to read."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    "What to look for. Natural language works; so do exact "
                    "identifiers such as 'Tender 2026-0418'."
                ),
            },
            "top_k": {
                "type": "integer",
                "description": "Max passages to return (default 5, max 50).",
            },
            "source_kind": {
                "type": "string",
                "description": (
                    "Optional filter, e.g. 'gdrive' to search only Drive "
                    "documents."
                ),
            },
        },
        "required": ["query"],
    },
}


class SupabasePgvectorMemoryProvider(MemoryProvider):
    """Live pgvector memory tier registered through the MemoryProvider ABC."""

    def __init__(self) -> None:
        self._store: Optional[PgvectorMemoryStore] = None
        self._principal: Optional[Principal] = None
        self._session_id = ""
        self._init_error = ""
        self._dim = DEFAULT_DIM
        self._task_discovery: Optional[TaskDiscoveryEngine] = None
        self._task_proposal = ""
        self._task_session = False
        self._recall = dict(RECALL_DEFAULTS)
        self._rag_settings = dict(RAG_DEFAULTS)
        self._rag: Optional[RagStore] = None
        self._project = None
        self._intent_signals = None

    @property
    def name(self) -> str:
        return "supabase_pgvector"

    # -- Availability / config ----------------------------------------------

    def _resolve_dsn(self, config: Optional[dict] = None) -> str:
        try:
            store = get_store("supabase-app", config=config)
            return store.dsn
        except Exception:
            return ""

    def is_available(self) -> bool:
        """True when a Supabase DSN (contract C3) is configured.

        Pure config check — no network — as the ABC requires.
        """
        return bool(self._resolve_dsn())

    def get_config_schema(self) -> List[Dict[str, Any]]:
        return [
            {
                "key": "dsn",
                "description": (
                    "Supabase/Postgres DSN for the app datastore (contract C3). "
                    "Set datastore.supabase_app.dsn in config.yaml, preferably "
                    "as ${DATABASE_URL}."
                ),
                "secret": True,
                "required": True,
                "env_var": "DATABASE_URL",
            },
        ]

    # -- Lifecycle -----------------------------------------------------------

    def _resolve_principal(self, kwargs: Dict[str, Any]) -> Principal:
        """Derive the C2 principal for this session from init kwargs.

        Prefers an explicit ``principal_user_id`` / ``principal_role``, which the
        gateway populates from the ``principals`` table via FG-01's
        ``resolve_principal`` — so a session reads with the role its user
        actually holds. Falls back to the gateway ``user_id`` as a ``member``
        (its own private tier + shared): an identity nothing could resolve gets
        base privilege, never elevated. A local session with no user identity
        maps to the single ``owner`` — the one-brain personal-deployment default
        where the owner sees everything.
        """
        explicit_id = kwargs.get("principal_user_id")
        if explicit_id:
            return Principal(
                user_id=str(explicit_id),
                display=str(kwargs.get("user_name") or explicit_id),
                role=normalize_role(kwargs.get("principal_role")),
            )

        gateway_user = kwargs.get("user_id")
        if gateway_user:
            return Principal(
                user_id=str(gateway_user),
                display=str(kwargs.get("user_name") or gateway_user),
                role=normalize_role(None),
            )
        return Principal(user_id="owner", display="owner", role="owner")

    def initialize(self, session_id: str, **kwargs) -> None:
        self._session_id = session_id or ""
        self._principal = self._resolve_principal(kwargs)
        from hermes_cli.project_memory import resolve_session_project

        self._project = resolve_session_project(self._session_id or None)
        self._task_session = bool(kwargs.get("task")) or ":task:" in str(
            kwargs.get("gateway_session_key") or ""
        )
        try:
            from tools.lazy_deps import ensure

            ensure("datastore.supabase", prompt=False)
        except Exception:
            pass
        try:
            config = load_config()
            self._recall = _recall_settings(config)
            store = get_store("supabase-app")
            self._store = PgvectorMemoryStore(store, config=config)
            self._dim = self._store.dim
            registry, change_log = self._run_async(
                _initialize_stores(store, self._store)
            )
            self._intent_signals = LiveMemoryIntentSignals(
                self._store, project=self._project
            )
            self._task_discovery = TaskDiscoveryEngine.from_config(
                registry,
                self._intent_signals,
                config=config,
                proposal_sink=self._capture_task_proposal,
                change_recorder=change_log,
            )
            self._rag_settings = _rag_settings(config)
            if self._rag_settings.get("enabled"):
                rag = RagStore(self._store)
                self._run_async(rag.initialize())
                self._rag = rag
        except Exception as exc:  # pragma: no cover - env/config dependent
            self._init_error = str(exc)
            self._store = None
            logger.warning("supabase_pgvector initialize failed: %s", exc)

    def _capture_task_proposal(self, proposal: str) -> None:
        self._task_proposal = proposal

    def on_turn_start(
        self,
        turn_number: int,
        message: str,
        **kwargs,
    ) -> None:
        del turn_number, kwargs
        if (
            self._task_discovery is None
            or self._principal is None
            or not message.strip()
        ):
            return
        self._task_proposal = ""
        try:
            outcome = self._run_async(
                self._task_discovery.observe_prompt(
                    self._principal,
                    message,
                    source_session=self._session_id or None,
                    origin=(
                        "discovered_task"
                        if self._task_session
                        else "user"
                    ),
                )
            )
            if self._task_proposal:
                status = (
                    "accepted and tracked"
                    if outcome.action == "task_accepted"
                    else "not accepted"
                )
                self._task_proposal += f"\nApproval result: {status}."
        except Exception:
            logger.debug("task discovery observation failed", exc_info=True)

    def prefetch(self, query: str, **kwargs) -> str:
        """Automatic recall + any pending task-discovery note for this turn.

        Returned text is injected into the *current* user message at API-call
        time only (``agent/conversation_loop.py``): the stored message is not
        mutated and the cached prefix is untouched, so recall cannot invalidate
        the conversation's prompt cache or leak into session persistence. That
        is why recall belongs here rather than in ``system_prompt_block()``.

        Until this existed the tier was write-only: rows accumulated and only a
        deliberate ``memory_query`` tool call ever read them, which in practice
        never happened.
        """
        del kwargs
        blocks: List[str] = []
        recall = self._recall_block(query)
        if recall:
            blocks.append(recall)
        proposal = self._task_proposal
        self._task_proposal = ""
        if proposal:
            blocks.append(
                "<task-discovery>\n"
                f"{proposal}\n"
                "</task-discovery>"
            )
        return "\n\n".join(blocks)

    def _recall_block(self, query: str) -> str:
        if self._store is None or self._principal is None:
            return ""
        if not self._recall.get("auto", True):
            return ""
        text = (query or "").strip()
        if len(text) < int(self._recall.get("min_query_chars", 8)):
            # "ok", "thanks", "yes" carry no retrievable intent; a vector search
            # on them spends a model forward pass to recall noise.
            return ""
        try:
            records = self._run_async(
                self._store.query(
                    self._principal,
                    text,
                    top_k=int(self._recall.get("top_k", 5)),
                    min_score=float(self._recall.get("min_score", 0.35)),
                    record_use=True,
                    session_id=self._session_id or None,
                    **self._recall_project(),
                )
            )
        except Exception:
            # Recall is an enhancement; a failed one must not take the turn
            # down or discard a pending task-discovery note.
            logger.debug("automatic memory recall failed", exc_info=True)
            return ""
        return _format_recall(
            records, int(self._recall.get("max_chars", 1200))
        )

    def system_prompt_block(self) -> str:
        """STATIC provider info only — never dynamic recall (cache-safe).

        Nothing here changes across turns, so including it keeps the system
        prompt byte-stable for the whole conversation. Recall arrives strictly
        via ``memory_query`` tool results, which are appended messages.
        """
        return (
            "# Live Memory (Supabase + pgvector)\n"
            "Beyond the frozen memory snapshot above, you have a LIVE, shared "
            "memory store you reach only through tool calls. It reflects writes "
            "made moments ago (including by other sessions). Call memory_query "
            "before answering anything that may depend on volatile/coordination "
            "state or on facts recorded earlier this conversation, and "
            "memory_write to save a new fact worth recalling later. Reads and "
            "writes never change this system prompt."
        )

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        schemas = [QUERY_SCHEMA, WRITE_SCHEMA]
        if self._rag is not None:
            schemas.append(RAG_SEARCH_SCHEMA)
        return schemas

    def handle_tool_call(self, tool_name: str, args: Dict[str, Any], **kwargs) -> str:
        if self._store is None or self._principal is None:
            return json.dumps(
                {
                    "error": (
                        "Live memory store is unavailable"
                        + (f": {self._init_error}" if self._init_error else "")
                    )
                }
            )
        try:
            if tool_name == "memory_query":
                return self._handle_query(args)
            if tool_name == "memory_write":
                return self._handle_write(args)
            if tool_name == "rag_search":
                return self._handle_rag_search(args)
        except Exception as exc:
            logger.debug("supabase_pgvector tool %s failed: %s", tool_name, exc)
            return json.dumps({"error": f"{tool_name} failed: {exc}"})
        return json.dumps({"error": f"Unknown tool: {tool_name}"})

    def _handle_query(self, args: Dict[str, Any]) -> str:
        assert self._store is not None and self._principal is not None
        query = str(args.get("query", "")).strip()
        if not query:
            return json.dumps({"error": "memory_query requires a 'query'"})
        results = self._run_async(
            self._store.query(
                self._principal,
                query,
                top_k=int(args.get("top_k", 10) or 10),
                kind=args.get("kind") or None,
                topic=args.get("topic") or None,
                session_id=self._session_id or None,
                **self._recall_project(),
            )
        )
        return json.dumps(
            {"results": [record.as_dict() for record in results]},
            ensure_ascii=False,
        )

    def _handle_write(self, args: Dict[str, Any]) -> str:
        assert self._store is not None and self._principal is not None
        content = str(args.get("content", "")).strip()
        if not content:
            return json.dumps({"error": "memory_write requires 'content'"})
        record = self._run_async(
            self._store.write(
                self._principal,
                content,
                kind=str(args.get("kind") or "fact"),
                topic=args.get("topic") or None,
                visibility=args.get("visibility") or None,
                source_session=self._session_id or None,
                **self._write_project(args),
                dedup_threshold=float(
                    self._recall.get("dedup_threshold", 0.97)
                ),
            )
        )
        return json.dumps(
            {"stored": record.as_dict()},
            ensure_ascii=False,
        )

    def on_session_switch(self, new_session_id: str, **kwargs) -> None:
        """``/resume``, ``/new``, ``/branch`` or compression: re-resolve the project.

        The resolver already lets only a compression continuation inherit its
        parent's project, so a branch or a new chat gets its own (or none).
        """
        from hermes_cli.project_memory import resolve_session_project

        self._session_id = new_session_id or ""
        self._project = resolve_session_project(self._session_id or None)
        signals = getattr(self, "_intent_signals", None)
        if signals is not None:
            signals._project = self._project

    def _recall_project(self) -> Dict[str, Any]:
        """Inside a project, recall ranks its memories first (FG-39 P2)."""
        project = getattr(self, "_project", None)
        return {"project_id": project.id} if project is not None else {}

    def _write_project(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """The ``project`` a write is filed under (FG-39); empty when personal."""
        if self._project is None:
            return {}
        if str(args.get("scope") or "project") == "personal":
            # Remembered, so a later backfill of the project leaves it personal.
            return {"opted_out_project": self._project.id}
        return {"project": self._project}

    def _handle_rag_search(self, args: Dict[str, Any]) -> str:
        assert self._principal is not None
        if self._rag is None:
            return json.dumps(
                {"error": "Document search is not enabled (memory.rag.enabled)"}
            )
        query = str(args.get("query", "")).strip()
        if not query:
            return json.dumps({"error": "rag_search requires a 'query'"})
        hits = self._run_async(
            self._rag.search(
                self._principal,
                query,
                top_k=int(
                    args.get("top_k") or self._rag_settings.get("top_k", 5)
                ),
                min_score=float(self._rag_settings.get("min_score", 0.35)),
                source_kind=args.get("source_kind") or None,
                **self._recall_project(),
            )
        )
        return json.dumps(
            {"passages": [hit.as_dict() for hit in hits]},
            ensure_ascii=False,
        )

    # -- Async bridge --------------------------------------------------------

    @staticmethod
    def _run_async(coro):
        """Run a coroutine to completion on a private loop and return its result.

        The agent loop is synchronous; asyncpg is async. Running on a fresh loop
        in a worker thread avoids any 'event loop already running' clash if this
        provider is ever driven from an async context.
        """
        import asyncio

        box: Dict[str, Any] = {}

        def runner() -> None:
            try:
                box["result"] = asyncio.run(coro)
            except BaseException as exc:  # noqa: BLE001 - re-raised on caller thread
                box["error"] = exc

        thread = threading.Thread(target=runner, name="pgvector-memory")
        thread.start()
        thread.join()
        if "error" in box:
            raise box["error"]
        return box.get("result")


def register(ctx) -> None:
    """Plugin entry point: register the provider with the memory manager."""
    ctx.register_memory_provider(SupabasePgvectorMemoryProvider())


__all__ = ["SupabasePgvectorMemoryProvider", "register"]
