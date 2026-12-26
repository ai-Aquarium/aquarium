"""``/api/app-clones*`` routes for agent-home (Phase 1 REA web-app cloning).

Provides:
* ``GET  /api/app-clones`` — list clones (owner/admin sees all; members see own)
* ``GET  /api/app-clones/{clone_id}`` — get clone status, artifacts, queue position
* ``POST /api/app-clones/{clone_id}/approve`` — owner/admin approval gate
* ``POST /api/app-clones/{clone_id}/decline`` — owner/admin decline gate

Raw Evidence files are NEVER served through this API.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from hermes_cli.app_clone_safety import get_clone_config
from hermes_cli.app_clone_store import AppCloneRecord, AppCloneStore, EvidenceStore

router = APIRouter(prefix="/api/app-clones", tags=["app-clones"])


class DeclineCloneRequest(BaseModel):
    reason: Optional[str] = None


async def _principal(request: Request):
    from hermes_cli import web_server as ws

    return await ws._comms_resolve_principal(request)


def _principal_identity(principal: Any) -> tuple[str, str]:
    user_id = str(getattr(principal, "user_id", None) or getattr(principal, "id", None) or "unknown")
    role = str(getattr(principal, "role", None) or "member").lower()
    return user_id, role


def _queue_info_for_clones() -> Dict[str, Dict[str, Any]]:
    """Map ``clone_id`` -> ``{state, position, unit_id}`` from the shared ``web-capture`` queue."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from hermes_cli import work_queue

        snap = work_queue.snapshot()
        resources = snap.get("resources") or {}
        wc = resources.get("web-capture") or {}
        for item in wc.get("running") or []:
            ref = item.get("ref") or {}
            cid = ref.get("clone_id")
            if cid:
                out[str(cid)] = {
                    "state": "running",
                    "position": 0,
                    "unit_id": item.get("id"),
                }
        for idx, item in enumerate(wc.get("waiting") or [], start=1):
            ref = item.get("ref") or {}
            cid = ref.get("clone_id")
            if cid and str(cid) not in out:
                out[str(cid)] = {
                    "state": "waiting",
                    "position": item.get("position") or idx,
                    "unit_id": item.get("id"),
                }
    except Exception:
        pass
    return out


def _serialize_clone(
    record: AppCloneRecord,
    *,
    queue_map: Dict[str, Dict[str, Any]],
    ev_store: Optional[EvidenceStore] = None,
) -> Dict[str, Any]:
    data = record.to_dict()
    q = queue_map.get(record.id)
    data["queue_state"] = q["state"] if q else None
    data["queue_position"] = q["position"] if q else None
    if ev_store is not None:
        data["artifacts"] = {
            "derived": ev_store.list_artifacts(record.id, "derived"),
            "spec": ev_store.list_artifacts(record.id, "spec"),
            "compare": ev_store.list_artifacts(record.id, "compare"),
        }
    return data


def _can_view(record: AppCloneRecord, user_id: str, role: str) -> bool:
    return role in ("owner", "admin") or record.requester == user_id


def _get_store() -> AppCloneStore:
    return AppCloneStore()


def _get_evidence_store() -> EvidenceStore:
    return EvidenceStore()


@router.get("")
async def list_clones(
    request: Request,
    project: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> Dict[str, Any]:
    principal = await _principal(request)
    user_id, role = _principal_identity(principal)
    store = _get_store()
    requester_filter = None if role in ("owner", "admin") else user_id
    records = store.list(project=project, requester=requester_filter, status=status, limit=limit)
    queue_map = _queue_info_for_clones()
    cfg = get_clone_config()
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "clones": [_serialize_clone(r, queue_map=queue_map) for r in records],
    }


@router.get("/{clone_id}")
async def get_clone(request: Request, clone_id: str) -> Dict[str, Any]:
    principal = await _principal(request)
    user_id, role = _principal_identity(principal)
    store = _get_store()
    record = store.get(clone_id)
    if record is None or not _can_view(record, user_id, role):
        raise HTTPException(status_code=404, detail="Clone not found")
    queue_map = _queue_info_for_clones()
    return _serialize_clone(record, queue_map=queue_map, ev_store=_get_evidence_store())


@router.post("/{clone_id}/approve")
async def approve_clone(request: Request, clone_id: str) -> Dict[str, Any]:
    principal = await _principal(request)
    user_id, role = _principal_identity(principal)
    store = _get_store()
    try:
        record = store.approve(clone_id, confirmed_by=user_id, role=role)
    except KeyError:
        raise HTTPException(status_code=404, detail="Clone not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    queue_map = _queue_info_for_clones()
    return _serialize_clone(record, queue_map=queue_map, ev_store=_get_evidence_store())


@router.post("/{clone_id}/decline")
async def decline_clone(
    request: Request,
    clone_id: str,
    body: Optional[DeclineCloneRequest] = None,
) -> Dict[str, Any]:
    principal = await _principal(request)
    user_id, role = _principal_identity(principal)
    store = _get_store()
    reason = body.reason if body else None
    try:
        record = store.decline(clone_id, confirmed_by=user_id, role=role, reason=reason)
    except KeyError:
        raise HTTPException(status_code=404, detail="Clone not found")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    queue_map = _queue_info_for_clones()
    return _serialize_clone(record, queue_map=queue_map, ev_store=_get_evidence_store())
