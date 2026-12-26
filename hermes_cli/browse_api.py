"""Files → Browse in agent-home: read-only, one folder level at a time.

Two server-side kinds of place, each limited to what the caller may already
reach:

* ``net-…`` — network folders the caller added or that are shared with them
  (``vpn_folders.readable_folders``), mounted read-only through their VPN.
  Local copy first, like the agent's folder tools: once a folder's local
  copy has finished a sync (``copy.available``), Browse reads the copy under
  ``/opt/data/vpn-copies`` without touching the VPN; ``source=live`` reads
  the share instead. A copy whose first sync hasn't finished is never used.
* ``workspace`` — the caller's own ``$HERMES_HOME/workspaces/<person>`` folder,
  where the agent writes files for them.

The third kind on that page, folders on the person's own computer, never
reaches the server: the browser lists them itself (Folder Bridge handles).

Listing never walks a tree (one ``scandir`` per request, bounded by
``LIST_TIMEOUT``), every path is opened component by component without
following symlinks, and nothing here writes to a place.
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, NamedTuple, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from hermes_cli import vpn, vpn_folders

router = APIRouter(prefix="/api/browse")

WORKSPACE = "workspace"
#: ``source`` query values: ``auto`` = the local copy when one is usable,
#: else the live share; ``live`` / ``copy`` force one side.
AUTO, LIVE, COPY = "auto", "live", "copy"
SOURCES = (AUTO, LIVE, COPY)
#: A slow SMB share can take 10–15 s for one big folder; past this the page
#: says so instead of spinning.
LIST_TIMEOUT = 30.0
MAX_ENTRIES = 5000


async def _principal(request: Request):
    from hermes_cli.credentials_api import _principal as resolve

    return await resolve(request, allow_as=False)


def workspace_root(user_id: str) -> Path:
    from hermes_constants import get_hermes_home
    from tools.access_policy import _folder_name

    root = Path(get_hermes_home()) / "workspaces" / _folder_name(str(user_id))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _split(path: Any) -> List[str]:
    if path in (None, ""):
        return []
    return vpn_folders.split_rel(path)


def open_dir_inside(root: str, path: Any) -> int:
    """Open a directory under ``root`` without following any symlink."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    dfd = os.open(root, flags)
    for part in _split(path):
        try:
            nfd = os.open(part, flags, dir_fd=dfd)
        except OSError as exc:
            os.close(dfd)
            raise vpn.VpnError(f"Not a folder: {path} ({exc.strerror})") from None
        os.close(dfd)
        dfd = nfd
    return dfd


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def list_dir(root: str, path: Any) -> Dict[str, Any]:
    """One folder's immediate entries: folders first, then files, by name."""
    parts = _split(path)
    fd = open_dir_inside(root, path)
    entries: List[Dict[str, Any]] = []
    truncated = False
    try:
        with os.scandir(fd) as it:
            for entry in it:
                if len(entries) >= MAX_ENTRIES:
                    truncated = True
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    kind, size = "directory", None
                elif stat.S_ISREG(st.st_mode):
                    kind, size = "file", st.st_size
                else:
                    continue
                entries.append({
                    "name": entry.name,
                    "path": "/".join(parts + [entry.name]),
                    "kind": kind,
                    "size": size,
                    "modified_at": _iso(st.st_mtime),
                })
    finally:
        os.close(fd)
    entries.sort(key=lambda e: (e["kind"] != "directory", e["name"].lower()))
    return {"path": "/".join(parts), "entries": entries, "truncated": truncated}


def copy_summary(copy: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the page shows about a folder's local copy (never its path)."""
    if not copy:
        return None
    return {
        "available": bool(copy.get("available")),
        "state": copy.get("state"),
        "synced_at": copy.get("synced_at") if copy.get("available") else None,
        "progress": copy.get("progress"),
    }


def _network_place(view: Dict[str, Any], cred: Any, me: str) -> Dict[str, Any]:
    return {
        "id": view["id"],
        "kind": "network",
        "name": view["name"],
        "vpn": view["vpn"],
        "shared": cred.owner_user_id != me,
        "trusted_for_import": view["trusted_for_import"],
        "mounted": view["status"]["mounted"],
        "error": view["status"]["error"],
        "copy": copy_summary(view.get("copy")),
    }


async def places(principal: Any) -> List[Dict[str, Any]]:
    me = getattr(principal, "user_id", None)
    out = []
    for cred in await vpn_folders.readable_folders(principal):
        out.append(_network_place(await vpn_folders.view_of(cred), cred, me))
    out.append({"id": WORKSPACE, "kind": "workspace", "name": "Workspace"})
    return out


class Resolved(NamedTuple):
    root: str
    label: str
    #: ``workspace``, ``live`` (the mounted share) or ``copy`` (its local copy).
    source: str
    #: :func:`copy_summary` of a network folder's local copy, else None.
    copy: Optional[Dict[str, Any]] = None

    def meta(self) -> Dict[str, Any]:
        return {"source": self.source, "copy": self.copy}


async def resolve_place(principal: Any, place: Any, source: Any = AUTO) -> Resolved:
    """Where ``place`` is read from. A network folder reads its local copy
    when it has finished a sync (or ``source=copy``), else the live share,
    which is mounted first if it isn't yet."""
    if source not in SOURCES:
        raise HTTPException(400, "source must be auto, live or copy")
    if place == WORKSPACE:
        return Resolved(str(workspace_root(principal.user_id)), "Workspace", WORKSPACE)
    for cred in await vpn_folders.readable_folders(principal):
        slug = vpn_folders.folder_slug_for(cred)
        if vpn_folders.folder_id(slug) != place:
            continue
        copy = await vpn_folders.copy_of(cred)
        summary = copy_summary(copy)
        usable = bool(copy and copy.get("available")) and os.path.isdir(
            vpn_folders.copy_path(slug)
        )
        if source == COPY and not usable:
            raise HTTPException(
                409,
                "This folder's local copy is still being made"
                if copy and copy.get("state") == "syncing"
                else "This folder has no finished local copy",
            )
        if usable and source != LIVE:
            return Resolved(vpn_folders.copy_path(slug), cred.name, COPY, summary)
        view = await vpn_folders.ensure(cred)
        if not view["status"]["mounted"]:
            raise HTTPException(
                409, view["status"]["error"] or "The network folder is not mounted"
            )
        return Resolved(view["mount_path"], cred.name, LIVE, summary)
    raise HTTPException(404, "Unknown place")


async def _guard(coro) -> Any:
    try:
        return await coro
    except vpn.VpnNotFound as exc:
        raise HTTPException(404, str(exc))
    except vpn.VpnError as exc:
        raise HTTPException(400, str(exc))
    except PermissionError:
        raise HTTPException(403, "That folder is not readable")
    except FileNotFoundError:
        raise HTTPException(404, "Not found")


@router.get("/places")
async def list_places(request: Request):
    principal = await _principal(request)
    return {"places": await _guard(places(principal))}


@router.get("/list")
async def list_folder(request: Request, place: str, path: str = "", source: str = AUTO):
    principal = await _principal(request)
    where = await resolve_place(principal, place, source)
    try:
        listing = await asyncio.wait_for(
            _guard(asyncio.to_thread(list_dir, where.root, path)), LIST_TIMEOUT
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            504,
            f"The file server didn't list this folder within {LIST_TIMEOUT:g} s. "
            "Try again; a slow share often answers the second time.",
        )
    return {"place": place, **listing, **where.meta()}


async def _stream(fd: int) -> AsyncIterator[bytes]:
    offset = 0
    try:
        while True:
            chunk = await asyncio.to_thread(os.pread, fd, vpn_folders.CHUNK_BYTES, offset)
            if not chunk:
                return
            offset += len(chunk)
            yield chunk
    finally:
        os.close(fd)


@router.get("/file")
async def read_file(request: Request, place: str, path: str, source: str = AUTO):
    principal = await _principal(request)
    where = await resolve_place(principal, place, source)
    fd = await _guard(asyncio.to_thread(vpn_folders.open_inside, where.root, path))
    size = os.fstat(fd).st_size
    name = vpn_folders.split_rel(path)[-1]
    content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return StreamingResponse(
        _stream(fd),
        media_type=content_type,
        headers={
            "content-length": str(size),
            "cache-control": "private, no-store",
            "x-browse-source": where.source,
        },
    )


_MAX_WORKSPACE_EDIT_BYTES = 2 * 1024 * 1024
_EDITABLE_WORKSPACE_SUFFIXES = frozenset(
    {
        ".md",
        ".markdown",
        ".mdx",
        ".txt",
        ".text",
        ".json",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".ini",
        ".cfg",
        ".conf",
        ".log",
        ".rst",
        ".org",
    }
)


def _write_workspace_text(root: str, rel_path: str, data: bytes) -> str:
    """Atomically overwrite an existing regular file inside *root* without following symlinks."""
    parts = vpn_folders.split_rel(rel_path)
    if not parts:
        raise vpn.VpnError("path is required")
    parent_rel = "/".join(parts[:-1])
    name = parts[-1]
    dir_fd = open_dir_inside(root, parent_rel)
    try:
        # Ensure target is an existing regular file (no symlink traversal).
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode):
            raise vpn.VpnError("Only existing regular files can be edited inline.")
        tmp_name = f".{name}.aquarium-edit.{os.getpid()}.tmp"
        tmp_fd = os.open(
            tmp_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            st.st_mode & 0o777,
            dir_fd=dir_fd,
        )
        try:
            view = memoryview(data)
            written = 0
            while written < len(view):
                written += os.write(tmp_fd, view[written:])
            os.fsync(tmp_fd)
        except Exception:
            os.close(tmp_fd)
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        else:
            os.close(tmp_fd)
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    return str(Path(root).joinpath(*parts).resolve())


@router.put("/file")
async def write_workspace_file(request: Request):
    """Quick-edit an existing text/Markdown file inside the caller's own workspace."""
    principal = await _principal(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")
    place = body.get("place")
    if place != WORKSPACE:
        raise HTTPException(403, "Inline editing is only allowed for workspace files.")
    rel_path = body.get("path")
    text = body.get("text")
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise HTTPException(400, "path is required")
    if not isinstance(text, str):
        raise HTTPException(400, "text string is required")
    suffix = Path(rel_path).suffix.lower()
    if suffix not in _EDITABLE_WORKSPACE_SUFFIXES:
        raise HTTPException(415, "Only plain text, Markdown, JSON, or CSV files can be edited inline.")
    data = text.encode("utf-8")
    if len(data) > _MAX_WORKSPACE_EDIT_BYTES:
        raise HTTPException(413, f"File exceeds the {_MAX_WORKSPACE_EDIT_BYTES}-byte inline edit limit.")
    where = await resolve_place(principal, WORKSPACE, AUTO)
    abs_path = await _guard(asyncio.to_thread(_write_workspace_text, where.root, rel_path, data))
    try:
        from hermes_cli import folder_links

        folder_links.schedule_path_changed(principal.user_id, source_kind="box", path=abs_path)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "path": rel_path, "byte_size": len(data)}


@router.post("/save")
async def save_file(request: Request):
    """Copy one file into the caller's own Files (Storage + ``file_assets``).

    Pressing the button is the person's approval, so a network folder's
    "trusted for import" flag (which gates the *agent*) does not apply here.
    """
    principal = await _principal(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "body must be a JSON object")
    where = await resolve_place(principal, body.get("place"), body.get("source") or AUTO)
    result = await _guard(
        vpn_folders.store_file(principal, where.root, body.get("path"), label=where.label)
    )
    if result.get("ok") and where.source == COPY and where.copy:
        result["copyAsOf"] = where.copy["synced_at"]
    return result

