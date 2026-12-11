"""Approvals for uploads above the no-approval limit (Settings → Uploads).

A file bigger than ``agent_home.uploads.max_bytes`` (1 GB by default) may
only be uploaded once an owner or admin approves it, up to the hard limit
``agent_home.uploads.approved_max_bytes`` (5 GB by default). One approval
covers one **operation** — the big files someone sends together (one chat
send, one Project upload, one Folder Bridge import) — and each listed file
may be uploaded once. Owners and admins approve their own requests by asking.

agent-home asks before any byte is sent (``create``), shows the request in
the owners' and admins' Needs you list, waits for the answer (``get``) and
then uploads; every upload route spends the approval for that file
(``consume``) before it stores the bytes, so the browser cannot skip it.

The registry is a WAL SQLite file in the Hermes root (shared by every
profile and process). Status changes are conditional ``UPDATE``s, so two
admins answering at once cannot both win.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from hermes_cli.sqlite_util import write_txn

PENDING = "pending"
APPROVED = "approved"
DENIED = "denied"
EXPIRED = "expired"

SURFACES = ("chat", "project", "import")
#: How long a request waits for an answer, and how long an approval lasts.
PENDING_TTL_SECONDS = 24 * 3600
APPROVED_TTL_SECONDS = 24 * 3600
MAX_FILES = 200
MAX_NAME_CHARS = 255
MAX_TARGET_CHARS = 200
MAX_KEY_CHARS = 128

_SCHEMA = """
CREATE TABLE IF NOT EXISTS upload_approvals (
    id TEXT PRIMARY KEY,
    requester_user_id TEXT NOT NULL,
    requester_name TEXT,
    surface TEXT NOT NULL,
    target TEXT,
    files TEXT NOT NULL,
    total_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    decided_by TEXT,
    created_at REAL NOT NULL,
    decided_at REAL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS upload_approvals_status_idx
    ON upload_approvals (status, created_at);
"""

_COLUMNS = (
    "id, requester_user_id, requester_name, surface, target, files, total_bytes, "
    "status, decided_by, created_at, decided_at, expires_at"
)


class UploadApprovalError(Exception):
    """Base error; ``status_code`` is the HTTP answer for it."""

    status_code = 400


class UploadApprovalNotFound(UploadApprovalError):
    status_code = 404


class UploadApprovalForbidden(UploadApprovalError):
    status_code = 403


class UploadApprovalConflict(UploadApprovalError):
    status_code = 409


class UploadTooLarge(UploadApprovalError):
    status_code = 413


@dataclass(frozen=True)
class UploadApproval:
    id: str
    requester_user_id: str
    requester_name: Optional[str]
    surface: str
    target: Optional[str]
    files: List[Dict[str, Any]]
    total_bytes: int
    status: str
    decided_by: Optional[str]
    created_at: float
    decided_at: Optional[float]
    expires_at: float

    @property
    def live_status(self) -> str:
        """``status``, reading a lapsed pending/approved row as expired."""
        if self.status in (PENDING, APPROVED) and self.expires_at <= time.time():
            return EXPIRED
        return self.status

    def public(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "status": self.live_status,
            "surface": self.surface,
            "target": self.target,
            "requester_user_id": self.requester_user_id,
            "requester_name": self.requester_name,
            "files": [
                {"name": f["name"], "size": f["size"], "used": bool(f.get("used"))}
                for f in self.files
            ],
            "total_bytes": self.total_bytes,
            "decided_by": self.decided_by,
            "created_at": self.created_at,
            "decided_at": self.decided_at,
            "expires_at": self.expires_at,
        }


def db_path() -> Path:
    from hermes_constants import get_default_hermes_root

    return Path(get_default_hermes_root()) / "upload_approvals.db"


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(path) if path is not None else db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        from hermes_state import apply_wal_with_fallback

        apply_wal_with_fallback(conn, db_label="upload_approvals.db")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.executescript(_SCHEMA)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    except Exception:
        conn.close()
        raise
    return conn


def _row(row: Optional[sqlite3.Row]) -> Optional[UploadApproval]:
    if row is None:
        return None
    data = {k: row[k] for k in row.keys()}
    try:
        files = json.loads(data["files"] or "[]")
    except ValueError:
        files = []
    data["files"] = files if isinstance(files, list) else []
    return UploadApproval(**data)


def _fetch(conn: sqlite3.Connection, approval_id: str) -> Optional[UploadApproval]:
    return _row(
        conn.execute(
            f"SELECT {_COLUMNS} FROM upload_approvals WHERE id = ?", (str(approval_id or ""),)
        ).fetchone()
    )


def is_admin(principal: Any) -> bool:
    if getattr(principal, "is_owner", False):
        return True
    return getattr(principal, "role", "") in ("owner", "admin")


def _user_id(principal: Any) -> str:
    return str(getattr(principal, "user_id", "") or "")


def _clean_files(files: Any, *, no_approval_max: int, hard_max: int) -> List[Dict[str, Any]]:
    if not isinstance(files, list) or not files:
        raise UploadApprovalError("files must be a non-empty list")
    if len(files) > MAX_FILES:
        raise UploadApprovalError(f"one approval covers at most {MAX_FILES} files")
    out: List[Dict[str, Any]] = []
    for f in files:
        if not isinstance(f, dict):
            raise UploadApprovalError("each file must be {name, size}")
        name = f.get("name")
        size = f.get("size")
        if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME_CHARS:
            raise UploadApprovalError("each file needs a name of at most 255 characters")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise UploadApprovalError("each file needs a size in bytes")
        if size > hard_max:
            raise UploadTooLarge(f"{name} is over the largest upload allowed")
        if size <= no_approval_max:
            raise UploadApprovalError(f"{name} does not need approval")
        out.append({"name": name, "size": size, "used": False, "key": None})
    return out


def _target(target: Any) -> Optional[str]:
    return str(target)[:MAX_TARGET_CHARS] if target else None


def create(
    principal: Any,
    *,
    surface: str,
    target: Optional[str],
    files: Any,
    no_approval_max: int,
    hard_max: int,
) -> UploadApproval:
    """Open a request for one operation's big files.

    An owner's or admin's own request is approved at once (recorded as
    decided by them); anyone else's waits in Needs you.
    """
    user_id = _user_id(principal)
    if not user_id:
        raise UploadApprovalForbidden("sign in to upload")
    if surface not in SURFACES:
        raise UploadApprovalError(f"surface must be one of {', '.join(SURFACES)}")
    clean = _clean_files(files, no_approval_max=no_approval_max, hard_max=hard_max)
    now = time.time()
    admin = is_admin(principal)
    approval_id = "ua_" + secrets.token_hex(8)
    conn = connect()
    try:
        with write_txn(conn):
            conn.execute(
                f"INSERT INTO upload_approvals ({_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    approval_id,
                    user_id,
                    (str(getattr(principal, "display", "") or "") or None),
                    surface,
                    _target(target),
                    json.dumps(clean),
                    sum(f["size"] for f in clean),
                    APPROVED if admin else PENDING,
                    user_id if admin else None,
                    now,
                    now if admin else None,
                    now + (APPROVED_TTL_SECONDS if admin else PENDING_TTL_SECONDS),
                ),
            )
        row = _fetch(conn, approval_id)
    finally:
        conn.close()
    assert row is not None
    return row


def get(approval_id: str, principal: Any) -> UploadApproval:
    """The request, for its requester or an owner/admin (404 for anyone else)."""
    conn = connect()
    try:
        row = _fetch(conn, approval_id)
    finally:
        conn.close()
    if row is None or (row.requester_user_id != _user_id(principal) and not is_admin(principal)):
        raise UploadApprovalNotFound("no such upload approval")
    return row


def decide(approval_id: str, principal: Any, *, approve: bool) -> UploadApproval:
    """Approve or deny a pending request. Owner/admin only; 409 once answered."""
    if not is_admin(principal):
        raise UploadApprovalForbidden("only the owner or an admin can approve uploads")
    now = time.time()
    conn = connect()
    try:
        if _fetch(conn, approval_id) is None:
            raise UploadApprovalNotFound("no such upload approval")
        with write_txn(conn):
            changed = conn.execute(
                "UPDATE upload_approvals SET status = ?, decided_by = ?, decided_at = ?, "
                "expires_at = ? WHERE id = ? AND status = ? AND expires_at > ?",
                (
                    APPROVED if approve else DENIED,
                    _user_id(principal),
                    now,
                    now + APPROVED_TTL_SECONDS if approve else now,
                    approval_id,
                    PENDING,
                    now,
                ),
            ).rowcount
        row = _fetch(conn, approval_id)
    finally:
        conn.close()
    assert row is not None
    if changed != 1:
        raise UploadApprovalConflict(f"this upload request is already {row.live_status}")
    return row


def consume(
    approval_id: str,
    principal: Any,
    *,
    name: str,
    size: int,
    surface: str,
    target: Optional[str],
    key: Optional[str] = None,
) -> UploadApproval:
    """Spend the approval for one listed file (same name and size).

    Only the requester may spend it, while it is approved and unexpired, and
    only for the destination that was approved (same surface and target). A
    file is spent once; ``key`` (the upload's own id) makes a retry of the
    same upload succeed again instead of being refused as already used.
    """
    key = (str(key)[:MAX_KEY_CHARS] if key else None) or None
    conn = connect()
    try:
        with write_txn(conn):
            row = _fetch(conn, approval_id)
            if row is None or row.requester_user_id != _user_id(principal):
                raise UploadApprovalNotFound("no such upload approval")
            status = row.live_status
            if status != APPROVED:
                raise UploadApprovalForbidden(f"this upload is {status}, not approved")
            if row.surface != surface or row.target != _target(target):
                raise UploadApprovalForbidden("this approval is for a different upload destination")
            files = [dict(f) for f in row.files]
            match = None
            for f in files:
                if f["name"] == name and f["size"] == size:
                    if f.get("used") and key and f.get("key") == key:
                        return row
                    if not f.get("used") and match is None:
                        match = f
            if match is None:
                raise UploadApprovalForbidden(
                    f"{name} is not an approved file of this upload, or was already uploaded"
                )
            match["used"] = True
            match["key"] = key
            conn.execute(
                "UPDATE upload_approvals SET files = ? WHERE id = ?",
                (json.dumps(files), approval_id),
            )
            done = _fetch(conn, approval_id)
    finally:
        conn.close()
    assert done is not None
    return done


def pending(limit: int = 100) -> List[UploadApproval]:
    """Unanswered, unexpired requests, oldest first (for Needs you)."""
    conn = connect()
    try:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM upload_approvals WHERE status = ? AND expires_at > ? "
            "ORDER BY created_at LIMIT ?",
            (PENDING, time.time(), int(limit)),
        ).fetchall()
    finally:
        conn.close()
    return [r for r in (_row(x) for x in rows) if r is not None]
