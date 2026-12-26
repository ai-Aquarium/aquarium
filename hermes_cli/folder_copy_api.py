"""Internal route: import a file from a browser folder's local copy.

The Folder Bridge tab can keep a **local copy** of a browser folder on this
server (``app-mcp/app_mcp/localcopy.py``); while the tab is closed app-mcp
serves the agent from that copy. app-mcp runs as ``hermes`` without the
Storage key, so a copy import comes here, like network folder imports do
(``vpn_api.internal_import_file``): same bearer token, same loopback-only check,
same result shape.

Copies live under ``folder_bridge.local_copy_root`` in config.yaml, else
app-mcp's state folder ``/var/lib/app-mcp/folder-copies``, else
``$HERMES_HOME/app-mcp/folder-copies``. The import is only ever approved
(the user approves each file in chat), because "trusted for import" is a
browser-session setting that ends with the tab.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from hermes_cli import vpn, vpn_folders
from hermes_cli.vpn_api import _json_body, _require_app_mcp

internal_router = APIRouter(prefix="/api/internal/folder-copies")
INTERNAL_ROUTES = ("/api/internal/folder-copies/import",)
STATE_ROOT = Path("/var/lib/app-mcp/folder-copies")
_ID_RE = re.compile(r"^f[a-z0-9]{1,40}$")


def copy_root() -> Path:
    try:
        from hermes_cli.config import load_config_readonly

        configured = ((load_config_readonly() or {}).get("folder_bridge") or {}).get("local_copy_root")
    except Exception:
        configured = None
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    if STATE_ROOT.is_dir():
        return STATE_ROOT
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home()) / "app-mcp" / "folder-copies"


def copy_files_dir(user: Any, folder_id: Any, root: Path | None = None) -> str:
    """The ``files`` folder of *user*'s copy of *folder_id* (same layout as
    ``app_mcp.localcopy``)."""
    if not isinstance(user, str) or not user:
        raise vpn.VpnError("user is required")
    if not isinstance(folder_id, str) or not _ID_RE.fullmatch(folder_id):
        raise vpn.VpnNotFound("Unknown folder.")
    key = hashlib.sha256(user.encode("utf-8")).hexdigest()[:32]
    files = (root or copy_root()) / key / folder_id / "files"
    if not files.is_dir():
        raise vpn.VpnNotFound("This folder has no local copy.")
    return os.fspath(files)


async def import_from_copy(body: dict, *, root: Path | None = None, storage: Any = None,
                           registry: Any = None) -> dict:
    if body.get("approved") is False:
        return {"ok": False, "needsApproval": True,
                "detail": "Imports from a local copy need the user's approval in chat."}
    user = body.get("user")
    folder_id = body.get("folderId")
    files = copy_files_dir(user, folder_id, root)
    principal = await vpn_folders._principal_for(user)
    label = str(body.get("label") or folder_id)
    result = await vpn_folders.store_file(principal, files, body.get("path"), label=label,
                                          storage=storage, registry=registry)
    if result.get("ok"):
        try:
            from hermes_cli import folder_links

            folder_links.schedule_path_changed(
                principal.user_id,
                source_kind="browser",
                source_id=str(folder_id),
            )
        except Exception:  # noqa: BLE001
            pass
        result = {"ok": True, "folderId": folder_id, **{k: v for k, v in result.items() if k != "ok"}}
    return result


def install_internal_auth() -> None:
    """Opt the route into the dashboard token-auth seam (the app-mcp token
    provider itself is registered by ``vpn_api.install_internal_auth``)."""
    from hermes_cli.dashboard_auth.token_auth import register_token_route

    for path in INTERNAL_ROUTES:
        register_token_route(path)


@internal_router.post("/import")
async def internal_import_from_copy(request: Request):
    _require_app_mcp(request)
    body = await _json_body(request)
    try:
        return await import_from_copy(body)
    except vpn.VpnNotFound as exc:
        raise HTTPException(404, str(exc))
    except vpn.VpnError as exc:
        return {"ok": False, "detail": str(exc)}
