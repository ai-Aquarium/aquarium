"""``/api/memory/folder-links``: link folders to a project or your memory (FG-40 F3).

Thin HTTP layer over :mod:`hermes_cli.folder_links`; every rule (who may link
what, where documents land) lives there. A caller sees and manages their own
links; instance admins see every link.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request

from hermes_cli import folder_links

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memory/folder-links")


async def _principal(request: Request):
    from hermes_cli.web_server import _comms_resolve_principal

    return await _comms_resolve_principal(request)


async def _rag():
    rag, _principals = folder_links._default_stores()
    await rag.initialize()
    return rag


def _fail(exc: folder_links.FolderLinkError) -> HTTPException:
    status = 404 if str(exc).startswith("No such") else 422
    return HTTPException(status_code=status, detail=str(exc))


@router.get("")
async def get_links(request: Request, project: str = ""):
    """The caller's links: ``project=<id>`` for one project, ``personal`` for own memory."""
    principal = await _principal(request)
    links = await folder_links.list_links(await _rag(), principal, every_owner=True)
    if project == "personal":
        links = [link for link in links if link.project_id is None and link.owner_user_id == principal.user_id]
    elif project:
        links = [link for link in links if link.project_id == project]
    return {"links": [link.to_dict() for link in links]}


def _browser_copies(user_id: str) -> List[Dict[str, str]]:
    from hermes_cli import folder_copy_api

    base = Path(folder_copy_api.copy_root()) / hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]
    out = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return []
    for entry in entries:
        try:
            meta = json.loads((entry / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and (entry / "files").is_dir():
            out.append({"id": entry.name, "label": str(meta.get("label") or entry.name)})
    return out


@router.get("/sources")
async def get_sources(request: Request):
    """Folders the caller could link: network, own browser copies, workspace."""
    principal = await _principal(request)
    network: List[Dict[str, str]] = []
    try:
        from hermes_cli import vpn_folders

        for cred in await vpn_folders.readable_folders(principal):
            network.append({
                "id": vpn_folders.folder_id(vpn_folders.folder_slug_for(cred)),
                "label": cred.name,
            })
    except Exception:  # noqa: BLE001 - no VPN on this box
        logger.debug("folder sources: network folders unavailable", exc_info=True)
    browser = await asyncio.to_thread(_browser_copies, principal.user_id)
    from hermes_cli.browse_api import workspace_root

    try:
        drive = await folder_links.drive_accounts(principal)
    except Exception:  # noqa: BLE001 - no Google accounts on this box
        logger.debug("folder sources: Drive accounts unavailable", exc_info=True)
        drive = []
    return {
        "network": network,
        "browser": browser,
        "drive": drive,
        "onedrive": folder_links.onedrive_available(principal),
        "workspace": str(workspace_root(principal.user_id)),
    }


@router.post("")
async def post_link(request: Request):
    principal = await _principal(request)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Send source_kind and source_id.")
    patterns = body.get("skip_patterns") or []
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise HTTPException(status_code=422, detail="skip_patterns must be a list of text.")
    try:
        link = await folder_links.create_link(
            await _rag(),
            principal,
            source_kind=str(body.get("source_kind") or ""),
            source_id=str(body.get("source_id") or ""),
            project_ref=str(body["project"]) if body.get("project") else None,
            skip_patterns=patterns,
            interval_hours=int(body.get("interval_hours") or folder_links.DEFAULT_INTERVAL_HOURS),
        )
    except folder_links.FolderLinkError as exc:
        raise _fail(exc) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="interval_hours must be a number.") from exc
    return link.to_dict()


@router.delete("/{link_id}")
async def delete_link(request: Request, link_id: str):
    principal = await _principal(request)
    try:
        link = await folder_links.unlink(await _rag(), principal, link_id)
    except folder_links.FolderLinkError as exc:
        raise _fail(exc) from exc
    return {"id": link.id, "unlinked": True}


_running: Dict[str, "asyncio.Task[Any]"] = {}


@router.post("/{link_id}/sync")
async def post_sync(request: Request, link_id: str):
    """"Sync now": start a pass in the background; the list shows its result."""
    principal = await _principal(request)
    rag = await _rag()
    try:
        link = await folder_links.request_sync(rag, principal, link_id)
    except folder_links.FolderLinkError as exc:
        raise _fail(exc) from exc
    if link.id not in _running or _running[link.id].done():
        _running[link.id] = asyncio.create_task(_sync_as_linker(rag, link))
    return {"id": link.id, "syncing": True}


async def _sync_as_linker(rag, link) -> Optional[dict]:
    try:
        _rag_unused, principals = folder_links._default_stores()
        owner = await principals.get(link.owner_user_id)
        if owner is None:
            return None
        return await folder_links.sync_link(rag, owner, link)
    except Exception:  # noqa: BLE001
        logger.exception("folder link %s: sync now failed", link.id)
        return None
