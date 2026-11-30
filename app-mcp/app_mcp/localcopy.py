"""Local copies of browser folders ("Folders on this Mac") on this server.

With **Local copy** on for a browser folder, the Folder Bridge tab mirrors the
folder's structure and files into a directory on this Aquarium server and
catches up with only the changes (added, changed, removed) every
``intervalHours`` (default 24, 1-720) while the tab is open and connected. The
agent always reads the live folder first; when the tab is closed (or the
browser no longer has the folder) app-mcp serves the copy instead, with the
same result shapes plus ``copyAsOf`` (the time of the last completed sync) and
``source: "local-copy"``.

Copies are per user and per browser folder id (ids are per browser, see
``agent-home/src/lib/folder-bridge/handles.ts``). Layout::

    <root>/<sha256(user)[:32]>/<folderId>/meta.json
    <root>/<sha256(user)[:32]>/<folderId>/files/<the folder's tree>
    <root>/<sha256(user)[:32]>/<folderId>/.staging/<hash>.part

``root`` is ``$STATE_DIRECTORY/folder-copies`` (``/var/lib/app-mcp`` under
systemd, ``deploy/app-mcp-ledger.conf``), else ``$HERMES_HOME/app-mcp/folder-copies``.
There is no size limit: a full disk stops the sync and the error is kept in
``meta.json`` for the page to show.

The browser drives the sync over its folder WebSocket (``server._ws_handler``):
text frames ``{type: "copy", id, op, ...}`` and binary chunk frames (4-byte
big-endian header length, a JSON header, then the bytes); every request gets a
``{type: "copyResult", id, ...}`` reply. The delta is computed in the browser
from the manifest (path -> size + lastModified) ``begin`` returns.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import struct
import time
from pathlib import Path
from typing import Any

from . import netfolders as nf

ID_RE = re.compile(r"^f[a-z0-9]{1,40}$")
DEFAULT_INTERVAL_HOURS = 24
MIN_INTERVAL_HOURS = 1
MAX_INTERVAL_HOURS = 720
MAX_PART_CHARS = 255
MAX_PATH_CHARS = 4096
MAX_LABEL_CHARS = 200
COPY_DIR = "folder-copies"


class CopyError(Exception):
    """A user-safe failure returned as ``{ok: false, detail}``."""


def copy_root(env: dict[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    state = (env.get("STATE_DIRECTORY") or "").split(":")[0]
    if state:
        return Path(state) / COPY_DIR
    home = env.get("HERMES_HOME") or ""
    return Path(home) / "app-mcp" / COPY_DIR if home else None


def user_key(user: str) -> str:
    return hashlib.sha256(user.encode("utf-8")).hexdigest()[:32]


def iso(ts: float | None) -> str | None:
    return nf.iso(ts) if ts else None


def clean_interval(value: Any) -> int:
    if value is None:
        return DEFAULT_INTERVAL_HOURS
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise CopyError("The catch-up interval must be a whole number of hours.")
    hours = int(value)
    if not MIN_INTERVAL_HOURS <= hours <= MAX_INTERVAL_HOURS:
        raise CopyError(
            f"The catch-up interval must be {MIN_INTERVAL_HOURS}-{MAX_INTERVAL_HOURS} hours."
        )
    return hours


def split_path(path: Any) -> list[str]:
    """A folder-relative path as parts; refuses anything that could escape."""
    if not isinstance(path, str) or len(path) > MAX_PATH_CHARS:
        raise CopyError("Invalid path.")
    parts = path.split("/")
    if not parts or any(
        p in ("", ".", "..") or "\x00" in p or "\\" in p or len(p) > MAX_PART_CHARS
        for p in parts
    ):
        raise CopyError(f"Invalid path: {path!r}")
    return parts


def encode_chunk(header: dict[str, Any], data: bytes) -> bytes:
    """The binary frame the browser sends (tests use it to play the browser)."""
    raw = json.dumps(header).encode("utf-8")
    return struct.pack(">I", len(raw)) + raw + data


def decode_chunk(frame: bytes) -> tuple[dict[str, Any], bytes]:
    if len(frame) < 4:
        raise CopyError("Malformed chunk frame.")
    (size,) = struct.unpack(">I", frame[:4])
    if size > len(frame) - 4:
        raise CopyError("Malformed chunk frame.")
    try:
        header = json.loads(frame[4 : 4 + size].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise CopyError("Malformed chunk header.") from None
    if not isinstance(header, dict):
        raise CopyError("Malformed chunk header.")
    return header, frame[4 + size :]


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or value < 0:
        raise CopyError(f"Invalid {name}.")
    return int(value)


def _disk_error(err: OSError) -> str:
    if err.errno == 28:  # ENOSPC
        return "The server's disk is full; the local copy stopped. Free space, then press Sync now."
    return f"Could not write the local copy: {err.strerror or err}"


class Copy:
    """One folder's copy; ``meta`` is the parsed ``meta.json``."""

    def __init__(self, base: Path, meta: dict[str, Any]) -> None:
        self.base = base
        self.meta = meta

    @property
    def files(self) -> Path:
        return self.base / "files"

    @property
    def folder_id(self) -> str:
        return str(self.meta.get("folderId"))

    @property
    def label(self) -> str:
        return str(self.meta.get("label") or self.folder_id)

    @property
    def synced_at(self) -> float | None:
        value = self.meta.get("lastSyncAt")
        return float(value) if value else None

    def view(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        hours = int(self.meta.get("intervalHours") or DEFAULT_INTERVAL_HOURS)
        synced = self.synced_at
        due = synced + hours * 3600 if synced else now
        return {
            "folderId": self.folder_id,
            "label": self.label,
            "intervalHours": hours,
            "lastSyncAt": iso(synced),
            "nextDueAt": iso(due),
            "due": due <= now,
            "files": int(self.meta.get("files") or 0),
            "bytes": int(self.meta.get("bytes") or 0),
            "lastResult": self.meta.get("lastResult"),
            "lastError": self.meta.get("lastError"),
            "syncing": bool(self.meta.get("syncStartedAt")),
        }


class CopyStore:
    def __init__(self, root: Path | None) -> None:
        self.root = root

    # -- lookup ------------------------------------------------------------

    def _user_dir(self, user: str) -> Path:
        if self.root is None:
            raise CopyError(
                "Local copies are not available: app-mcp has no state folder "
                "(StateDirectory=app-mcp, deploy/app-mcp-ledger.conf)."
            )
        if not user:
            raise CopyError("Unknown user.")
        return self.root / user_key(user)

    def _base(self, user: str, folder_id: Any) -> Path:
        if not isinstance(folder_id, str) or not ID_RE.fullmatch(folder_id):
            raise CopyError("Unknown folder.")
        return self._user_dir(user) / folder_id

    def get(self, user: str | None, folder_id: Any) -> Copy | None:
        if not user or self.root is None:
            return None
        try:
            base = self._base(user, folder_id)
        except CopyError:
            return None
        try:
            meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return Copy(base, meta) if isinstance(meta, dict) else None

    def require(self, user: str, folder_id: Any) -> Copy:
        found = self.get(user, folder_id)
        if found is None:
            raise CopyError("This folder has no local copy.")
        return found

    def list(self, user: str | None) -> list[Copy]:
        if not user or self.root is None:
            return []
        try:
            names = sorted(os.listdir(self._user_dir(user)))
        except OSError:
            return []
        return [c for c in (self.get(user, n) for n in names) if c is not None]

    def _save(self, found: Copy) -> None:
        tmp = found.base / "meta.json.tmp"
        tmp.write_text(json.dumps(found.meta), encoding="utf-8")
        os.replace(tmp, found.base / "meta.json")

    # -- settings ----------------------------------------------------------

    def enable(self, user: str, folder_id: Any, label: Any, interval: Any) -> Copy:
        base = self._base(user, folder_id)
        hours = clean_interval(interval)
        found = self.get(user, folder_id)
        if found is None:
            (base / "files").mkdir(parents=True, exist_ok=True)
            found = Copy(base, {"folderId": folder_id, "user": user, "enabledAt": time.time()})
        found.meta["label"] = str(label or folder_id)[:MAX_LABEL_CHARS]
        found.meta["intervalHours"] = hours
        self._save(found)
        return found

    def update(self, user: str, folder_id: Any, label: Any = None, interval: Any = None) -> Copy:
        found = self.require(user, folder_id)
        if interval is not None:
            found.meta["intervalHours"] = clean_interval(interval)
        if isinstance(label, str) and label:
            found.meta["label"] = label[:MAX_LABEL_CHARS]
        self._save(found)
        return found

    def disable(self, user: str, folder_id: Any) -> None:
        base = self._base(user, folder_id)
        if base.exists():
            shutil.rmtree(base)

    # -- sync ----------------------------------------------------------------

    def begin(self, user: str, folder_id: Any) -> tuple[Copy, dict[str, Any]]:
        found = self.require(user, folder_id)
        found.meta["syncStartedAt"] = time.time()
        found.meta["lastError"] = None
        shutil.rmtree(found.base / ".staging", ignore_errors=True)
        self._save(found)
        return found, manifest(found.files)

    def mkdirs(self, user: str, folder_id: Any, paths: Any) -> None:
        found = self.require(user, folder_id)
        for path in paths if isinstance(paths, list) else []:
            target = found.files.joinpath(*split_path(path))
            self._clear_non_dir(found.files, target)
            target.mkdir(parents=True, exist_ok=True)

    def remove(self, user: str, folder_id: Any, paths: Any) -> int:
        found = self.require(user, folder_id)
        removed = 0
        for path in paths if isinstance(paths, list) else []:
            target = found.files.joinpath(*split_path(path))
            try:
                st = os.lstat(target)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(target)
            else:
                os.unlink(target)
            removed += 1
        return removed

    @staticmethod
    def _clear_non_dir(files: Path, target: Path) -> None:
        """Make every ancestor of ``target`` (inside ``files``) a real directory."""
        current = files
        for part in target.relative_to(files).parts:
            current = current / part
            try:
                st = os.lstat(current)
            except OSError:
                return
            if not stat.S_ISDIR(st.st_mode):
                os.unlink(current)
                return

    def write_chunk(self, user: str, header: dict[str, Any], data: bytes) -> dict[str, Any]:
        found = self.require(user, header.get("folderId"))
        parts = split_path(header.get("path"))
        offset = _int(header.get("offset"), "offset")
        size = _int(header.get("size"), "size")
        mtime = _int(header.get("mtime"), "mtime")
        staging = found.base / ".staging"
        part = staging / (hashlib.sha256("/".join(parts).encode("utf-8")).hexdigest() + ".part")
        try:
            staging.mkdir(parents=True, exist_ok=True)
            have = part.stat().st_size if part.exists() else 0
            if offset != have:
                return {"ok": False, "received": have, "detail": "offset mismatch"}
            if have + len(data) > size:
                part.unlink(missing_ok=True)
                raise CopyError("Chunk exceeds the declared file size.")
            with open(part, "ab") as fh:
                fh.write(data)
            have += len(data)
            if have < size:
                return {"ok": True, "received": have}
            target = found.files.joinpath(*parts)
            self._clear_non_dir(found.files, target.parent)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            os.replace(part, target)
            os.utime(target, ns=(mtime * 1_000_000, mtime * 1_000_000))
        except OSError as err:
            self.fail(user, header.get("folderId"), _disk_error(err))
            return {"ok": False, "detail": _disk_error(err)}
        return {"ok": True, "received": have, "done": True}

    def commit(self, user: str, folder_id: Any, body: dict[str, Any]) -> Copy:
        found = self.require(user, folder_id)
        started = found.meta.get("syncStartedAt") or time.time()
        found.meta.update(
            lastSyncAt=started,
            syncStartedAt=None,
            lastError=None,
            files=_int(body.get("files", 0), "files"),
            bytes=_int(body.get("bytes", 0), "bytes"),
            lastResult={
                k: _int(body.get(k, 0), k) for k in ("added", "changed", "removed")
            },
        )
        shutil.rmtree(found.base / ".staging", ignore_errors=True)
        self._save(found)
        return found

    def fail(self, user: str, folder_id: Any, detail: Any) -> Copy | None:
        found = self.get(user, folder_id)
        if found is None:
            return None
        found.meta["syncStartedAt"] = None
        found.meta["lastError"] = str(detail or "The sync failed.")[:500]
        try:
            self._save(found)
        except OSError:
            pass
        return found

    # -- the browser's requests ---------------------------------------------

    def handle(self, user: str, msg: dict[str, Any]) -> dict[str, Any]:
        """One ``{type: "copy", op, ...}`` request from the Folder Bridge tab."""
        op = msg.get("op")
        fid = msg.get("folderId")
        try:
            if op == "status":
                return {"ok": True, "copies": [c.view() for c in self.list(user)]}
            if op == "enable":
                return {"ok": True, "copy": self.enable(user, fid, msg.get("label"), msg.get("intervalHours")).view()}
            if op == "update":
                return {"ok": True, "copy": self.update(user, fid, msg.get("label"), msg.get("intervalHours")).view()}
            if op == "disable":
                self.disable(user, fid)
                return {"ok": True}
            if op == "begin":
                found, files = self.begin(user, fid)
                return {"ok": True, "copy": found.view(), **files}
            if op == "mkdirs":
                self.mkdirs(user, fid, msg.get("paths"))
                return {"ok": True}
            if op == "remove":
                return {"ok": True, "removed": self.remove(user, fid, msg.get("paths"))}
            if op == "commit":
                return {"ok": True, "copy": self.commit(user, fid, msg).view()}
            if op == "fail":
                found = self.fail(user, fid, msg.get("detail"))
                return {"ok": True, "copy": found.view() if found else None}
            return {"ok": False, "detail": f"Unknown local copy request {op!r}."}
        except CopyError as err:
            return {"ok": False, "detail": str(err)}
        except OSError as err:
            if op in ("mkdirs", "remove", "commit"):
                self.fail(user, fid, _disk_error(err))
            return {"ok": False, "detail": _disk_error(err)}

    def handle_chunk(self, user: str, frame: bytes) -> tuple[Any, dict[str, Any]]:
        try:
            header, data = decode_chunk(frame)
        except CopyError as err:
            return None, {"ok": False, "detail": str(err)}
        try:
            return header.get("id"), self.write_chunk(user, header, data)
        except CopyError as err:
            return header.get("id"), {"ok": False, "detail": str(err)}


def manifest(files: Path) -> dict[str, Any]:
    """``{files: {path: [size, mtimeMs]}, dirs: [path]}`` of a copy's tree."""
    out_files: dict[str, list[int]] = {}
    dirs: list[str] = []

    def walk(directory: Path, rel: str) -> None:
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return
        for entry in entries:
            path = f"{rel}/{entry.name}" if rel else entry.name
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                dirs.append(path)
                walk(Path(entry.path), path)
            elif entry.is_file(follow_symlinks=False):
                st = entry.stat(follow_symlinks=False)
                out_files[path] = [st.st_size, st.st_mtime_ns // 1_000_000]

    walk(files, "")
    return {"files": out_files, "dirs": sorted(dirs)}


# ---------------------------------------------------------------------------
# Serving a copy to the agent (same shapes as the browser, plus copyAsOf)
# ---------------------------------------------------------------------------


def not_synced(found: Copy) -> dict[str, Any]:
    return {
        "ok": False,
        "detail": (
            f"The Folder Bridge tab is not connected and the local copy of "
            f"{found.label} has not finished its first sync yet."
        ),
    }


def stamp(found: Copy, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("ok"):
        result = {**result, "source": "local-copy", "copyAsOf": iso(found.synced_at)}
    return result


def folder_record(found: Copy) -> dict[str, Any]:
    """A copy as ``folder_bridge_list_folders`` reports it while the live
    folder is not available."""
    return {
        "id": found.folder_id,
        "label": found.label,
        "permission": "granted",
        "trusted": False,
        "kind": "browser",
        "source": "local-copy",
        "copyAsOf": iso(found.synced_at),
    }


def list_directory(found: Copy, path: str) -> dict[str, Any]:
    return stamp(found, nf.list_directory(found.files, found.folder_id, path))


def read_file(found: Copy, path: str, max_bytes: int) -> dict[str, Any]:
    result = nf.read_file(found.files, found.folder_id, path, max_bytes)
    if result.get("binary"):
        return {
            "ok": False,
            "binary": True,
            "size": result.get("size"),
            "detail": (
                "This file is not UTF-8 text and cannot be read through the bridge. "
                "Use folder_bridge_import_file to copy it byte-for-byte into Files."
            ),
        }
    return stamp(found, result)


def file_metadata(found: Copy, path: str) -> dict[str, Any]:
    return stamp(found, nf.file_metadata(found.files, found.folder_id, path))


def search(found: Copy, query: str, extensions: list[str], limit: int) -> list[dict[str, Any]]:
    as_of = iso(found.synced_at)
    return [
        {**m, "source": "local-copy", "copyAsOf": as_of}
        for m in nf.search_folder(found.files, found.folder_id, found.label, query, extensions, limit)
    ]


NEEDS_APPROVAL = (
    "The Folder Bridge tab is not connected, so this file would come from the "
    "folder's local copy on this server, and 'trusted for import' only lasts "
    "while the tab is open. Call folder_bridge_import_file_approved so the "
    "user can approve this file in chat."
)
