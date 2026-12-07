"""site_db: the agent's way into site-to-schema data (plan 2026-11-10-001 §3.5).

Every action acts for the person the tool call is bound to and checks their
access to the site exactly like the Aquarium API does. Reads run as the
site's own read-only database role, so a query can only see that site's
schema. Designs are proposed here and approved by a site admin — in
agent-home, or here with ``approve_design`` when the person says so.
``explore`` / ``preview`` run the logged-in study steps of the
site-to-schema skill here, where the credential store and the bound person
are, because the agent's terminal may be a sandboxed user without either.
Service-gated: it only appears when the app database is configured.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Mapping, Optional

from tools.registry import registry

logger = logging.getLogger(__name__)

ACTIONS = (
    "list_sites",
    "create_site",
    "get_design",
    "propose_design",
    "approve_design",
    "describe",
    "query",
    "refresh",
    "run_status",
    "explore",
    "preview",
    "app_describe",
    "app_query",
    "admin_query",
    "dictionary",
    "check_answerable",
    "study",
    "suggest_joins",
    "propose_dictionary",
    "list_sources",
)

def _items(*fields: str) -> dict:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {f: {"type": "string"} for f in fields},
            "required": [fields[0]],
        },
    }


# The shape hermes_cli.data_dictionary.validate_entry accepts.
_DICTIONARY_ENTRY = {
    "type": "object",
    "properties": {
        "meaning": {"type": "string", "description": "what the table holds"},
        "row": {"type": "string", "description": "what one row is"},
        "grain": {"type": "string"},
        "columns": {
            "type": "object",
            "description": "{column name: what it means}",
            "additionalProperties": {"type": "string"},
        },
        "joins": _items("to", "on", "note"),
        "metrics": _items("name", "definition", "sql"),
        "examples": _items("question", "sql"),
    },
}

SCHEMA = {
    "name": "site_db",
    "description": (
        "Work with source sites stored as database schemas (site-to-schema). Actions: "
        "list_sites; create_site (name, base_url, login_url, username, password); "
        "get_design (site); propose_design (site, design, recipe) — stores a design for "
        "approval, creates nothing; approve_design (site, version) — only when the person "
        "explicitly approves; describe (site, entity?, q? keywords — also the tables the dictionary ranks highest) — tables with row counts, or one table's "
        "columns with fill, distinct counts and ratios, date formats and common values: use before writing SQL; query (site, sql: one SELECT over the site's tables, at most "
        "500 rows); refresh (site, entities?, mode? incremental|full) — starts a backend "
        "refresh; run_status (site) — recent refresh runs. Studying a site (logs in with the "
        "site's saved login, read-only, writes nothing): explore (site, recipe = draft with "
        "base_url + login, goto: page paths and/or probes: [{name, steps}]) — page inventories: "
        "buttons, forms, tables, DataTables, JSON calls, never-click controls; preview (site, "
        "recipe? default the newest proposed, entities?, mode? default full, cursors?, max_rows "
        "per entity, default 50, sample) — dry run: counts, sample rows, duplicate keys, failures. "
        "Aquarium's own data (no site): app_describe — areas (todos, goals, files, inbox, "
        "knowledge_documents, knowledge_chunks) with columns and the rows this person can see; "
        "app_query (areas, sql) — one SELECT over private copies of those areas, each a table "
        "named after its area, at most 500 rows. "
        "admin_query (sql) — owner/admin only, break-glass for what the areas can't answer: one "
        "SELECT over Aquarium's own app tables, at most 200 rows and 15 s; the person approves "
        "every call. Secret tables and columns (credentials, tokens, password hashes, payloads) "
        "can't be read; the result lists them under hidden. "
        "Data sources beyond sites: list_sources — every source this person can see: sites, "
        "app, and databases connected in Settings (SQL Server, PostgreSQL, MySQL, SQLite) with ref "
        "<engine>:<connection>; describe / query also take source= (site slug, app, ref or id) "
        "instead of site=, and query takes params {name: value} for :name placeholders — put "
        "values in params, never paste them into sql. Results may add unknown_names: table "
        "names the dictionary doesn't know, each with the closest real names — a warning to "
        "check the SQL, the query still ran. Admins and everyone a connection is shared "
        "with read it through its owner's saved read-only login. "
        "Data dictionary (source = site slug, app, connection ref or source id): dictionary — the "
        "approved meaning of each table, its grain, joins, metrics and examples; read it before "
        "writing SQL (q? the question — a large dictionary returns only the top_k? best-matching "
        "entries plus catalog hits flagging undescribed tables, or without q an index of table "
        "names; entity? one table's entry; source=all with q finds the matching tables in every "
        "source you can read); check_answerable (source, q) — a cheap pre-flight: whether the "
        "question's tables are described (coverage covered|partially|none) with each match's "
        "joins; call it before spending study/query calls; study (source, schemas? entities?) — structure and samples of the undescribed tables "
        "first (a big source: the schemas its owner chose, or schemas=/entities= table names) plus which are undescribed; "
        "suggest_joins (source, entities?) — finds undeclared foreign-key joins: catalog shortlist, "
        "reranker or LLM pick, verified by sampling the columns' values (≥0.9 containment); verified "
        "joins the ranker and LLM agree on are approved automatically (approved_by auto:suggest_joins), "
        "the rest wait in the draft for the source owner; "
        "propose_dictionary (source, tables: {table: {meaning, row, grain, columns: {col: text}, "
        "joins: [{to, on}], metrics: [{name, definition, sql}], examples: [{question, sql}]}}, "
        "remove?, glossary?, note, origin? chat|study|feedback) — adds to the draft the owner "
        "approves in agent-home; never call it unless the person asked or confirmed."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "site": {"type": "string", "description": "Site slug or id."},
            "name": {"type": "string"},
            "base_url": {"type": "string"},
            "login_url": {"type": "string"},
            "username": {"type": "string"},
            "password": {"type": "string"},
            "design": {"type": "object", "description": "propose_design: design.json"},
            "recipe": {"type": "object", "description": "propose_design / explore / preview: recipe.json"},
            "goto": {"type": "array", "items": {"type": "string"}, "description": "explore: page paths"},
            "probes": {
                "type": "array",
                "items": {"type": "object"},
                "description": 'explore: [{"name": ..., "steps": [read-only recipe steps]}]',
            },
            "cursors": {"type": "object", "description": "preview: {entity: cursor value} (incremental)"},
            "sample": {"type": "integer", "description": "preview: sample rows per entity (default 3)"},
            "version": {"type": "integer", "description": "approve_design: design version"},
            "entity": {"type": "string", "description": "describe: one table name"},
            "q": {"type": "string", "description": "describe / dictionary: the question or keywords"},
            "top_k": {"type": "integer", "description": "dictionary q: most tables to return (default 8)"},
            "source": {
                "type": "string",
                "description": "site slug, app, a connection ref like mssql:erp, a source id, or all (dictionary q)",
            },
            "params": {"type": "object", "description": "query: values for :name placeholders"},
            "schemas": {"type": "array", "items": {"type": "string"},
                        "description": "study: only tables in these schemas"},
            "tables": {
                "type": "object",
                "description": "propose_dictionary: {table name: entry}, the whole entry for each table",
                "additionalProperties": _DICTIONARY_ENTRY,
            },
            "remove": {"type": "array", "items": {"type": "string"}},
            "glossary": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"term": {"type": "string"}, "definition": {"type": "string"}},
                    "required": ["term"],
                },
            },
            "note": {"type": "string"},
            "origin": {"type": "string", "enum": ["chat", "study", "feedback"]},
            "areas": {"type": "array", "items": {"type": "string"}, "description": "app_query: areas to copy"},
            "sql": {"type": "string", "description": "query: one SELECT statement"},
            "max_rows": {"type": "integer"},
            "entities": {"type": "array", "items": {"type": "string"}},
            "mode": {"type": "string", "enum": ["incremental", "full"]},
        },
        "required": ["action"],
    },
}


def check_site_db_requirements() -> bool:
    try:
        from hermes_cli import site_sources

        return site_sources.database().configured()
    except Exception:  # noqa: BLE001
        return False


def _result(**data: Any) -> str:
    return json.dumps({"success": True, **data}, ensure_ascii=False, default=str)


def _error(message: str, **extra: Any) -> str:
    return json.dumps(
        {"success": False, "error": message, **{k: v for k, v in extra.items() if v}},
        ensure_ascii=False,
    )


def _principal():
    from hermes_cli.access import Principal, normalize_role
    from hermes_cli.site_sources import SiteError
    from tools.access_policy import current_principal

    user_id, role = current_principal()
    if not user_id:
        raise SiteError("no signed-in person is bound to this request")
    return Principal(user_id=user_id, display=user_id, role=normalize_role(role))


async def _site(principal: Any, ref: Any, *, need: str = "read"):
    from hermes_cli import site_sources as ss

    if not ref:
        raise ss.SiteError("site= is required")
    site = await ss.find_site(str(ref), profile=ss.current_profile())
    grant = None
    if site is not None and not ss._is_profile_admin(principal) and site.owner_user_id != principal.user_id:
        grant = await ss.grant_for(site.id, principal.user_id)
    access = ss.access_level(site, principal, grant) if site is not None else None
    if access is None:
        raise ss.SiteError(f"no site {ref!r}")
    if need == "admin" and access != "admin":
        raise ss.SiteError("you can read this site but not manage it")
    return site, access


STUDY_TABLES = 20


async def _dict_source(principal: Any, ref: Any, *, need: str = "read"):
    from hermes_cli import data_dictionary as dd
    from hermes_cli import site_sources as ss

    ref = str(ref or "app").strip()
    profile = ss.current_profile()
    own = []
    if ref != "app":
        try:
            own = await dd.sync_connection_sources(principal, profile)
        except Exception:  # noqa: BLE001 - no credential store: sites and app still work
            own = []
    sources = await dd.sync_sources(profile)
    site = None
    source = None
    if ref == "app":
        source = next((s for s in sources if s.kind == "app"), None)
    elif ":" in ref:
        source = next((s for s in own if s.ref == ref), None)
        if source is None:
            shared = [s for s in sources if s.ref == ref]
            shared = [s for s in shared if await dd.resolve_access(s, principal)]
            source = shared[0] if len(shared) == 1 else None
    else:
        source = next((s for s in sources if s.id == ref), None)
        if source is not None and source.kind == "site" and source.site_id:
            site = await ss.get_site(source.site_id)
        if source is None:
            site, _access = await _site(principal, ref)
            source = next((s for s in sources if s.site_id == site.id), None)
    access = await dd.resolve_access(source, principal) if source is not None else None
    if access is None:
        raise ss.SiteError(
            f"no dictionary for {ref!r} is shared with you; answer from the table structure"
        )
    if not dd.allows(access, need):
        raise ss.SiteError("you can read this dictionary but not suggest changes to it")
    return source, access, site


async def _ranked_tables(principal: Any, site: Any, q: str) -> list:
    """The site's tables its dictionary+catalog rank highest for ``q`` (meta form)."""
    import logging

    from hermes_cli import data_dictionary_search as dds

    try:
        source, _access, _site = await _dict_source(principal, site.slug)
        return await dds.rank_tables(source, q, meta=True)
    except Exception:  # noqa: BLE001 - describe still answers from keywords
        logging.getLogger(__name__).debug("no dictionary ranking for describe", exc_info=True)
        return []


async def _ranked_source_tables(source: Any, q: str) -> list:
    """``source``'s tables its dictionary+catalog rank highest for ``q`` (meta form)."""
    import logging

    from hermes_cli import data_dictionary_search as dds

    try:
        return await dds.rank_tables(source, q, meta=True)
    except Exception:  # noqa: BLE001 - describe still answers from keywords
        logging.getLogger(__name__).debug("no dictionary ranking for describe", exc_info=True)
        return []


def _annotate_described(tables: list, matches: list) -> list:
    """Mark each adapter table dict with the match's ``described`` flag + joins."""
    by_name = {m["name"]: m for m in matches or []}
    for table in tables:
        match = by_name.get(table.get("name") or table.get("table"))
        if match is not None:
            table["described"] = match["described"]
            if match.get("joins"):
                table["joins"] = match["joins"]
            if match.get("matched_columns"):
                table["matched_columns"] = match["matched_columns"]
    return tables


async def _dictionary_action(action: str, principal: Any, args: Mapping[str, Any]) -> str:
    from hermes_cli import app_data
    from hermes_cli import data_dictionary as dd
    from hermes_cli import site_sources as ss

    from hermes_cli import data_dictionary_search as dds

    need = "read" if action in ("dictionary", "check_answerable") else "propose"
    if action == "dictionary" and str(args.get("source") or "").strip() == "all":
        return _result(matches=await dds.search_all(
            principal, ss.current_profile(), str(args.get("q") or "")))
    source, access, site = await _dict_source(principal, args.get("source"), need=need)
    found = await dd.dictionary(source, draft=dd.sees_draft(source, access))
    approved = found["approved"]
    if action == "check_answerable":
        q = str(args.get("q") or "").strip()
        if not q:
            raise ss.SiteError("check_answerable needs q= (the question)")
        return _result(source=source.view(access), **await dds.answerable(
            source, approved, q, top_k=int(args.get("top_k") or dds.TOP_K)))
    if action == "dictionary":
        entity = str(args.get("entity") or "").strip()
        described = ((approved or {}).get("entries") or {}).get("tables") or {}
        undescribed = bool(entity) and entity not in described
        out: dict[str, Any] = {"source": source.view(access), "approved": approved and {
            "version": approved["version"],
            **({} if undescribed else await dds.lookup(
                source, approved, q=args.get("q"), entity=entity or None,
                top_k=int(args.get("top_k") or dds.TOP_K)))}}
        if approved and out["approved"].get("search", {}).get("catalog"):
            described_tables = ((approved.get("entries") or {}).get("tables") or {})
            out["approved"]["search"]["catalog"] = [
                {"described": hit["name"] in described_tables, **hit}
                for hit in out["approved"]["search"]["catalog"]
            ]
        if approved and "index" in out["approved"]:
            out["note"] = ("This dictionary is large: call dictionary again with q= (the question) "
                           "or entity= to read the entries you need.")
        if undescribed:
            out.update(await _study_on_demand(
                source, principal, entity, values=await _row_access(principal, source, site)))
        if found.get("draft"):
            out["draft"] = {k: found["draft"][k] for k in ("version", "changed_tables")}
        if approved is None:
            out["note"] = "Nothing approved yet: answer from describe, and say the tables aren't described."
        if found.get("schema_drift"):
            out["note"] = (
                (out.get("note") or "")
                + " Entries marked stale no longer match the schema — study them, "
                  "then propose_dictionary to update the draft."
            ).strip()
        return _result(**out)
    if action == "study":
        described = set(((approved or {}).get("entries") or {}).get("tables") or {})
        if site is not None:
            tables = study_order(await ss.table_summaries(site), described, tables=args.get("entities"))
            values = await _row_access(principal, source, site)
            detail = [
                await ss.describe_entity(site, t["name"]) if values else _structure_only(
                    await ss.describe_entity(site, t["name"], samples=0))
                for t in tables[:STUDY_TABLES]
            ]
        elif source.kind == "connection":
            from hermes_cli import data_engines as de

            adapter = await de.adapter_for(source, principal)
            tables = study_order(
                await adapter.list_tables(), described,
                schemas=args.get("schemas") or source.study_schemas, tables=args.get("entities"),
            )
            detail = [await adapter.describe_table(t["name"]) for t in tables[:STUDY_TABLES]]
        else:
            detail = tables = await app_data.describe(principal)
        names = [t.get("name") or t.get("table") for t in tables]
        return _result(
            source=source.view(access),
            tables=detail,
            undescribed=[n for n in names if n not in described],
            stale=[d["table"] for d in found.get("schema_drift") or [] if d.get("change") != "added"],
            approved_version=approved and approved["version"],
            next=("Draft entries from this, ask the person about anything unclear, then "
                  "propose_dictionary with origin=study."),
        )
    if action == "suggest_joins":
        from hermes_cli import data_engines as de
        from hermes_cli import dictionary_joins as dj

        adapter = await de.adapter_for(source, principal)
        found_joins = await dj.suggest_joins(
            source, adapter,
            verify=await _row_access(principal, source, site),
            tables=args.get("entities"),
        )
        emitted = await dj.emit_suggested(
            source, found_joins["suggested"], by=principal.user_id
        )
        return _result(
            source=source.view(access),
            **found_joins,
            **emitted,
            next=("High-confidence joins are already approved (approved_by "
                  "auto:suggest_joins); the rest wait in the draft for the source "
                  "owner's review."),
        )
    origin = str(args.get("origin") or "chat")
    if origin not in ("chat", "study", "feedback"):
        raise ss.SiteError("origin must be chat, study or feedback")
    proposed = await dd.propose(
        source, tables=args.get("tables"), remove=args.get("remove") or [],
        glossary=args.get("glossary"), origin=origin, note=str(args.get("note") or ""),
        by=principal.user_id, blind=not dd.sees_draft(source, access),
    )
    return _result(
        proposed=proposed,
        next=(f"Tell the person draft v{proposed['version']} waits for the source owner's "
              "approval in agent-home under Data. Answers keep using the approved version."),
    )


def study_order(
    found: list, described: set, *, schemas: Any = None, tables: Any = None
) -> list:
    """What a study reads first: the named tables, else the chosen schemas'
    undescribed tables before the described ones."""
    wanted = [str(t) for t in tables] if isinstance(tables, list) else []
    if wanted:
        by_name = {t.get("name"): t for t in found}
        return [by_name[n] for n in dict.fromkeys(wanted) if n in by_name]
    chosen = set(schemas or []) if isinstance(schemas, list) else set()
    if chosen:
        found = [t for t in found if t.get("schema") in chosen]
    return sorted(found, key=lambda t: t.get("name") in described)


_ROW_STATS = ("rows", "filled", "distinct", "distinct_ratio", "date_format", "common_values", "sample")


async def _row_access(principal: Any, source: Any, site: Any) -> bool:
    """Whether the caller may see a source's row values, not just its structure.

    Data › Access shares a dictionary; a site's rows stay governed by
    Sites › Sharing. App data is scoped per person, and a Settings data source
    is read through its owner's login by everyone it is shared with.
    """
    from hermes_cli import site_sources as ss

    if source.kind != "site":
        return True
    if site is None:
        return False
    try:
        await _site(principal, site.slug)
    except ss.SiteError:
        return False
    return True


def _structure_only(table: Mapping[str, Any]) -> dict:
    """A described table without anything read from its rows."""
    out = {k: v for k, v in table.items() if k not in _ROW_STATS}
    out["columns"] = [
        {k: v for k, v in col.items() if k not in _ROW_STATS} for col in table.get("columns") or []
    ]
    out["values_hidden"] = "you can see this source's structure, not its rows (Sites › Sharing)"
    return out


async def _study_on_demand(source: Any, principal: Any, entity: str, *, values: bool) -> dict:
    """A table the dictionary doesn't describe yet, studied the first time it is asked about.

    Without row access only its structure is read (no sample values).
    """
    from hermes_cli import data_engines as de

    try:
        adapter = await de.adapter_for(source, principal)
        if values:
            table = await adapter.describe_table(entity)
        else:
            table = _structure_only(await adapter.describe_table(entity, samples=0))
    except Exception as exc:  # noqa: BLE001 - the dictionary answer still stands
        return {"undescribed": [entity], "note": f"{entity} isn't described yet ({exc})."}
    return {
        "undescribed": [entity],
        "studied": table,
        "next": (f"{entity} isn't in the dictionary yet: answer from this structure, say so, "
                 "and offer to propose its entry with propose_dictionary origin=study."),
    }


async def _unknown_names(source: Any, sql: str, engine: str) -> list:
    """Table refs in ``sql`` the dictionary/catalog doesn't know — a warning, never a block."""
    import logging

    from hermes_cli import data_dictionary_search as dds
    from hermes_cli import data_engines as de

    try:
        names = await dds.known_identifiers(source)
        return de.validate_identifiers(sql, names, engine)
    except Exception:  # noqa: BLE001 - a grounding hint never breaks a query
        logging.getLogger(__name__).debug("identifier check failed", exc_info=True)
        return []


async def _query_json(
    source: Any,
    adapter: Any,
    principal: Any,
    args: Mapping[str, Any],
    *,
    max_rows: Any,
    dictionary_version: Any = None,
    base: Optional[Mapping[str, Any]] = None,
    **extra: Any,
) -> str:
    """One SELECT through ``run_query``; ``unknown_names`` rides on the result and on errors."""
    from hermes_cli import data_engines as de
    from hermes_cli import site_sources as ss

    sql = str(args.get("sql") or "")
    try:
        result = await de.run_query(
            source,
            adapter,
            principal,
            sql,
            args.get("params"),
            max_rows=max_rows,
            dictionary_version=dictionary_version,
            **extra,
        )
    except ss.SiteError as exc:
        return _error(
            str(exc), unknown_names=await _unknown_names(source, sql, adapter.engine)
        )
    unknown = await _unknown_names(source, sql, adapter.engine)
    if unknown:
        result["unknown_names"] = unknown
    return _result(**dict(base or {}), **result)


async def _source_action(action: str, principal: Any, args: Mapping[str, Any]) -> str:
    """describe / query against any data source through its engine adapter."""
    from hermes_cli import data_dictionary as dd
    from hermes_cli import data_engines as de

    source, access, site = await _dict_source(principal, args.get("source"), need="read")
    if site is not None:
        site, _site_access = await _site(principal, site.slug)
    adapter = await de.adapter_for(source, principal)
    view = source.view(access)
    if action == "describe":
        if args.get("entity"):
            return _result(source=view, table=await adapter.describe_table(str(args["entity"])))
        q = args.get("q") or None
        matches = await _ranked_source_tables(source, q) if q else None
        names = [m["name"] for m in matches] if matches else None
        return _result(
            source=view,
            tables=_annotate_described(await adapter.find_tables(q, names), matches),
        )
    found = await dd.dictionary(source)
    approved = found.get("approved")
    return await _query_json(
        source,
        adapter,
        principal,
        args,
        max_rows=args.get("max_rows") or de.MAX_ROWS,
        dictionary_version=approved and approved["version"],
        base={"source": view},
    )


async def _admin_query(principal: Any, args: Mapping[str, Any]) -> str:
    """Break-glass read of the app schema: refused, approved per call, audited."""
    import time

    from agent.redact import redact_sensitive_text
    from hermes_cli import app_admin_query as aq
    from hermes_cli.dashboard_auth.audit import AuditEvent, audit_log
    from hermes_cli.site_sources import SiteError
    from tools.approval import get_current_session_key, request_one_time_approval

    sql = str(args.get("sql") or "")
    started = time.monotonic()

    async def audit(outcome: str, **extra: Any) -> None:
        shown = redact_sensitive_text(sql)[:4000]
        ms = int((time.monotonic() - started) * 1000)
        audit_log(
            AuditEvent.APP_ADMIN_QUERY,
            user_id=principal.user_id,
            role=principal.role,
            session=get_current_session_key(default=""),
            outcome=outcome,
            sql=shown,
            ms=ms,
            **extra,
        )
        # The Admin queries list on the Aquarium data page; the audit line above stays the record.
        try:
            from gateway.session_context import get_session_env
            from hermes_cli import data_dictionary as dd
            from hermes_cli.site_sources import current_profile

            await asyncio.wait_for(
                dd.log_admin_query(
                    principal,
                    profile=current_profile(),
                    outcome=outcome,
                    sql=shown,
                    session_id=get_session_env("HERMES_SESSION_ID", ""),
                    reason=str(extra.get("reason") or ""),
                    ms=ms,
                    rows=int(extra.get("rows") or 0),
                    truncated=bool(extra.get("truncated")),
                ),
                timeout=5,
            )
        except Exception as exc:
            logger.debug("admin query not added to the Admin queries list: %s", exc)

    why = aq.refusal(principal)
    if why:
        await audit("refused", reason=why)
        raise SiteError(why)
    try:
        sql = aq.check_sql(sql)
    except SiteError as exc:
        await audit("invalid", reason=str(exc))
        raise
    command, description = aq.summary(sql)
    approval = await asyncio.to_thread(
        request_one_time_approval, command, description, pattern_key="site_db:admin_query"
    )
    if not approval["approved"]:
        await audit(approval["outcome"])
        return _error(approval["message"])
    try:
        result = await aq.query(principal, sql, max_rows=args.get("max_rows"))
    except Exception as exc:
        await audit("failed", reason=redact_sensitive_text(str(exc))[:500])
        raise
    await audit("ok", rows=result["row_count"], truncated=result["truncated"])
    return _result(**result)


async def site_db_tool(args: Mapping[str, Any], **_kw: Any) -> str:
    from hermes_cli import site_sources as ss
    from hermes_cli.config import load_config_readonly

    action = str(args.get("action") or "")
    if action not in ACTIONS:
        return _error(f"action must be one of {', '.join(ACTIONS)}")
    try:
        principal = _principal()
        if action == "list_sites":
            sites = await ss.list_sites(profile=ss.current_profile())
            grants = {} if ss._is_profile_admin(principal) else await ss.grants_of(principal.user_id)
            out = []
            for site in sites:
                access = ss.access_level(site, principal, grants.get(site.id))
                if access is not None:
                    out.append(site.view(access))
            return _result(sites=out)
        if action == "create_site":
            if not ss.can_create(principal, load_config_readonly() or {}):
                raise ss.SiteError("your role can't add sites; ask the owner or an admin")
            body = {k: args.get(k) for k in ("name", "base_url", "login_url", "username", "password") if args.get(k)}
            site = await ss.create_site(principal, body)
            return _result(site=site.view("admin"))
        if action == "app_describe":
            from hermes_cli import app_data

            return _result(areas=await app_data.describe(principal))
        if action == "admin_query":
            return await _admin_query(principal, args)
        if action == "app_query":
            from hermes_cli import data_engines as de

            return await _query_json(
                "app",
                de.AppAdapter(principal),
                principal,
                args,
                max_rows=args.get("max_rows") or ss.MAX_QUERY_ROWS,
                areas=args.get("areas") or None,
            )
        if action in ("dictionary", "check_answerable", "study", "suggest_joins", "propose_dictionary"):
            return await _dictionary_action(action, principal, args)
        if action == "list_sources":
            from hermes_cli import data_dictionary as dd

            return _result(sources=await dd.list_sources(principal, ss.current_profile()))
        if action in ("describe", "query") and args.get("source") and not args.get("site"):
            return await _source_action(action, principal, args)
        need = "admin" if action in ("propose_design", "approve_design", "refresh", "explore", "preview") else "read"
        site, access = await _site(principal, args.get("site"), need=need)
        if action == "get_design":
            designs = await ss.list_designs(site)
            if access != "admin":
                for item in designs:
                    item.pop("recipe", None)
            return _result(site=site.view(access), designs=designs[:3])
        if action == "propose_design":
            proposed = await ss.propose_design(
                site, args.get("design"), args.get("recipe"), by=principal.user_id
            )
            return _result(
                proposed=proposed,
                next="Show the person the design and wait for their approval before approve_design.",
            )
        if action == "approve_design":
            if args.get("version") is None:
                raise ss.SiteError("approve_design needs version=")
            return _result(approved=await ss.apply_design(site, int(args["version"]), approved_by=principal.user_id))
        if action in ("describe", "query"):
            from hermes_cli import data_engines as de

            adapter = de.SiteAdapter(site)
            if action == "describe" and args.get("entity"):
                return _result(site=site.slug, table=await adapter.describe_table(str(args["entity"])))
            if action == "describe":
                q = args.get("q") or None
                matches = await _ranked_tables(principal, site, q) if q else None
                names = [m["name"] for m in matches] if matches else None
                return _result(
                    site=site.slug,
                    tables=_annotate_described(await adapter.find_tables(q, names), matches),
                )
            return await _query_json(
                f"site:{site.slug}",
                adapter,
                principal,
                args,
                max_rows=args.get("max_rows") or ss.MAX_QUERY_ROWS,
                base={"site": site.slug},
            )
        if action == "refresh":
            run = await ss.start_refresh(
                site, trigger="agent", entities=args.get("entities") or None, mode=args.get("mode")
            )
            return _result(run=run, next="Use run_status to follow it.")
        if action == "explore":
            return _result(site=site.slug, **(await ss.explore_site(
                site, principal, recipe=args.get("recipe"), probes=args.get("probes"), goto=args.get("goto"))))
        if action == "preview":
            return _result(site=site.slug, **(await ss.preview_recipe(
                site, principal, recipe=args.get("recipe"), entities=args.get("entities") or None,
                mode=args.get("mode"), cursors=args.get("cursors"), row_limit=args.get("max_rows"),
                sample=args.get("sample"))))
        return _result(runs=(await ss.list_runs(site, limit=10)))
    except ss.SiteError as exc:
        return _error(str(exc))
    except Exception as exc:  # noqa: BLE001
        return _error(f"{type(exc).__name__}: {exc}")


registry.register(
    name="site_db",
    toolset="site_db",
    schema=SCHEMA,
    handler=site_db_tool,
    check_fn=check_site_db_requirements,
    is_async=True,
    emoji="🗄️",
)
