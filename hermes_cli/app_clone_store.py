"""Provenance table (``app_clones``) and private Evidence store for ``hermes app clone``.

* ``app_clones`` lives in SQLite WAL at ``$HERMES_HOME/state/app_clones.db``
  (same cross-process SQLite WAL pattern as ``work_queue.py`` and ``projects_db.py``).
* Raw Evidence lives in ``$HERMES_HOME/clones/<clone_id>/raw/`` with mode
  ``0o700`` (files ``0o600``), readable only by the service and **never**
  inside an app repo (``$HERMES_HOME/tools/<slug>``).
* Derived artifacts (analysis summaries, Phase 2 ``spec/`` and ``compare/``
  reports) live alongside ``raw/`` under ``$HERMES_HOME/clones/<clone_id>/``
  and survive raw-capture retention cleanup.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from hermes_cli.sqlite_util import add_column_if_missing, write_txn
from hermes_constants import get_hermes_home

CLONE_STATUSES = (
    "pending_approval",
    "approved",
    "declined",
    "capturing",
    "captured",
    "analyzing",
    "analyzed",
    "failed",
    "expired",
)
LOGIN_METHODS = ("none", "credentials", "har_upload")
APPROVER_ROLES = frozenset({"owner", "admin"})
ARTIFACT_BUCKETS = ("derived", "spec", "compare")

_CLONE_ID_RE = re.compile(r"^clone_[0-9a-f]{12,32}$")
_SAFE_REL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,180}$")

# Sensitive header names & JSON key patterns redacted beyond REA's built-in redaction
_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "x-access-token",
        "x-csrf-token",
        "x-xsrf-token",
        "x-session-token",
        "x-session-id",
        "x-secret",
        "api-key",
        "apikey",
    }
)
_SENSITIVE_KEY_RE = re.compile(
    r"(^|[_-])(password|passwd|secret|token|api[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|id[_-]?token|session[_-]?id|csrf|xsrf|cookie|"
    r"private[_-]?key|client[_-]?secret|auth[_-]?header)($|[_-])",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_SECRET_PREFIX_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
REDACTED = "[REDACTED]"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_clones (
    id TEXT PRIMARY KEY,
    project TEXT,
    requester TEXT NOT NULL,
    source_urls TEXT NOT NULL,
    allowed_origins TEXT NOT NULL,
    permission_statement TEXT NOT NULL,
    confirmed_by TEXT,
    confirmed_at TEXT,
    login_method TEXT NOT NULL DEFAULT 'none',
    rea_version TEXT,
    evidence_digests TEXT NOT NULL DEFAULT '{}',
    target_app_slug TEXT,
    target_hosting TEXT,
    status TEXT NOT NULL DEFAULT 'pending_approval',
    error TEXT,
    notification_id TEXT,
    queue_unit_id TEXT,
    raw_purged_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_clones_status ON app_clones(status);
CREATE INDEX IF NOT EXISTS idx_app_clones_project ON app_clones(project);
CREATE INDEX IF NOT EXISTS idx_app_clones_requester ON app_clones(requester);
"""


def _utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _new_clone_id() -> str:
    return f"clone_{secrets.token_hex(8)}"


def _validate_clone_id(clone_id: str) -> str:
    if not isinstance(clone_id, str) or not _CLONE_ID_RE.fullmatch(clone_id):
        raise ValueError(f"Invalid clone_id: {clone_id!r}")
    return clone_id


def _validate_rel_name(name: str) -> Path:
    if not isinstance(name, str) or not _SAFE_REL_NAME_RE.fullmatch(name):
        raise ValueError(f"Invalid artifact name: {name!r}")
    rel = Path(name)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"Artifact name escapes store: {name!r}")
    return rel


def app_clones_db_path(hermes_home: Optional[Path] = None) -> Path:
    """Default SQLite DB path for ``app_clones``."""
    base = Path(hermes_home) if hermes_home is not None else Path(get_hermes_home())
    return base / "state" / "app_clones.db"


def clones_store_root(hermes_home: Optional[Path] = None) -> Path:
    """Default private Evidence store root (``$HERMES_HOME/clones``)."""
    base = Path(hermes_home) if hermes_home is not None else Path(get_hermes_home())
    return base / "clones"


@dataclass
class AppCloneRecord:
    id: str
    project: Optional[str]
    requester: str
    source_urls: List[str]
    allowed_origins: List[str]
    permission_statement: str
    confirmed_by: Optional[str]
    confirmed_at: Optional[str]
    login_method: str
    rea_version: Optional[str]
    evidence_digests: Dict[str, str]
    target_app_slug: Optional[str]
    target_hosting: Optional[str]
    status: str
    created_at: str
    updated_at: str
    error: Optional[str] = None
    notification_id: Optional[str] = None
    queue_unit_id: Optional[str] = None
    raw_purged_at: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "requester": self.requester,
            "source_urls": list(self.source_urls),
            "allowed_origins": list(self.allowed_origins),
            "permission_statement": self.permission_statement,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": self.confirmed_at,
            "login_method": self.login_method,
            "rea_version": self.rea_version,
            "evidence_digests": dict(self.evidence_digests),
            "target_app_slug": self.target_app_slug,
            "target_hosting": self.target_hosting,
            "status": self.status,
            "error": self.error,
            "notification_id": self.notification_id,
            "queue_unit_id": self.queue_unit_id,
            "raw_purged_at": self.raw_purged_at,
            "metadata": dict(self.metadata),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class AppCloneStore:
    """SQLite WAL store for the ``app_clones`` provenance table."""

    def __init__(self, db_path: Optional[Path] = None, *, hermes_home: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path is not None else app_clones_db_path(hermes_home)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(_SCHEMA_SQL)
            add_column_if_missing(conn, "app_clones", "metadata_json", "metadata_json TEXT NOT NULL DEFAULT '{}'")
        finally:
            conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> AppCloneRecord:
        return AppCloneRecord(
            id=row["id"],
            project=row["project"],
            requester=row["requester"],
            source_urls=json.loads(row["source_urls"] or "[]"),
            allowed_origins=json.loads(row["allowed_origins"] or "[]"),
            permission_statement=row["permission_statement"],
            confirmed_by=row["confirmed_by"],
            confirmed_at=row["confirmed_at"],
            login_method=row["login_method"],
            rea_version=row["rea_version"],
            evidence_digests=json.loads(row["evidence_digests"] or "{}"),
            target_app_slug=row["target_app_slug"],
            target_hosting=row["target_hosting"],
            status=row["status"],
            error=row["error"],
            notification_id=row["notification_id"],
            queue_unit_id=row["queue_unit_id"],
            raw_purged_at=row["raw_purged_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create(
        self,
        *,
        requester: str,
        source_urls: Sequence[str],
        allowed_origins: Sequence[str],
        permission_statement: str,
        project: Optional[str] = None,
        login_method: str = "none",
        target_app_slug: Optional[str] = None,
        target_hosting: Optional[str] = None,
        notification_id: Optional[str] = None,
        metadata: Optional[Mapping[str, Any]] = None,
    ) -> AppCloneRecord:
        if not requester or not requester.strip():
            raise ValueError("requester is required")
        if not source_urls:
            raise ValueError("at least one source_url is required")
        if not allowed_origins:
            raise ValueError("at least one allowed_origin is required")
        if not permission_statement or not permission_statement.strip():
            raise ValueError("permission_statement is required")
        if login_method not in LOGIN_METHODS:
            raise ValueError(f"login_method must be one of {LOGIN_METHODS}")
        if target_hosting is not None and target_hosting not in ("local", "external"):
            raise ValueError("target_hosting must be 'local' or 'external'")

        clone_id = _new_clone_id()
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                conn.execute(
                    """
                    INSERT INTO app_clones (
                        id, project, requester, source_urls, allowed_origins,
                        permission_statement, login_method, target_app_slug,
                        target_hosting, status, notification_id, metadata_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?)
                    """,
                    (
                        clone_id,
                        project,
                        requester.strip(),
                        json.dumps(list(source_urls)),
                        json.dumps(list(allowed_origins)),
                        permission_statement.strip(),
                        login_method,
                        target_app_slug,
                        target_hosting,
                        notification_id,
                        json.dumps(dict(metadata or {})),
                        now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def get(self, clone_id: str) -> Optional[AppCloneRecord]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row) if row is not None else None
        finally:
            conn.close()

    def list(
        self,
        *,
        project: Optional[str] = None,
        requester: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[AppCloneRecord]:
        clauses: List[str] = []
        params: List[Any] = []
        if project is not None:
            clauses.append("project = ?")
            params.append(project)
        if requester is not None:
            clauses.append("requester = ?")
            params.append(requester)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM app_clones {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._row_to_record(r) for r in rows]
        finally:
            conn.close()

    def approve(self, clone_id: str, *, confirmed_by: str, role: str) -> AppCloneRecord:
        """Approve a pending clone. Only ``owner`` or ``admin`` may approve."""
        if role not in APPROVER_ROLES:
            raise PermissionError(
                f"Only owner or admin can approve a clone (got role={role!r})."
            )
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if row["status"] != "pending_approval":
                    raise ValueError(
                        f"Clone {clone_id!r} is in status {row['status']!r}, expected 'pending_approval'"
                    )
                conn.execute(
                    """
                    UPDATE app_clones
                    SET status = 'approved', confirmed_by = ?, confirmed_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (confirmed_by, now, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def decline(
        self,
        clone_id: str,
        *,
        confirmed_by: str,
        role: str,
        reason: Optional[str] = None,
    ) -> AppCloneRecord:
        """Decline a pending clone. Only ``owner`` or ``admin`` may decline."""
        if role not in APPROVER_ROLES:
            raise PermissionError(
                f"Only owner or admin can decline a clone (got role={role!r})."
            )
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if row["status"] != "pending_approval":
                    raise ValueError(
                        f"Clone {clone_id!r} is in status {row['status']!r}, expected 'pending_approval'"
                    )
                conn.execute(
                    """
                    UPDATE app_clones
                    SET status = 'declined', confirmed_by = ?, confirmed_at = ?,
                        error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (confirmed_by, now, reason, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def update_status(
        self,
        clone_id: str,
        status: str,
        *,
        error: Optional[str] = None,
        clear_error: bool = False,
        rea_version: Optional[str] = None,
        queue_unit_id: Optional[str] = None,
        notification_id: Optional[str] = None,
    ) -> AppCloneRecord:
        if status not in CLONE_STATUSES:
            raise ValueError(f"Invalid status {status!r}; expected one of {CLONE_STATUSES}")
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if clear_error and error is None:
                    conn.execute(
                        """
                        UPDATE app_clones
                        SET status = ?,
                            error = NULL,
                            rea_version = COALESCE(?, rea_version),
                            queue_unit_id = COALESCE(?, queue_unit_id),
                            notification_id = COALESCE(?, notification_id),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (status, rea_version, queue_unit_id, notification_id, now, clone_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE app_clones
                        SET status = ?,
                            error = COALESCE(?, error),
                            rea_version = COALESCE(?, rea_version),
                            queue_unit_id = COALESCE(?, queue_unit_id),
                            notification_id = COALESCE(?, notification_id),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (status, error, rea_version, queue_unit_id, notification_id, now, clone_id),
                    )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def claim_approved_for_capture(
        self,
        clone_id: str,
        *,
        queue_unit_id: str,
    ) -> AppCloneRecord:
        """Atomically transition an ``approved`` clone to ``capturing``.

        Serialized via SQLite ``BEGIN IMMEDIATE`` so a concurrent origin edit
        (which resets status to ``pending_approval``) cannot race with capture
        startup.
        """
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                cur = conn.execute(
                    """
                    UPDATE app_clones
                    SET status = 'capturing',
                        error = NULL,
                        queue_unit_id = ?,
                        updated_at = ?
                    WHERE id = ? AND status = 'approved' AND confirmed_by IS NOT NULL
                    """,
                    (queue_unit_id, now, clone_id),
                )
                if cur.rowcount != 1:
                    row = conn.execute(
                        "SELECT status FROM app_clones WHERE id = ?", (clone_id,)
                    ).fetchone()
                    if row is None:
                        raise KeyError(f"Clone {clone_id!r} not found")
                    raise ValueError(
                        f"Clone {clone_id!r} is no longer in 'approved' state "
                        f"(status={row['status']!r})."
                    )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def mark_failed_if_approved(
        self,
        clone_id: str,
        *,
        error: str,
        expected_confirmed_at: Optional[str] = None,
        expected_updated_at: Optional[str] = None,
    ) -> bool:
        """Atomically mark a still-approved clone ``failed`` if it has not been edited, retried, or started.

        Returns True iff the row was transitioned from ``approved`` to ``failed``.
        """
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                clauses = ["id = ?", "status = 'approved'"]
                params: List[Any] = [error, now, clone_id]
                if expected_confirmed_at is not None:
                    clauses.append("confirmed_at = ?")
                    params.append(expected_confirmed_at)
                if expected_updated_at is not None:
                    clauses.append("updated_at = ?")
                    params.append(expected_updated_at)
                cur = conn.execute(
                    f"""
                    UPDATE app_clones
                    SET status = 'failed',
                        error = ?,
                        updated_at = ?
                    WHERE {' AND '.join(clauses)}
                    """,
                    tuple(params),
                )
                return cur.rowcount == 1
        finally:
            conn.close()

    def set_notification_id(self, clone_id: str, notification_id: str) -> AppCloneRecord:
        """Record ``notification_id`` without overwriting the clone's current ``status``."""
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                conn.execute(
                    "UPDATE app_clones SET notification_id = ?, updated_at = ? WHERE id = ?",
                    (notification_id, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def requeue_failed(
        self,
        clone_id: str,
        *,
        requested_by: str,
    ) -> AppCloneRecord:
        """Transition a previously approved ``failed`` clone back to ``approved`` for retry."""
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if row["status"] != "failed":
                    raise ValueError(
                        f"Clone {clone_id!r} is in status {row['status']!r}; only 'failed' clones can be retried"
                    )
                if not row["confirmed_by"]:
                    raise ValueError(f"Clone {clone_id!r} has not been approved and cannot be retried")
                meta = json.loads(row["metadata_json"] or "{}")
                meta["retry_count"] = int(meta.get("retry_count") or 0) + 1
                meta["last_retry_by"] = requested_by
                meta["last_retry_at"] = now
                conn.execute(
                    """
                    UPDATE app_clones
                    SET status = 'approved',
                        error = NULL,
                        metadata_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (json.dumps(meta, sort_keys=True), now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def update_allowed_origins(
        self,
        clone_id: str,
        *,
        allowed_origins: Sequence[str],
        updated_by: str,
    ) -> AppCloneRecord:
        """Update ``allowed_origins`` and reset approval back to ``pending_approval``."""
        norm = [str(o).strip() for o in allowed_origins if str(o).strip()]
        if not norm:
            raise ValueError("allowed_origins must be non-empty")
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if row["status"] in ("capturing", "analyzing"):
                    raise ValueError(
                        f"Clone {clone_id!r} is currently {row['status']!r}; wait for it to finish before editing origins"
                    )
                meta = json.loads(row["metadata_json"] or "{}")
                meta["origins_updated_by"] = updated_by
                meta["origins_updated_at"] = now
                conn.execute(
                    """
                    UPDATE app_clones
                    SET allowed_origins = ?,
                        status = 'pending_approval',
                        confirmed_by = NULL,
                        confirmed_at = NULL,
                        error = NULL,
                        metadata_json = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (json.dumps(norm), json.dumps(meta, sort_keys=True), now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def record_evidence_digest(
        self,
        clone_id: str,
        artifact_key: str,
        sha256_hex: str,
    ) -> AppCloneRecord:
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT evidence_digests FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                digests = json.loads(row["evidence_digests"] or "{}")
                digests[artifact_key] = sha256_hex
                conn.execute(
                    "UPDATE app_clones SET evidence_digests = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(digests, sort_keys=True), now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def set_project(
        self,
        clone_id: str,
        project: str,
        *,
        only_if_unset: bool = False,
    ) -> AppCloneRecord:
        """Link a clone record to a project slug."""
        slug = (project or "").strip()
        if not slug:
            raise ValueError("project must be non-empty")
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT id, project FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                if only_if_unset and row["project"] and str(row["project"]).strip():
                    full_row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                    return self._row_to_record(full_row)
                conn.execute(
                    "UPDATE app_clones SET project = ?, updated_at = ? WHERE id = ?",
                    (slug, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def set_target_app(
        self,
        clone_id: str,
        slug: str,
        hosting: Optional[str] = None,
    ) -> AppCloneRecord:
        if hosting is not None and hosting not in ("local", "external"):
            raise ValueError("hosting must be 'local' or 'external'")
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT id FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                conn.execute(
                    """
                    UPDATE app_clones
                    SET target_app_slug = ?,
                        target_hosting = COALESCE(?, target_hosting),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (slug, hosting, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def mark_raw_purged(self, clone_id: str, purged_at: Optional[str] = None) -> AppCloneRecord:
        now = purged_at or _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT id FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                conn.execute(
                    "UPDATE app_clones SET raw_purged_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def update_metadata(self, clone_id: str, patch: Mapping[str, Any]) -> AppCloneRecord:
        """Merge *patch* into ``metadata_json`` (extension hook for Phase 2 spec/compare)."""
        now = _utc_now_iso()
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT metadata_json FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                meta = json.loads(row["metadata_json"] or "{}")
                meta.update(dict(patch))
                conn.execute(
                    "UPDATE app_clones SET metadata_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(meta, sort_keys=True), now, clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def add_link_override(self, clone_id: str, override: Mapping[str, Any]) -> AppCloneRecord:
        """Record a person-approved link replacement, superseding one for the same target and screen."""
        key = (override["target"], override.get("screen"))
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT metadata_json FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                meta = json.loads(row["metadata_json"] or "{}")
                kept = [
                    o for o in meta.get("link_overrides") or [] if (o.get("target"), o.get("screen")) != key
                ]
                meta["link_overrides"] = [*kept, dict(override)]
                conn.execute(
                    "UPDATE app_clones SET metadata_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(meta, sort_keys=True), _utc_now_iso(), clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()

    def replace_link_overrides(self, clone_id: str, overrides: Sequence[Mapping[str, Any]]) -> AppCloneRecord:
        """Record decisions that apply on every screen, superseding all earlier ones for the same targets."""
        targets = {o["target"] for o in overrides}
        conn = self._connect()
        try:
            with write_txn(conn):
                row = conn.execute("SELECT metadata_json FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
                if row is None:
                    raise KeyError(f"Clone {clone_id!r} not found")
                meta = json.loads(row["metadata_json"] or "{}")
                kept = [o for o in meta.get("link_overrides") or [] if o.get("target") not in targets]
                meta["link_overrides"] = [*kept, *(dict(o) for o in overrides)]
                conn.execute(
                    "UPDATE app_clones SET metadata_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(meta, sort_keys=True), _utc_now_iso(), clone_id),
                )
            row = conn.execute("SELECT * FROM app_clones WHERE id = ?", (clone_id,)).fetchone()
            return self._row_to_record(row)
        finally:
            conn.close()


# ── Evidence format helpers (REA spike gotchas) ──────────────────────────────


def unwrap_evidence_record(payload: Any) -> Dict[str, Any]:
    """Unwrap an REA Evidence *bundle* (``{records: [...]}``) into a single *record*.

    ``rea --evidence_output`` writes a bundle, while ``export-web-scripts`` and
    ``environment-build`` expect a single top-level Evidence record.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("Evidence payload must be a JSON object")
    records = payload.get("records")
    if isinstance(records, list):
        if not records:
            raise ValueError("Evidence bundle contains no records")
        first = records[0]
        if not isinstance(first, Mapping):
            raise ValueError("First entry in Evidence bundle records is not an object")
        return dict(first)
    return dict(payload)


def extract_routes_and_endpoints(js_analysis_payload: Mapping[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """Extract routes and API endpoints from ``analyze-javascript-application`` Evidence.

    Handles REA spike gotcha #4: ``javascript-routes`` view can return empty on
    React Router bundles even when ``graph.nodes`` contains all endpoint nodes.
    """
    record = unwrap_evidence_record(js_analysis_payload)
    norm = record.get("normalized_result") if isinstance(record.get("normalized_result"), Mapping) else record
    graph = norm.get("graph") if isinstance(norm, Mapping) else None
    nodes = graph.get("nodes") if isinstance(graph, Mapping) else []

    routes: List[Dict[str, Any]] = []
    endpoints: List[Dict[str, Any]] = []
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, Mapping):
                continue
            if node.get("kind") != "endpoint":
                continue
            endpoint_kind = (node.get("endpoint_kind") or "").lower()
            entry = {
                "id": node.get("id"),
                "path": node.get("path") or node.get("value") or node.get("label"),
                "method": node.get("method"),
                "endpoint_kind": endpoint_kind or "unknown",
                "mechanism": node.get("mechanism"),
                "evidence_id": record.get("evidence_id"),
            }
            if endpoint_kind == "route":
                routes.append(entry)
            else:
                endpoints.append(entry)
    return {"routes": routes, "endpoints": endpoints}


def _redact_string(text: str) -> str:
    out = _BEARER_RE.sub(f"Bearer {REDACTED}", text)
    out = _JWT_RE.sub(REDACTED, out)
    out = _SECRET_PREFIX_RE.sub(REDACTED, out)
    return out


def redact_evidence(data: Any) -> Any:
    """Recursively redact custom auth headers, tokens, cookies, and secret-named fields.

    Runs on any Evidence or derived summary before it leaves the private store.
    """
    if isinstance(data, str):
        return _redact_string(data)
    if isinstance(data, list):
        out_list = []
        for item in data:
            # Handle HAR/CDP header arrays: {"name": "X-Api-Key", "value": "..."}
            if (
                isinstance(item, Mapping)
                and isinstance(item.get("name"), str)
                and "value" in item
                and (
                    item["name"].strip().lower() in _SENSITIVE_HEADER_KEYS
                    or _SENSITIVE_KEY_RE.search(item["name"])
                )
            ):
                redacted_item = dict(item)
                redacted_item["value"] = REDACTED
                out_list.append(redacted_item)
            else:
                out_list.append(redact_evidence(item))
        return out_list
    if isinstance(data, Mapping):
        out_dict: Dict[str, Any] = {}
        for k, v in data.items():
            key_str = str(k)
            key_lower = key_str.strip().lower()
            if key_lower in _SENSITIVE_HEADER_KEYS or _SENSITIVE_KEY_RE.search(key_str):
                out_dict[key_str] = REDACTED
            else:
                out_dict[key_str] = redact_evidence(v)
        return out_dict
    return data


# ── Private Evidence Store ───────────────────────────────────────────────────


class EvidenceStore:
    """Private filesystem store at ``$HERMES_HOME/clones/<clone_id>/``.

    Never writes inside ``$HERMES_HOME/tools/<slug>`` (app repos).
    Enforces ``0o700`` directories and ``0o600`` files.
    """

    def __init__(self, root: Optional[Path] = None, *, hermes_home: Optional[Path] = None):
        base_home = Path(hermes_home) if hermes_home is not None else Path(get_hermes_home())
        self.root = (Path(root) if root is not None else clones_store_root(base_home)).resolve()
        tools_dir = (base_home / "tools").resolve()
        if self.root == tools_dir or tools_dir in self.root.parents:
            raise ValueError(
                f"EvidenceStore root {self.root} must never be inside app repos ({tools_dir})."
            )

    def _ensure_private_dir(self, path: Path) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
        return path

    def clone_dir(self, clone_id: str) -> Path:
        _validate_clone_id(clone_id)
        self._ensure_private_dir(self.root)
        cdir = (self.root / clone_id).resolve()
        if self.root not in cdir.parents:
            raise ValueError(f"Clone directory escapes EvidenceStore root: {clone_id!r}")
        return self._ensure_private_dir(cdir)

    def _write_bytes(self, target: Path, payload: bytes) -> Tuple[Path, str]:
        self._ensure_private_dir(target.parent)
        digest = hashlib.sha256(payload).hexdigest()
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(6)}.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            view = memoryview(payload)
            written = 0
            while written < len(view):
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise OSError("short write while persisting clone artifact")
                written += n
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        else:
            os.close(fd)
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target, digest

    def write_raw(self, clone_id: str, name: str, data: bytes | str) -> Tuple[Path, str]:
        """Write raw capture evidence into ``<clone_id>/raw/<name>`` (mode 0600)."""
        rel = _validate_rel_name(name)
        raw_dir = self._ensure_private_dir(self.clone_dir(clone_id) / "raw")
        target = (raw_dir / rel).resolve()
        if raw_dir not in target.parents:
            raise ValueError(f"Raw artifact escapes raw/ dir: {name!r}")
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        return self._write_bytes(target, payload)

    def write_raw_json(self, clone_id: str, name: str, obj: Any) -> Tuple[Path, str]:
        return self.write_raw(clone_id, name, json.dumps(obj, indent=2, sort_keys=True))

    def read_raw(self, clone_id: str, name: str) -> bytes:
        rel = _validate_rel_name(name)
        raw_dir = (self.clone_dir(clone_id) / "raw").resolve()
        target = (raw_dir / rel).resolve()
        if raw_dir not in target.parents:
            raise ValueError(f"Raw artifact escapes raw/ dir: {name!r}")
        return target.read_bytes()

    def read_raw_json(self, clone_id: str, name: str) -> Any:
        return json.loads(self.read_raw(clone_id, name).decode("utf-8"))

    def raw_path(self, clone_id: str, name: str) -> Path:
        rel = _validate_rel_name(name)
        raw_dir = self._ensure_private_dir(self.clone_dir(clone_id) / "raw")
        target = (raw_dir / rel).resolve()
        if raw_dir not in target.parents:
            raise ValueError(f"Raw artifact escapes raw/ dir: {name!r}")
        return target

    def write_artifact(
        self,
        clone_id: str,
        bucket: Literal["derived", "spec", "compare"],
        name: str,
        data: bytes | str,
    ) -> Tuple[Path, str]:
        """Write a retained derived/spec/compare artifact (survives raw retention purge)."""
        if bucket not in ARTIFACT_BUCKETS:
            raise ValueError(f"bucket must be one of {ARTIFACT_BUCKETS}")
        rel = _validate_rel_name(name)
        bdir = self._ensure_private_dir(self.clone_dir(clone_id) / bucket)
        target = (bdir / rel).resolve()
        if bdir not in target.parents:
            raise ValueError(f"Artifact escapes {bucket}/ dir: {name!r}")
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        return self._write_bytes(target, payload)

    def write_artifact_json(
        self,
        clone_id: str,
        bucket: Literal["derived", "spec", "compare"],
        name: str,
        obj: Any,
    ) -> Tuple[Path, str]:
        return self.write_artifact(clone_id, bucket, name, json.dumps(obj, indent=2, sort_keys=True))

    def read_artifact(
        self,
        clone_id: str,
        bucket: Literal["derived", "spec", "compare"],
        name: str,
    ) -> bytes:
        if bucket not in ARTIFACT_BUCKETS:
            raise ValueError(f"bucket must be one of {ARTIFACT_BUCKETS}")
        rel = _validate_rel_name(name)
        bdir = (self.clone_dir(clone_id) / bucket).resolve()
        target = (bdir / rel).resolve()
        if bdir not in target.parents:
            raise ValueError(f"Artifact escapes {bucket}/ dir: {name!r}")
        return target.read_bytes()

    def read_artifact_json(
        self,
        clone_id: str,
        bucket: Literal["derived", "spec", "compare"],
        name: str,
    ) -> Any:
        return json.loads(self.read_artifact(clone_id, bucket, name).decode("utf-8"))

    def list_artifacts(self, clone_id: str, bucket: Optional[str] = None) -> List[str]:
        cdir = self.clone_dir(clone_id)
        buckets = (bucket,) if bucket is not None else ("raw", *ARTIFACT_BUCKETS)
        found: List[str] = []
        for b in buckets:
            bdir = cdir / b
            if not bdir.is_dir():
                continue
            for p in sorted(bdir.rglob("*")):
                if p.is_file():
                    found.append(f"{b}/{p.relative_to(bdir).as_posix()}")
        return found

    def purge_expired_raw(
        self,
        store: AppCloneStore,
        retention_days: int,
        *,
        now: Optional[float] = None,
    ) -> List[str]:
        """Delete ``raw/`` directories older than *retention_days*; keep derived/spec/compare."""
        cutoff = (now if now is not None else time.time()) - max(0, int(retention_days)) * 86400.0
        purged: List[str] = []
        if not self.root.is_dir():
            return purged
        for entry in sorted(self.root.iterdir()):
            if not entry.is_dir() or not _CLONE_ID_RE.fullmatch(entry.name):
                continue
            raw_dir = entry / "raw"
            if not raw_dir.is_dir():
                continue
            mtimes = [raw_dir.stat().st_mtime]
            for f in raw_dir.rglob("*"):
                try:
                    mtimes.append(f.stat().st_mtime)
                except OSError:
                    continue
            if max(mtimes) <= cutoff:
                shutil.rmtree(raw_dir)
                purged.append(entry.name)
                if store.get(entry.name) is not None:
                    store.mark_raw_purged(entry.name)
        return purged


def extract_blocked_third_party_origins(
    evidence_payload: Any,
    allowed_origins: Sequence[str],
) -> List[Dict[str, Any]]:
    """Identify third-party origins blocked by capture egress policy and mark them ``unknown``.

    Walks network transactions / events / failed requests in captured Evidence.
    Any HTTP(S) URL whose origin is NOT in *allowed_origins* (e.g., CDNs, fonts,
    analytics) is recorded with ``status: "unknown"`` so downstream spec
    generation never silently drops third-party dependencies.
    """
    from urllib.parse import urlparse
    from hermes_cli.app_clone_safety import normalize_origin

    allowed = {normalize_origin(o) for o in allowed_origins}
    by_origin: Dict[str, Dict[str, Any]] = {}

    def _record_url(url: str, *, failed: bool = False) -> None:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return
        try:
            orig = normalize_origin(url)
        except Exception:
            return
        if orig in allowed:
            return
        entry = by_origin.setdefault(
            orig,
            {
                "origin": orig,
                "status": "unknown",
                "reason": "blocked_by_capture_egress_policy",
                "request_count": 0,
                "failed_count": 0,
                "sample_urls": [],
            },
        )
        entry["request_count"] += 1
        if failed:
            entry["failed_count"] += 1
        if len(entry["sample_urls"]) < 3:
            parsed = urlparse(url)
            clean_url = f"{orig}{parsed.path}"
            if clean_url not in entry["sample_urls"]:
                entry["sample_urls"].append(clean_url)

    def _walk(obj: Any) -> None:
        if isinstance(obj, Mapping):
            u = obj.get("url") or obj.get("request_url")
            if isinstance(u, str) and u.startswith(("http://", "https://")):
                failed = bool(
                    obj.get("error")
                    or obj.get("failure")
                    or obj.get("error_text")
                    or obj.get("status") in (0, None)
                    and (obj.get("kind") == "network" or obj.get("method"))
                )
                _record_url(u, failed=failed)
            for v in obj.values():
                if isinstance(v, (Mapping, list)):
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (Mapping, list)):
                    _walk(item)

    _walk(unwrap_evidence_record(evidence_payload))
    return sorted(by_origin.values(), key=lambda x: x["origin"])
