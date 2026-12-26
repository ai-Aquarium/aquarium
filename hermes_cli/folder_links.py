"""Folder links: a folder kept in memory, for a project or the linker (FG-40).

A *folder link* joins one folder the linker can read to either one project or
the linker's own memory. Each pass walks the folder, ingests new and changed
files as RAG documents (``source_kind='folder'``, ``source_ref='<link>:<path or cloud item id>'``),
and marks documents whose file has gone with ``source_removed_at`` instead of
deleting them. A file that comes back clears its mark.

Folder kinds (``source_kind`` of the link), one :func:`resolve_root` branch each:

* ``network`` — a VPN network folder (``net-<slug>``). Read from its finished
  local copy, else from the live share when it is already mounted; a pass never
  connects a VPN. Its version is the copy's ``synced_at``, so a pass follows
  each copy sync (scheduled or "Sync now").
* ``box`` — a folder on this box inside the linker's workspace or, for a
  project link, inside one of the project's folders. It has no sync of its own,
  so the link's ``interval_hours`` paces it.

* ``browser`` — a Folder Bridge folder on the linker's own computer (``f…``),
  read only from its local copy on this box, and never while that copy is
  syncing. Its version is the copy's ``lastSyncAt``. Only the person whose
  browser made the copy can link it.

Design doc: ``docs/design/master-plan/feature-groups/FG-40-folder-sources.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import json
import logging
import os
import re
import stat
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

LINKS_TABLE = "rag_folder_links"
SOURCE_KIND = "folder"
KINDS = ("network", "box", "browser", "drive", "onedrive")
DEFAULT_INTERVAL_HOURS = 24
DEFAULT_PASS_LIMIT = 200
#: PDF/DOCX are extracted in memory; past this a file is counted as skipped.
MAX_FILE_BYTES = 25 * 1024 * 1024
TICK_SECONDS = 300.0
DEFAULT_DEBOUNCE_SECONDS = 1.5
#: Always skipped, whatever the link's own patterns say.
ALWAYS_SKIP = (".*", "~$*", "Thumbs.db", "desktop.ini")

_WAKE_EVENT: Optional[asyncio.Event] = None
_WAKE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BACKGROUND_NOTIFY_TASKS: set["asyncio.Task[Any]"] = set()


def wake_sync_loop() -> bool:
    """Wake :func:`sync_loop` immediately so due/requested links re-index without waiting for TICK_SECONDS."""
    event = _WAKE_EVENT
    loop = _WAKE_LOOP
    if event is None or loop is None or loop.is_closed():
        return False
    try:
        loop.call_soon_threadsafe(event.set)
        return True
    except RuntimeError:
        return False


def _path_matches_box_link(link_source_id: str, changed_path: str) -> bool:
    """Return True if *changed_path* is inside (or equal to) *link_source_id*."""
    try:
        root = Path(link_source_id).resolve()
        target = Path(changed_path).resolve()
        return target == root or target.is_relative_to(root)
    except (OSError, ValueError):
        return False


async def notify_path_changed(
    owner_user_id: str,
    *,
    source_kind: Optional[str] = None,
    source_id: Optional[str] = None,
    path: Optional[str] = None,
    rag: Any = None,
) -> int:
    """Mark matching active folder links for immediate incremental re-index and wake :func:`sync_loop`.

    Returns the number of folder links queued for re-indexing.
    """
    if not owner_user_id and not path:
        return 0
    if rag is None:
        rag, _principals = _default_stores()
        await rag.initialize()
    async with _conn(rag) as conn:
        rows = await conn.fetch(
            f"SELECT {_COLUMNS} FROM {LINKS_TABLE} WHERE unlinked_at IS NULL"
        )
        matched_ids: List[str] = []
        for row in rows:
            link = FolderLink.from_row(row)
            if source_kind and link.source_kind != source_kind:
                continue
            if source_id and link.source_id == source_id and (
                not owner_user_id or link.owner_user_id == owner_user_id
            ):
                matched_ids.append(link.id)
                continue
            if path and link.source_kind == "box" and _path_matches_box_link(link.source_id, path):
                matched_ids.append(link.id)
                continue
        if matched_ids:
            await conn.execute(
                f"UPDATE {LINKS_TABLE} SET sync_requested_at = NOW() WHERE id = ANY($1::uuid[])",
                matched_ids,
            )
    if matched_ids:
        wake_sync_loop()
    return len(matched_ids)


def schedule_path_changed(
    owner_user_id: str,
    *,
    source_kind: Optional[str] = None,
    source_id: Optional[str] = None,
    path: Optional[str] = None,
) -> None:
    """Best-effort fire-and-forget wrapper around :func:`notify_path_changed`."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            await notify_path_changed(
                owner_user_id,
                source_kind=source_kind,
                source_id=source_id,
                path=path,
            )
        except Exception:  # noqa: BLE001 - best-effort trigger must never disrupt writes
            logger.debug("folder link change notification skipped", exc_info=True)

    task = loop.create_task(_run())
    _BACKGROUND_NOTIFY_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_NOTIFY_TASKS.discard)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {LINKS_TABLE} (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_user_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    label TEXT NOT NULL,
    project_id TEXT,
    skip_patterns TEXT[] NOT NULL DEFAULT '{{}}',
    interval_hours INTEGER NOT NULL DEFAULT {DEFAULT_INTERVAL_HOURS},
    last_version DOUBLE PRECISION,
    last_run_at TIMESTAMPTZ,
    last_result JSONB,
    sync_requested_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    unlinked_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS {LINKS_TABLE}_active_idx
    ON {LINKS_TABLE} (owner_user_id, source_kind, source_id, COALESCE(project_id, ''))
    WHERE unlinked_at IS NULL;
"""

_DOCUMENT_COLUMNS_SQL = """
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS folder_link_id UUID;
ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS source_removed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS rag_documents_folder_link_idx
    ON rag_documents (folder_link_id) WHERE folder_link_id IS NOT NULL;
"""


class FolderLinkError(Exception):
    """A link that cannot be made, found or synced, worded for the person."""


@dataclass
class FolderLink:
    id: str
    owner_user_id: str
    source_kind: str
    source_id: str
    label: str
    project_id: Optional[str]
    skip_patterns: List[str] = field(default_factory=list)
    interval_hours: int = DEFAULT_INTERVAL_HOURS
    last_version: Optional[float] = None
    last_run_at: Optional[datetime] = None
    last_result: Optional[Dict[str, Any]] = None
    sync_requested_at: Optional[datetime] = None
    unlinked_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row) -> "FolderLink":
        result = row["last_result"]
        if isinstance(result, str):
            result = json.loads(result)
        return cls(
            id=str(row["id"]),
            owner_user_id=row["owner_user_id"],
            source_kind=row["source_kind"],
            source_id=row["source_id"],
            label=row["label"],
            project_id=row["project_id"],
            skip_patterns=list(row["skip_patterns"] or []),
            interval_hours=int(row["interval_hours"]),
            last_version=row["last_version"],
            last_run_at=row["last_run_at"],
            last_result=result,
            sync_requested_at=row["sync_requested_at"],
            unlinked_at=row["unlinked_at"],
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "owner_user_id": self.owner_user_id,
            "source_kind": self.source_kind,
            "source_id": self.source_id,
            "label": self.label,
            "project_id": self.project_id,
            "skip_patterns": self.skip_patterns,
            "interval_hours": self.interval_hours,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_result": self.last_result,
            "sync_requested": self.sync_requested_at is not None,
        }


# ---------------------------------------------------------------------------
# Storage (beside rag_documents, on the RAG store's connection)
# ---------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def _conn(rag):
    conn = await rag._connect()
    try:
        await conn.execute(_SCHEMA_SQL)
        if await conn.fetchval("SELECT to_regclass(current_schema() || '.rag_documents')"):
            await conn.execute(_DOCUMENT_COLUMNS_SQL)
        yield conn
    finally:
        await conn.close()


_COLUMNS = (
    "id, owner_user_id, source_kind, source_id, label, project_id, skip_patterns, "
    "interval_hours, last_version, last_run_at, last_result, sync_requested_at, unlinked_at"
)


async def list_links(rag, principal, *, every_owner: bool = False) -> List[FolderLink]:
    """The caller's active links; ``every_owner`` (instance admins) lists all."""
    async with _conn(rag) as conn:
        if every_owner and _is_admin(principal):
            rows = await conn.fetch(
                f"SELECT {_COLUMNS} FROM {LINKS_TABLE} WHERE unlinked_at IS NULL "
                f"ORDER BY created_at"
            )
        else:
            rows = await conn.fetch(
                f"SELECT {_COLUMNS} FROM {LINKS_TABLE} WHERE unlinked_at IS NULL "
                f"AND owner_user_id = $1 ORDER BY created_at",
                principal.user_id,
            )
    return [FolderLink.from_row(r) for r in rows]


async def get_link(rag, principal, link_id: str) -> FolderLink:
    """One active link the caller may manage (its linker or an instance admin)."""
    from hermes_cli.access import is_uuid

    if not is_uuid(link_id):
        raise FolderLinkError("No such folder link.")
    async with _conn(rag) as conn:
        row = await conn.fetchrow(
            f"SELECT {_COLUMNS} FROM {LINKS_TABLE} WHERE id = $1::uuid "
            f"AND unlinked_at IS NULL",
            link_id,
        )
    if row is None or (row["owner_user_id"] != principal.user_id and not _is_admin(principal)):
        raise FolderLinkError("No such folder link.")
    return FolderLink.from_row(row)


async def create_link(
    rag,
    principal,
    *,
    source_kind: str,
    source_id: str,
    project_ref: Optional[str] = None,
    skip_patterns: Sequence[str] = (),
    interval_hours: int = DEFAULT_INTERVAL_HOURS,
) -> FolderLink:
    """Link a folder the caller can read to a project or their own memory.

    A project link also needs the caller to act in the project (owner, lead
    or member), since its documents become project documents.
    """
    if source_kind not in KINDS:
        raise FolderLinkError(f"Folder kind must be one of: {', '.join(KINDS)}.")
    if not 1 <= int(interval_hours) <= 720:
        raise FolderLinkError("interval_hours must be between 1 and 720.")
    project = _project_for_link(principal, project_ref) if project_ref else None
    source_id, label = await _check_source(principal, source_kind, source_id, project)
    patterns = [p.strip() for p in skip_patterns if p and p.strip()]
    async with _conn(rag) as conn:
        try:
            row = await conn.fetchrow(
                f"INSERT INTO {LINKS_TABLE} (owner_user_id, source_kind, source_id, label, "
                f"project_id, skip_patterns, interval_hours, sync_requested_at) "
                f"VALUES ($1, $2, $3, $4, $5, $6, $7, NOW()) RETURNING {_COLUMNS}",
                principal.user_id,
                source_kind,
                source_id,
                label,
                project.id if project is not None else None,
                patterns,
                int(interval_hours),
            )
        except Exception as exc:  # unique index: the same folder, same target
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                raise FolderLinkError("That folder is already linked there.") from exc
            raise
    link = FolderLink.from_row(row)
    wake_sync_loop()
    return link


async def unlink(rag, principal, link_id: str) -> FolderLink:
    """Stop syncing; the link's documents stay, with their scope (FG-40 §7)."""
    link = await get_link(rag, principal, link_id)
    async with _conn(rag) as conn:
        await conn.execute(
            f"UPDATE {LINKS_TABLE} SET unlinked_at = NOW() WHERE id = $1::uuid", link.id
        )
    return link


async def request_sync(rag, principal, link_id: str) -> FolderLink:
    """"Sync now": the next pass takes this link whatever its schedule."""
    link = await get_link(rag, principal, link_id)
    async with _conn(rag) as conn:
        await conn.execute(
            f"UPDATE {LINKS_TABLE} SET sync_requested_at = NOW() WHERE id = $1::uuid",
            link.id,
        )
    wake_sync_loop()
    return link


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def _is_admin(principal) -> bool:
    return bool(getattr(principal, "is_owner", False)) or getattr(principal, "role", "") in (
        "owner",
        "admin",
    )


def _project_for_link(principal, ref: str):
    """The project a link files under, when the caller may act in it."""
    from hermes_cli import projects_api
    from hermes_cli.project_memory import _scope

    try:
        ctx = projects_api._load_ctx_sync(ref, principal.user_id)
    except Exception as exc:  # noqa: BLE001 - no projects store on this box
        raise FolderLinkError(f"No project '{ref}'.") from exc
    if ctx is None or not projects_api._can_member_act(ctx[0], ctx[1], principal):
        raise FolderLinkError(f"No project '{ref}' you can file documents under.")
    return _scope(ctx[0])


def _project_folders(project_id: str) -> List[str]:
    from hermes_cli import projects_db

    with projects_db.connect_closing() as conn:
        project = projects_db.get_project(conn, project_id)
    return [f.path for f in getattr(project, "folders", None) or []] if project else []


def _inside(path: str, roots: Sequence[str]) -> bool:
    for root in roots:
        real = os.path.realpath(root)
        if path == real or path.startswith(real.rstrip(os.sep) + os.sep):
            return True
    return False


def _box_roots(principal, project_id: Optional[str]) -> List[str]:
    from hermes_cli.browse_api import workspace_root

    roots = [str(workspace_root(principal.user_id))]
    if project_id:
        roots.extend(_project_folders(project_id))
    return roots


async def _network_folder(principal, source_id: str):
    from hermes_cli import vpn_folders

    for cred in await vpn_folders.readable_folders(principal):
        if vpn_folders.folder_id(vpn_folders.folder_slug_for(cred)) == source_id:
            return cred
    return None


def _browser_copy(principal, folder_id: str) -> Tuple[Optional[str], Dict[str, Any]]:
    """``(files dir, meta)`` of the caller's own local copy of a browser folder."""
    from hermes_cli import folder_copy_api, vpn

    try:
        files = folder_copy_api.copy_files_dir(principal.user_id, folder_id)
    except vpn.VpnError:
        return None, {}
    try:
        meta = json.loads((Path(files).parent / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    return files, meta if isinstance(meta, dict) else {}


DRIVE_CREDENTIALS_SUBPATH = "google-workspace/credentials"


def _drive_reader(account: str):
    from hermes_cli.rag_drive import GoogleDriveReader, credential_path
    from hermes_constants import get_hermes_home

    return GoogleDriveReader.from_file(
        credential_path(Path(get_hermes_home()) / DRIVE_CREDENTIALS_SUBPATH, account)
    )


async def drive_accounts(principal) -> List[str]:
    """Connected Google accounts the caller may link folders from.

    Admins may use any connected account; anyone else only an account the
    owner assigned to them in Settings › Accounts (its mailbox or calendar).
    That map is owner-written, so a member can't claim an account by naming
    one of their own credential records after it.
    """
    from hermes_cli.rag_drive import discover_accounts
    from hermes_constants import get_hermes_home

    available = discover_accounts(Path(get_hermes_home()) / DRIVE_CREDENTIALS_SUBPATH)
    if _is_admin(principal):
        return available
    from hermes_cli.account_owners import settings_owner

    def _assigned(account: str) -> bool:
        return principal.user_id in (
            settings_owner("email", account), settings_owner("calendar", account)
        )

    return [a for a in available if await asyncio.to_thread(_assigned, a)]


_DRIVE_URL_ID = re.compile(r"/folders/([A-Za-z0-9_-]+)")


def parse_drive_source(source_id: str) -> Tuple[str, str]:
    """``(account, folder id)`` from ``<account>:<folder id or folder URL>``."""
    account, sep, folder = (source_id or "").partition(":")
    folder = folder.strip()
    match = _DRIVE_URL_ID.search(folder)
    if match:
        folder = match.group(1)
    if not sep or "@" not in account or not re.fullmatch(r"[A-Za-z0-9_-]+", folder or "-!"):
        raise FolderLinkError("A Drive folder is <account>:<folder id or folder link>.")
    return account.strip().lower(), folder


_GRAPH_ITEM = re.compile(r"^drives/([A-Za-z0-9!_.-]+)/items/([A-Za-z0-9!_.-]+)$")


def _graph_client():
    from tools.microsoft_graph_client import MicrosoftGraphClient

    return MicrosoftGraphClient.from_env()


def onedrive_available(principal) -> bool:
    """Admins on a box with Microsoft Graph app credentials.

    The Graph app reads with application permissions (``Files.Read.All``),
    i.e. every OneDrive and SharePoint library in the tenant, so only admins
    may choose folders through it.
    """
    if not _is_admin(principal):
        return False
    try:
        from tools.microsoft_graph_auth import GraphCredentials

        GraphCredentials.from_env()
    except Exception:  # noqa: BLE001 - not configured
        return False
    return True


def _graph_error(exc: Exception) -> str:
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return (
            "the Microsoft app may not read files; an admin must grant it the "
            "Files.Read.All application permission"
        )
    if status == 404:
        return "not found"
    return str(exc) or type(exc).__name__


async def _onedrive_folder(source_id: str) -> Tuple[str, str]:
    """``(drives/<d>/items/<i>, name)`` for a sharing link or an item path."""
    import base64

    ref = (source_id or "").strip().strip("/")
    client = _graph_client()
    if ref.startswith("http"):
        token = base64.urlsafe_b64encode(ref.encode()).decode().rstrip("=")
        try:
            item = await client.get_json(
                f"/shares/u!{token}/driveItem", params={"$select": "id,name,folder,parentReference"}
            )
        except Exception as exc:  # noqa: BLE001 - mapped to a reason below
            if getattr(exc, "status_code", None) in (401, 403):
                # Graph's shares API needs Files.ReadWrite.All for app-only callers.
                raise FolderLinkError(
                    "Opening a sharing link needs the Files.ReadWrite.All application "
                    "permission. With Files.Read.All only, paste "
                    "drives/<drive id>/items/<item id> instead."
                ) from exc
            raise
    elif _GRAPH_ITEM.match(ref):
        item = await client.get_json(f"/{ref}", params={"$select": "id,name,folder,parentReference"})
    else:
        raise FolderLinkError(
            "A OneDrive/SharePoint folder is a sharing link or drives/<drive id>/items/<item id>."
        )
    if not isinstance(item, dict) or "folder" not in item:
        raise FolderLinkError("That OneDrive/SharePoint item is not a folder.")
    drive_id = str((item.get("parentReference") or {}).get("driveId") or "")
    if not drive_id:
        match = _GRAPH_ITEM.match(ref)
        drive_id = match.group(1) if match else ""
    if not drive_id:
        raise FolderLinkError("Can't tell which drive that folder is in.")
    return f"drives/{drive_id}/items/{item.get('id')}", str(item.get("name") or "")


async def _check_source(principal, kind: str, source_id: str, project) -> Tuple[str, str]:
    """``(source_id, label)`` when the caller can read the folder."""
    if kind == "onedrive":
        if not onedrive_available(principal):
            raise FolderLinkError(
                "Only admins can link OneDrive/SharePoint folders, and only once "
                "the Microsoft app is connected."
            )
        try:
            ref, name = await _onedrive_folder(source_id)
        except FolderLinkError:
            raise
        except Exception as exc:  # noqa: BLE001 - Graph errors become a reason
            raise FolderLinkError(f"Can't open that folder: {_graph_error(exc)}") from exc
        return ref, name or ref
    if kind == "drive":
        from hermes_cli.rag_drive import DriveError

        account, folder_id = parse_drive_source(source_id)
        if account not in [a.lower() for a in await drive_accounts(principal)]:
            raise FolderLinkError(f"No connected Google account '{account}' you can use.")
        try:
            folder = await asyncio.to_thread(lambda: _drive_reader(account).folder(folder_id))
        except DriveError as exc:
            raise FolderLinkError(f"Can't open that Drive folder: {exc}") from exc
        return f"{account}:{folder_id}", folder.name or folder_id
    if kind == "browser":
        files, meta = await asyncio.to_thread(_browser_copy, principal, source_id)
        if files is None:
            raise FolderLinkError(
                f"No local copy of browser folder '{source_id}'. Turn on Local copy "
                "for it on the Folder Bridge page first."
            )
        return source_id, str(meta.get("label") or source_id)
    if kind == "network":
        cred = await _network_folder(principal, source_id)
        if cred is None:
            raise FolderLinkError(f"No network folder '{source_id}' you can read.")
        return source_id, cred.name
    path = os.path.realpath(os.path.expanduser(source_id))
    if not os.path.isdir(path):
        raise FolderLinkError(f"'{source_id}' is not a folder on this box.")
    if not _inside(path, _box_roots(principal, project.id if project is not None else None)):
        raise FolderLinkError(
            "A box folder must be inside your workspace or one of the project's folders."
        )
    return path, os.path.basename(path) or path


async def resolve_root(principal, link: FolderLink) -> Tuple[Optional[str], Optional[float], str]:
    """``(root, version, why_not)`` for one pass; ``root`` None when unreachable.

    ``version`` is when the readable tree last changed (a copy's sync time);
    None for a source that has no version, which the link's interval paces.
    """
    if link.source_kind in ("drive", "onedrive"):
        return None, None, ""  # listed remotely by _drive_entries; synced on its interval
    if link.source_kind == "network":
        from hermes_cli import vpn_folders

        cred = await _network_folder(principal, link.source_id)
        if cred is None:
            return None, None, "The network folder is gone or no longer shared with you."
        slug = vpn_folders.folder_slug_for(cred)
        copy = await vpn_folders.copy_of(cred)
        if copy and copy.get("available") and os.path.isdir(vpn_folders.copy_path(slug)):
            return vpn_folders.copy_path(slug), vpn_folders._ts(copy.get("synced_at")), ""
        view = await vpn_folders.view_of(cred)
        if view.get("status", {}).get("mounted"):
            return view["mount_path"], None, ""
        return None, None, "The network folder has no local copy and is not connected."
    if link.source_kind == "browser":
        files, meta = await asyncio.to_thread(_browser_copy, principal, link.source_id)
        if files is None:
            return None, None, "The browser folder's local copy is gone."
        if meta.get("syncStartedAt"):
            return None, None, "The browser folder's local copy is syncing."
        synced = meta.get("lastSyncAt")
        if not synced:
            return None, None, "The browser folder's local copy has not finished a sync."
        return files, float(synced), ""
    if link.source_kind == "box":
        path = os.path.realpath(link.source_id)
        if not os.path.isdir(path) or not _inside(path, _box_roots(principal, link.project_id)):
            return None, None, "The folder is gone or no longer inside an allowed place."
        return path, None, ""
    return None, None, f"Unknown folder kind '{link.source_kind}'."


# ---------------------------------------------------------------------------
# The ingest pass
# ---------------------------------------------------------------------------


def skipped_by(rel: str, is_dir: bool, patterns: Sequence[str]) -> bool:
    """Gitignore-style: ``name``, ``dir/`` (folders only) or a path glob."""
    name = rel.rsplit("/", 1)[-1]
    for pattern in (*ALWAYS_SKIP, *patterns):
        if pattern.endswith("/"):
            if is_dir and (fnmatch.fnmatch(name, pattern[:-1]) or fnmatch.fnmatch(rel, pattern[:-1])):
                return True
            continue
        if fnmatch.fnmatch(name, pattern) or ("/" in pattern and fnmatch.fnmatch(rel, pattern)):
            return True
    return False


def walk_files(root: str, patterns: Sequence[str]) -> Tuple[List[Tuple[str, os.stat_result]], bool]:
    """Every regular file under ``root`` as ``(relative path, stat)``; symlinks skipped.

    The second value is False when part of the tree could not be read, so the
    caller does not mistake an unreadable folder for deleted files.
    """
    found: List[Tuple[str, os.stat_result]] = []
    complete = True

    def onerror(_exc: OSError) -> None:
        nonlocal complete
        complete = False

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        dirnames[:] = sorted(
            d for d in dirnames
            if not os.path.islink(os.path.join(dirpath, d))
            and not skipped_by(f"{rel_dir}/{d}".lstrip("/"), True, patterns)
        )
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}".lstrip("/")
            if skipped_by(rel, False, patterns):
                continue
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                complete = False
                continue
            if stat.S_ISREG(st.st_mode):
                found.append((rel, st))
    return found, complete


def _mtime(st: os.stat_result) -> datetime:
    return datetime.fromtimestamp(int(st.st_mtime), tz=timezone.utc)


def extractable(rel: str) -> bool:
    """Whether the box extractors read this file type at all (decided before any download)."""
    from hermes_cli.rag_files import TEXT_SUFFIXES

    suffix = Path(rel).suffix.lower()
    return suffix in TEXT_SUFFIXES or suffix in (".pdf", ".docx")


def _local_reader(root: str, rel: str):
    if not extractable(rel):
        return None

    async def read() -> Tuple[str, Optional[str]]:
        from hermes_cli.rag_files import extract_text_from_bytes

        data = await asyncio.to_thread(Path(root, rel).read_bytes)
        return extract_text_from_bytes(rel, data)

    return read


async def _drive_entries(principal, link: FolderLink):
    """``(entries, complete, why_not)`` for a Drive folder link."""
    from hermes_cli.rag_drive import DriveError, _parse_timestamp

    account, folder_id = parse_drive_source(link.source_id)
    if account not in [a.lower() for a in await drive_accounts(principal)]:
        return [], False, f"The Google account {account} is no longer connected for you."
    try:
        reader = await asyncio.to_thread(_drive_reader, account)
        listed, complete = await asyncio.to_thread(
            reader.list_folder, folder_id, skip=lambda rel, is_dir: skipped_by(rel, is_dir, link.skip_patterns)
        )
    except DriveError as exc:
        return [], False, f"Can't read the Drive folder: {exc}"

    def _reader(rel: str, file):
        from hermes_cli.rag_drive import EXPORTABLE_GOOGLE_MIMES

        if file.mime_type not in EXPORTABLE_GOOGLE_MIMES and not extractable(rel):
            return None

        async def read() -> Tuple[str, Optional[str]]:
            from hermes_cli.rag_files import extract_text_from_bytes

            data, exported = await asyncio.to_thread(reader.download, file)
            if exported:
                return data.decode("utf-8", errors="replace"), None
            return extract_text_from_bytes(rel, data)

        return read

    entries = [
        # Keyed on the Drive id: paths can repeat and shift, the id never does.
        (rel, f.id, _parse_timestamp(f.modified_time), f.size or 0, _reader(rel, f))
        for rel, f in listed
    ]
    return entries, complete, ""


async def _onedrive_entries(principal, link: FolderLink):
    """``(entries, complete, why_not)`` for a OneDrive/SharePoint folder link."""
    from hermes_cli.rag_drive import _parse_timestamp

    if not onedrive_available(principal):
        return [], False, "Only admins can sync OneDrive/SharePoint folders, with the Microsoft app connected."
    match = _GRAPH_ITEM.match(link.source_id)
    if not match:
        return [], False, "The folder reference is not drives/<drive>/items/<item>."
    drive_id, root_id = match.groups()
    client = _graph_client()
    select = {"$select": "id,name,folder,file,size,lastModifiedDateTime", "$top": "200"}
    entries: List[Tuple[str, Any, int, Any]] = []
    complete = True
    pending = [("", root_id)]
    try:
        while pending:
            prefix, item_id = pending.pop()
            try:
                children = await client.collect_paginated(
                    f"/drives/{drive_id}/items/{item_id}/children", params=select
                )
            except Exception:  # noqa: BLE001 - a subfolder that fails makes the pass partial
                if not prefix:
                    raise
                complete = False
                continue
            for child in children:
                rel = f"{prefix}{child.get('name', '')}"
                if "folder" in child:
                    if not skipped_by(rel, True, link.skip_patterns):
                        pending.append((rel + "/", str(child.get("id"))))
                elif "file" in child and not skipped_by(rel, False, link.skip_patterns):
                    entries.append((
                        rel,
                        rel,  # OneDrive names are unique within a folder
                        _parse_timestamp(str(child.get("lastModifiedDateTime") or "")),
                        int(child.get("size") or 0),
                        _onedrive_reader(client, drive_id, str(child.get("id")), rel),
                    ))
    except Exception as exc:  # noqa: BLE001
        return [], False, f"Can't read the folder: {_graph_error(exc)}"
    entries.sort(key=lambda entry: entry[0])
    return entries, complete, ""


def _onedrive_reader(client, drive_id: str, item_id: str, rel: str):
    if not extractable(rel):
        return None

    async def read() -> Tuple[str, Optional[str]]:
        import httpx

        from hermes_cli.rag_files import extract_text_from_bytes

        item = await client.get_json(
            f"/drives/{drive_id}/items/{item_id}",
            params={"$select": "id,@microsoft.graph.downloadUrl"},
        )
        url = str((item or {}).get("@microsoft.graph.downloadUrl") or "")
        if not url:
            raise OSError("no download link")
        # A pre-authenticated, short-lived URL: no Graph token is sent with it.
        async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as http:
            response = await http.get(url)
            response.raise_for_status()
        return extract_text_from_bytes(rel, response.content[: MAX_FILE_BYTES + 1])

    return read


#: Passes running in this process, by link id (the activity bar reads it).
_ACTIVE: Dict[str, Dict[str, Any]] = {}


def active_syncs() -> List[Dict[str, Any]]:
    """``[{id, label, owner_user_id, project_id, started_at}]`` of the passes
    running in this process right now."""
    return [dict(v) for v in list(_ACTIVE.values())]


async def sync_link(rag, principal, link: FolderLink, *, limit: int = DEFAULT_PASS_LIMIT) -> Dict[str, Any]:
    """One pass over one link; records and returns its result."""
    _ACTIVE[link.id] = {
        "id": link.id, "label": link.label, "owner_user_id": link.owner_user_id,
        "project_id": link.project_id, "started_at": time.time(),
    }
    try:
        return await _sync_link(rag, principal, link, limit=limit)
    finally:
        _ACTIVE.pop(link.id, None)


async def _sync_link(rag, principal, link: FolderLink, *, limit: int) -> Dict[str, Any]:
    from hermes_cli.project_memory import resolve_project

    result: Dict[str, Any] = {
        "added": 0, "changed": 0, "unchanged": 0, "removed": 0, "restored": 0,
        "skipped": 0, "failures": [], "complete": False, "error": None,
    }
    project = None
    if link.project_id:
        project = await asyncio.to_thread(resolve_project, link.project_id)
        if project is None:
            result["error"] = "The project was deleted; the folder no longer syncs."
            await _record(rag, link, None, result)
            return result
    if link.source_kind in ("drive", "onedrive"):
        list_entries = _drive_entries if link.source_kind == "drive" else _onedrive_entries
        entries, walk_complete, why_not = await list_entries(principal, link)
        version = None
    else:
        root, version, why_not = await resolve_root(principal, link)
        entries, walk_complete = [], False
        if root is not None:
            files, walk_complete = await asyncio.to_thread(walk_files, root, link.skip_patterns)
            entries = [(rel, rel, _mtime(st), st.st_size, _local_reader(root, rel)) for rel, st in files]
    if why_not:
        result["error"] = why_not
        await _record(rag, link, None, result)
        return result

    prefix = f"{link.id}:"
    async with _conn(rag) as conn:
        rows = await conn.fetch(
            "SELECT source_ref, title, source_modified_at, embedding_model, source_removed_at "
            "FROM rag_documents WHERE folder_link_id = $1::uuid",
            link.id,
        )
    known = {r["source_ref"]: r for r in rows}
    seen: List[str] = []
    read = 0
    stopped_early = False
    for rel, key, modified, size, read_text in entries:
        ref = prefix + key
        seen.append(ref)
        doc = known.get(ref)
        if (
            doc is not None
            and doc["source_modified_at"] == modified
            and doc["embedding_model"] == rag.model_id
            and doc["title"] == rel  # a renamed parent folder moves the path, not the mtime
        ):
            result["unchanged"] += 1
            continue
        if read_text is None or size > MAX_FILE_BYTES:
            # Unreadable types and oversized files never spend the pass budget.
            result["skipped"] += 1
            continue
        if read >= limit:
            stopped_early = True
            continue
        read += 1
        try:
            text, skip_reason = await read_text()
        except Exception as exc:  # noqa: BLE001 - an unreadable file never ends the pass
            result["failures"].append(f"{rel}: {exc}")
            continue
        if skip_reason:
            result["skipped"] += 1
            continue
        try:
            ingested = await rag.ingest(
                principal,
                source_kind=SOURCE_KIND,
                source_ref=ref,
                title=rel,
                text=text,
                source_modified_at=modified,
                **({"project": project} if project is not None else {}),
            )
        except Exception as exc:  # noqa: BLE001 - one file never ends the pass
            result["failures"].append(f"{rel}: {exc}")
            continue
        if ingested.document_id is None:
            result["skipped"] += 1
            continue
        async with _conn(rag) as conn:
            await conn.execute(
                "UPDATE rag_documents SET folder_link_id = $1::uuid, "
                "source_modified_at = $3 WHERE id = $2::uuid",
                link.id,
                ingested.document_id,
                modified,
            )
        if ingested.skipped:
            result["unchanged"] += 1
        elif doc is None:
            result["added"] += 1
        else:
            result["changed"] += 1

    result["complete"] = walk_complete and not stopped_early
    async with _conn(rag) as conn:
        restored = await conn.execute(
            "UPDATE rag_documents SET source_removed_at = NULL WHERE folder_link_id = $1::uuid "
            "AND source_removed_at IS NOT NULL AND source_ref = ANY($2::text[])",
            link.id,
            seen,
        )
        result["restored"] = int(str(restored).rsplit(" ", 1)[-1])
        if result["complete"]:
            removed = await conn.execute(
                "UPDATE rag_documents SET source_removed_at = NOW() "
                "WHERE folder_link_id = $1::uuid AND source_removed_at IS NULL "
                "AND NOT (source_ref = ANY($2::text[]))",
                link.id,
                seen,
            )
            result["removed"] = int(str(removed).rsplit(" ", 1)[-1])
    result["failures"] = result["failures"][:10]
    await _record(rag, link, version if result["complete"] else link.last_version, result)
    return result


async def _record(rag, link: FolderLink, version: Optional[float], result: Dict[str, Any]) -> None:
    async with _conn(rag) as conn:
        await conn.execute(
            f"UPDATE {LINKS_TABLE} SET last_version = $2, last_run_at = NOW(), "
            f"last_result = $3::jsonb, sync_requested_at = NULL WHERE id = $1::uuid",
            link.id,
            version,
            json.dumps(result),
        )


def is_due(link: FolderLink, version: Optional[float], now: datetime) -> bool:
    """Requested, unfinished, a newer copy, or (no version) its interval passed."""
    if link.sync_requested_at is not None or link.last_run_at is None:
        return True
    if link.last_result and not link.last_result.get("complete") and not link.last_result.get("error"):
        return True
    if version is not None:
        return link.last_version is None or version > link.last_version
    return (now - link.last_run_at).total_seconds() >= link.interval_hours * 3600


async def sync_due(rag, principals, *, limit: int = DEFAULT_PASS_LIMIT) -> List[Tuple[FolderLink, Dict[str, Any]]]:
    """Run every due link once, each as its linker."""
    async with _conn(rag) as conn:
        rows = await conn.fetch(
            f"SELECT {_COLUMNS} FROM {LINKS_TABLE} WHERE unlinked_at IS NULL ORDER BY created_at"
        )
    done = []
    now = datetime.now(timezone.utc)
    for link in (FolderLink.from_row(r) for r in rows):
        try:
            principal = await principals.get(link.owner_user_id)
            if principal is None:
                continue
            _root, version, _why = await resolve_root(principal, link)
            if not is_due(link, version, now):
                continue
            done.append((link, await sync_link(rag, principal, link, limit=limit)))
        except Exception:  # noqa: BLE001 - one link never stops the others
            logger.exception("folder link %s: pass failed", link.id)
    return done


async def sync_loop(
    stop: asyncio.Event,
    *,
    interval: float = TICK_SECONDS,
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
) -> None:
    """Run :func:`sync_due` until ``stop`` is set (web-server lifespan).

    Wakes immediately when :func:`wake_sync_loop` is called (with a short
    ``debounce_seconds`` coalesce window) instead of waiting the full
    ``interval``.
    """
    global _WAKE_EVENT, _WAKE_LOOP
    wake = asyncio.Event()
    _WAKE_EVENT = wake
    _WAKE_LOOP = asyncio.get_running_loop()
    try:
        while not stop.is_set():
            try:
                rag, principals = _default_stores()
                await rag.initialize()
                for link, result in await sync_due(rag, principals):
                    logger.info("folder link %s (%s): %s", link.id, link.label, result)
            except Exception:  # noqa: BLE001
                logger.debug("folder link pass skipped", exc_info=True)
            if stop.is_set():
                break
            stop_task = asyncio.create_task(stop.wait())
            wake_task = asyncio.create_task(wake.wait())
            try:
                done, pending = await asyncio.wait(
                    {stop_task, wake_task},
                    timeout=interval,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                if wake_task in done and not stop.is_set():
                    wake.clear()
                    if debounce_seconds > 0:
                        with contextlib.suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(stop.wait(), timeout=debounce_seconds)
            finally:
                for t in (stop_task, wake_task):
                    if not t.done():
                        t.cancel()
    finally:
        if _WAKE_EVENT is wake:
            _WAKE_EVENT = None
            _WAKE_LOOP = None


def _default_stores():
    from hermes_cli.access import PrincipalStore
    from hermes_cli.config import load_config
    from hermes_cli.datastore import get_store
    from plugins.memory.supabase_pgvector.rag import RagStore
    from plugins.memory.supabase_pgvector.store import PgvectorMemoryStore

    config = load_config() or {}
    app_store = get_store("supabase-app", config=config)
    return RagStore(PgvectorMemoryStore(app_store, config=config)), PrincipalStore(app_store)
