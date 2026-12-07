"""HTTP surface for the data dictionary (plan 2026-11-14-001, Phase 2).

Every route resolves the signed-in principal and their access to the source
server-side (:func:`hermes_cli.data_dictionary.resolve_access`). No access
gives 404, the same as a missing source; too little gives 403.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request

from hermes_cli import data_dictionary as dd
from hermes_cli import dictionary_eval as dev
from hermes_cli import dictionary_improve as di
from hermes_cli import site_sources as ss

router = APIRouter(prefix="/api/data")

NOT_FOUND = "No such data source."
TOO_LOW = {
    "propose": "You can read this dictionary but not suggest changes.",
    "manage": "Only the source's owner or an admin can do this.",
}


async def _caller(request: Request):
    from hermes_cli.credentials_api import _principal

    return await _principal(request, allow_as=False)


def _fail(exc: ss.SiteError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


async def _body(request: Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "body must be JSON") from None
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be an object")
    return body


async def _source_for(request: Request, source_id: str, need: str = "read") -> Tuple[Any, Any, str]:
    principal = await _caller(request)
    try:
        source = await dd.get_source(source_id)
        if source is None or source.profile != ss.current_profile():
            raise HTTPException(404, NOT_FOUND)
        access = await dd.resolve_access(source, principal)
    except ss.SiteError as exc:
        raise _fail(exc) from exc
    if access is None:
        raise HTTPException(404, NOT_FOUND)
    if not dd.allows(access, need):
        raise HTTPException(403, TOO_LOW[need])
    return principal, source, access


async def _run(coro):
    try:
        return await coro
    except ss.SiteError as exc:
        raise _fail(exc) from exc


def _improve_flags(item: Dict[str, Any], principal: Any) -> Dict[str, Any]:
    item["can_improve"] = di.can_improve(item.get("access"), principal, item.get("kind"))
    item["sees_admin_queries"] = item.get("kind") == "app" and ss._is_profile_admin(principal)
    item["improving"] = item["can_improve"] and di.is_running(item["id"])
    return item


@router.get("/sources")
async def list_sources(request: Request):
    principal = await _caller(request)
    sources = await _run(dd.list_sources(principal, ss.current_profile()))
    return {"sources": [_improve_flags(s, principal) for s in sources]}


@router.get("/sources/{source_id}")
async def get_source(source_id: str, request: Request):
    principal, source, access = await _source_for(request, source_id)
    found = await _run(dd.dictionary(source, draft=dd.sees_draft(source, access)))
    return {"source": _improve_flags(source.view(access), principal), **found}


@router.get("/sources/{source_id}/versions")
async def list_versions(source_id: str, request: Request):
    _p, source, access = await _source_for(request, source_id)
    versions = await _run(dd.list_versions(source))
    if not dd.sees_draft(source, access):
        versions = [v for v in versions if v["status"] not in ("draft", "rejected")]
    return {"versions": versions}


@router.get("/sources/{source_id}/versions/{version}")
async def get_version(source_id: str, version: int, request: Request):
    _p, source, access = await _source_for(request, source_id)
    found = await _run(dd.get_version(source, version))
    if found["status"] in ("draft", "rejected") and not dd.sees_draft(source, access):
        raise HTTPException(404, f"no dictionary version {version}")
    return found


@router.post("/sources/{source_id}/draft")
async def propose(source_id: str, request: Request):
    principal, source, access = await _source_for(request, source_id, "propose")
    body = await _body(request)
    origin = str(body.get("origin") or "edit")
    if origin in ("design", "restore", "query_history"):
        raise HTTPException(400, "origin must be edit, chat, feedback, study or schema_check")
    return await _run(dd.propose(
        source,
        tables=body.get("tables"),
        remove=body.get("remove") or [],
        glossary=body.get("glossary"),
        origin=origin,
        note=str(body.get("note") or ""),
        by=principal.user_id,
        blind=not dd.sees_draft(source, access),
    ))


@router.post("/sources/{source_id}/feedback")
async def feedback(source_id: str, request: Request):
    """"Was this right?" → Yes: the answer's question and SQL become a suggested example."""
    principal, source, access = await _source_for(request, source_id, "propose")
    body = await _body(request)
    return await _run(dd.add_example(
        source,
        table=str(body.get("table") or ""),
        question=str(body.get("question") or ""),
        sql=str(body.get("sql") or ""),
        by=principal.user_id,
        blind=not dd.sees_draft(source, access),
    ))


@router.post("/sources/{source_id}/draft/approve")
async def approve(source_id: str, request: Request):
    principal, source, _a = await _source_for(request, source_id, "manage")
    body = await _body(request)
    if not isinstance(body.get("version"), int):
        raise HTTPException(400, "Give the draft's version.")
    reject = body.get("reject") or []
    if not isinstance(reject, list):
        raise HTTPException(400, "reject must be a list of table names")
    revision = body.get("revision")
    if revision is not None and not isinstance(revision, str):
        raise HTTPException(400, "revision must be the draft's revision string")
    return await _run(dd.approve(source, body["version"], reject=reject, by=principal.user_id, revision=revision))


@router.delete("/sources/{source_id}/draft")
async def discard(source_id: str, request: Request):
    principal, source, _a = await _source_for(request, source_id, "manage")
    return {"discarded": await _run(dd.discard(source, by=principal.user_id))}


@router.post("/sources/{source_id}/versions/{version}/restore")
async def restore(source_id: str, version: int, request: Request):
    principal, source, _a = await _source_for(request, source_id, "manage")
    return await _run(dd.restore(source, version, by=principal.user_id))


@router.get("/sources/{source_id}/grants")
async def list_grants(source_id: str, request: Request):
    _p, source, _a = await _source_for(request, source_id, "manage")
    return {"owner_user_id": source.owner_user_id, "grants": await _run(dd.list_grants(source.id))}


@router.post("/sources/{source_id}/grants")
async def put_grant(source_id: str, request: Request):
    principal, source, _a = await _source_for(request, source_id, "manage")
    body = await _body(request)
    user_id = str(body.get("user_id") or "").strip()
    if source.kind != "app" and source.owner_user_id and user_id == source.owner_user_id:
        raise HTTPException(400, "The source's owner already has full access.")
    grant = await _run(dd.put_grant(source.id, user_id, str(body.get("grant") or "read"), by=principal.user_id))
    return {"grant": grant}


@router.delete("/sources/{source_id}/grants")
async def revoke_grant(source_id: str, request: Request):
    _p, source, _a = await _source_for(request, source_id, "manage")
    user_id = (request.query_params.get("user_id") or "").strip()
    if not user_id:
        raise HTTPException(400, "Give user_id.")
    return {"revoked": await _run(dd.revoke_grant(source.id, user_id))}


async def _is_admin(user_id: str) -> bool:
    from hermes_cli.access import PrincipalStore
    from hermes_cli.web_server import _comms_app_store

    person = await PrincipalStore(_comms_app_store()).get(user_id)
    return bool(person and person.active and ss._is_profile_admin(person))


@router.put("/sources/{source_id}/assignee")
async def put_assignee(source_id: str, request: Request):
    """Who gets this source's Needs you cards; empty sends them to every owner and admin."""
    principal, source, _a = await _source_for(request, source_id, "manage")
    if not ss._is_profile_admin(principal):
        raise HTTPException(403, "Only an owner or admin can assign a data source.")
    user_id = str((await _body(request)).get("user_id") or "").strip()
    if user_id and not await _is_admin(user_id):
        raise HTTPException(400, "Only an owner or admin can be assigned.")
    return {"owner_user_id": await _run(dd.assign(source, user_id))}


# -- admin queries: owner/admin reads of Aquarium's raw tables -----------------------------

ADMIN_ONLY = "Only the box owner or an admin can see admin queries."


def _chats(queries: Any, principal: Any, profile: str) -> Dict[str, Tuple[str, Optional[str]]]:
    """``session_id -> (chat to open, title)`` for the chats *principal* may open.

    Chats are private to whoever started them (only the owner sees every one),
    so another person's chat is left out. A chat compressed into a newer one
    opens at its latest part; an archived or missing chat is left out.
    Best effort: an unreadable session store drops every link.
    """
    from hermes_cli.web_server import _chat_scope_for, _open_session_db_for_profile

    scope = _chat_scope_for(principal)
    wanted = {q["session_id"] for q in queries if q["session_id"] and (scope is None or q["user_id"] == scope)}
    if not wanted:
        return {}
    try:
        db = _open_session_db_for_profile(None if profile == ss.current_profile() else profile)
    except Exception:
        return {}
    out: Dict[str, Tuple[str, Optional[str]]] = {}
    try:
        for sid in wanted:
            tip = db.get_compression_tip(sid) or sid
            row = db.get_session(tip)
            if not row or row.get("archived") or row.get("source") == "project_chat":
                continue
            if scope is not None and row.get("user_id") not in (None, "", scope):
                continue
            out[sid] = (tip, row.get("title") or db.get_session_title(sid))
    except Exception:
        return {}
    finally:
        db.close()
    return out


@router.get("/sources/{source_id}/admin-queries")
async def list_admin_queries(source_id: str, request: Request, outcome: str = "", offset: int = 0, limit: int = 20):
    """Every ``site_db.admin_query`` request on this box's Aquarium data, newest first."""
    principal, source, _a = await _source_for(request, source_id)
    if source.kind != "app":
        raise HTTPException(404, NOT_FOUND)
    if not ss._is_profile_admin(principal):
        raise HTTPException(403, ADMIN_ONLY)
    page = await _run(dd.admin_queries(source.profile, outcome=outcome, offset=offset, limit=limit))
    chats = _chats(page["queries"], principal, source.profile)
    for q in page["queries"]:
        q["chat_id"], q["chat_title"] = chats.get(q["session_id"], (None, None))
    return page


# -- live structure (engine adapters, plan Phase 7) ---------------------------------------


@router.get("/sources/{source_id}/tables")
async def source_tables(source_id: str, request: Request, q: str = ""):
    from hermes_cli import data_engines as de

    principal, source, access = await _source_for(request, source_id)
    adapter = await _run(de.adapter_for(source, principal, agent=False))
    return {"source": source.view(access), "tables": await _run(adapter.list_tables(q or None))}


@router.get("/sources/{source_id}/tables/{table}")
async def source_table(source_id: str, table: str, request: Request):
    from hermes_cli import data_engines as de

    principal, source, access = await _source_for(request, source_id)
    adapter = await _run(de.adapter_for(source, principal, agent=False))
    return {"source": source.view(access), "table": await _run(adapter.describe_table(table))}


@router.get("/sources/{source_id}/study-schemas")
async def study_schemas(source_id: str, request: Request):
    """The schemas a first study covers, and every schema the source has."""
    from hermes_cli import data_engines as de

    principal, source, access = await _source_for(request, source_id)
    adapter = await _run(de.adapter_for(source, principal, agent=False))
    tables = await _run(adapter.list_tables())
    available = sorted({t["schema"] for t in tables if t.get("schema")})
    return {"source": source.view(access), "chosen": source.study_schemas or [],
            "available": available}


@router.put("/sources/{source_id}/study-schemas")
async def put_study_schemas(source_id: str, request: Request):
    _p, source, access = await _source_for(request, source_id, "manage")
    body = await _body(request)
    chosen = await _run(dd.set_study_schemas(source, body.get("schemas")))
    return {"source": source.view(access), "chosen": chosen}


@router.post("/sources/{source_id}/check")
async def check_schema(source_id: str, request: Request):
    _principal, source, access = await _source_for(request, source_id, "manage")
    drift = await _run(dd.check_source(source))
    fresh = await _run(dd.get_source(source.id))
    return {"source": (fresh or source).view(access), "schema_drift": drift}


# -- Improve dictionary: the tools by hand, review first -------------------------------


async def _improver(request: Request, source_id: str) -> Tuple[Any, Any, str]:
    principal, source, access = await _source_for(request, source_id)
    if not di.can_improve(access, principal, source.kind):
        raise HTTPException(403, di.NOT_ALLOWED_APP if source.kind == "app" else di.NOT_ALLOWED)
    return principal, source, access


def _run_view(source_id: str) -> Any:
    run = di.current(source_id)
    return run.view() if run else None


@router.get("/sources/{source_id}/improve")
async def improve_state(source_id: str, request: Request):
    """The latest run (or none) and whether each tool has anything to work on."""
    _p, source, access = await _improver(request, source_id)
    tools = await _run(di.availability(source))
    return {"source": source.view(access), "run": _run_view(source.id), "tools": tools}


@router.post("/sources/{source_id}/improve", status_code=202)
async def improve_start(source_id: str, request: Request):
    principal, source, access = await _improver(request, source_id)
    body = await _body(request)
    tools = await _run(di.availability(source))
    try:
        run = di.start(source, principal, body.get("tools"), schemas=body.get("schemas"), available=tools)
    except ss.SiteError as exc:
        raise _fail(exc) from exc
    return {"source": source.view(access), "run": run.view(), "tools": tools}


@router.delete("/sources/{source_id}/improve")
async def improve_stop(source_id: str, request: Request):
    _p, source, _a = await _improver(request, source_id)
    run = di.stop(source.id)
    return {"run": run.view() if run else None}


@router.get("/sources/{source_id}/eval-questions")
async def list_eval_questions(source_id: str, request: Request):
    _p, source, _a = await _improver(request, source_id)
    rows = await _run(dev.eval_questions(source))
    return {"questions": [dev._question_view(r) for r in rows]}


@router.post("/sources/{source_id}/eval-questions", status_code=201)
async def add_eval_question(source_id: str, request: Request):
    _p, source, _a = await _improver(request, source_id)
    body = await _body(request)
    return {"question": await _run(dev.add_eval_question(source, body.get("question"), body.get("expected")))}


@router.put("/sources/{source_id}/eval-questions/{question_id}")
async def update_eval_question(source_id: str, question_id: str, request: Request):
    _p, source, _a = await _improver(request, source_id)
    body = await _body(request)
    return {"question": await _run(dev.update_eval_question(
        source, question_id, body.get("question"), body.get("expected")))}


@router.delete("/sources/{source_id}/eval-questions/{question_id}")
async def delete_eval_question(source_id: str, question_id: str, request: Request):
    _p, source, _a = await _improver(request, source_id)
    if not await _run(dev.delete_eval_question(source, question_id)):
        raise HTTPException(404, "No such test question.")
    return {"deleted": True}
