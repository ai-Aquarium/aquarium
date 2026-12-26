"""Box-wide work queue with priorities (SQLite WAL, cross-process).

Every piece of work that makes the agent think — chat turns, project cards,
cron jobs, triage runs, system jobs — acquires a slot here before starting.
Slots are shared box-wide across all profiles and processes via a single
SQLite database at ``<box root>/state/work_queue.db``.

Settings live under ``work_queue:`` in ``<box root>/config.yaml`` (no new
non-secret ``HERMES_*`` env vars).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as _dt
import json
import logging
import os
import random
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml

from hermes_cli.sqlite_util import write_txn
from hermes_constants import get_default_hermes_root

_log = logging.getLogger(__name__)

VALID_KINDS = ("chat", "card", "cron", "triage", "system", "build", "capture")
VALID_ROLES = ("owner", "admin", "member", "viewer")
DEFAULT_RESOURCE = "model"

MIN_PRIORITY = 1
MAX_PRIORITY = 5
MIN_CAPACITY = 1
MAX_CAPACITY = 20
MIN_AGING_MINUTES = 1
MAX_AGING_MINUTES = 60

MAX_WAITING = 200
HEARTBEAT_INTERVAL_S = 30.0
HEARTBEAT_TIMEOUT_S = 120.0
POLL_INTERVAL_S = 0.2
WAKE_CHECK_STEP_S = 0.05
COMPLETED_RETENTION_S = 24 * 3600.0

DEFAULT_ROLE_PRIORITY: Dict[str, int] = {
    "owner": 1,
    "admin": 2,
    "member": 3,
    "viewer": 4,
}

DEFAULT_WORK_QUEUE_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "max_running": 4,
    "aging_minutes": 5,
    "role_priority": dict(DEFAULT_ROLE_PRIORITY),
    "system_priority": 5,
    "resources": {
        "model": {"max_running": 4},
        "app-build": {"max_running": 1},
        "web-capture": {"max_running": 1},
    },
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS work_units (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    kind TEXT NOT NULL,
    resource TEXT NOT NULL DEFAULT 'model',
    watched INTEGER NOT NULL DEFAULT 0,
    profile TEXT NOT NULL DEFAULT 'default',
    user_id TEXT,
    role TEXT,
    priority INTEGER NOT NULL,
    priority_set_by TEXT,
    title TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '{}',
    enqueued_at REAL NOT NULL,
    started_at REAL,
    ended_at REAL,
    pid INTEGER,
    pid_start REAL,
    heartbeat_at REAL NOT NULL,
    resume_boost INTEGER NOT NULL DEFAULT 0,
    cancelled_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_work_units_state ON work_units(state);
CREATE INDEX IF NOT EXISTS idx_work_units_ended_at ON work_units(ended_at);
"""


# ── Resource registry ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ResourceSpec:
    """Definition of a named limited resource managed by the work queue."""

    name: str
    label_key: str
    default_max_running: int
    label: str = ""


_RESOURCE_LOCK = threading.Lock()
_RESOURCES: Dict[str, ResourceSpec] = {}


def register_resource(
    name: str,
    *,
    label_key: str,
    default_max_running: int = 1,
    label: str = "",
) -> ResourceSpec:
    """Register (or update) a named queue resource.

    Future subsystems add a new queued resource by calling this function;
    no UI code changes are required because ``GET /api/work-queue`` enumerates
    the registry dynamically.
    """
    clean = str(name or "").strip().lower()
    if not clean or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in clean):
        raise ValueError(f"invalid resource name {name!r}")
    if not (isinstance(default_max_running, int) and not isinstance(default_max_running, bool)) or not (
        MIN_CAPACITY <= default_max_running <= MAX_CAPACITY
    ):
        raise ValueError(
            f"default_max_running must be an integer between {MIN_CAPACITY} and {MAX_CAPACITY}"
        )
    spec = ResourceSpec(
        name=clean,
        label_key=str(label_key or f"queue.resource.{clean}"),
        default_max_running=int(default_max_running),
        label=str(label or clean),
    )
    with _RESOURCE_LOCK:
        _RESOURCES[clean] = spec
    return spec


def get_resource(name: str) -> Optional[ResourceSpec]:
    """Return the registered ``ResourceSpec`` for ``name``, or ``None``."""
    clean = str(name or "").strip().lower()
    with _RESOURCE_LOCK:
        return _RESOURCES.get(clean)


def list_resources() -> List[ResourceSpec]:
    """Return all registered resources in registration order."""
    with _RESOURCE_LOCK:
        return list(_RESOURCES.values())


def _normalize_resource_name(name: Optional[str]) -> str:
    clean = str(name).strip().lower() if name is not None and str(name).strip() else DEFAULT_RESOURCE
    with _RESOURCE_LOCK:
        if clean not in _RESOURCES:
            raise ValueError(
                f"unknown work queue resource {name!r}; registered: {', '.join(_RESOURCES)}"
            )
    return clean


# Built-in resources
register_resource("model", label_key="queue.resource.model", default_max_running=4, label="Model work")
register_resource("app-build", label_key="queue.resource.appBuild", default_max_running=1, label="App builds")
register_resource("web-capture", label_key="queue.resource.webCapture", default_max_running=1, label="Web capture")


# ── Public types & exceptions ────────────────────────────────────────────────


@dataclass
class WorkSpec:
    kind: str  # "chat" | "card" | "cron" | "triage" | "system" | "build" | "capture"
    profile: str
    title: str
    ref: dict
    user_id: Optional[str] = None
    role: Optional[str] = None  # owner | admin | member | viewer | None -> system
    watched: bool = False
    priority: Optional[int] = None  # None -> role default / system_priority
    resource: str = DEFAULT_RESOURCE


@dataclass
class QueuePosition:
    position: int  # 1-based place among waiting units for this resource
    ahead: int  # waiting units ahead of this one for this resource
    waiting: int
    running: int
    capacity: int
    resource: str = DEFAULT_RESOURCE


class QueueCancelled(Exception):
    """Raised when a waiting unit is cancelled by the caller or an admin."""

    def __init__(
        self,
        message: str = "Work unit was cancelled",
        *,
        by_user: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.by_user: Optional[str] = by_user


class QueueFull(Exception):
    """Raised when the queue already has MAX_WAITING (200) waiting units."""


class NotWaiting(Exception):
    """Raised when an admin action targets a unit that is no longer waiting."""


# ── Contextvar & process-local coordination ──────────────────────────────────

_CURRENT_SLOTS: contextvars.ContextVar[Optional[Dict[str, "WorkSlot"]]] = contextvars.ContextVar(
    "hermes_work_queue_slots", default=None
)

_WAKE_COND = threading.Condition()
_WAKE_SEQ = 0

_CONFIG_WRITE_LOCK = threading.Lock()
_CONFIG_CACHE_LOCK = threading.Lock()
_CONFIG_CACHE: Dict[str, Tuple[int, int, int, Dict[str, Any]]] = {}

_INITIALIZED_DBS_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()

_HEARTBEAT_LOCK = threading.Lock()
# Maps unit_id -> db_path string for slots owned by this process.
_ACTIVE_SLOTS: Dict[str, Path] = {}
_HEARTBEAT_THREAD: Optional[threading.Thread] = None


# ── Paths & config ───────────────────────────────────────────────────────────


def queue_db_path() -> Path:
    """Return ``<box root>/state/work_queue.db``."""
    return get_default_hermes_root() / "state" / "work_queue.db"


def _wake_file_path(db_path: Optional[Path] = None) -> Path:
    base = db_path if db_path is not None else queue_db_path()
    return base.with_name("work_queue.wake")


def _box_config_path() -> Path:
    return get_default_hermes_root() / "config.yaml"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    if not _is_int(value):
        return default
    return max(lo, min(hi, int(value)))


def _normalize_queue_config(raw: Any) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    raw_roles = src.get("role_priority")
    roles: Dict[str, int] = dict(DEFAULT_ROLE_PRIORITY)
    if isinstance(raw_roles, dict):
        for role in VALID_ROLES:
            if role in raw_roles and _is_int(raw_roles[role]):
                roles[role] = _clamp_int(
                    raw_roles[role], MIN_PRIORITY, MAX_PRIORITY, DEFAULT_ROLE_PRIORITY[role]
                )

    raw_resources = src.get("resources") if isinstance(src.get("resources"), dict) else {}
    resources: Dict[str, Dict[str, int]] = {}
    for spec in list_resources():
        entry = raw_resources.get(spec.name)
        entry_max = entry.get("max_running") if isinstance(entry, dict) else None
        if spec.name == DEFAULT_RESOURCE:
            if _is_int(entry_max):
                cap = _clamp_int(entry_max, MIN_CAPACITY, MAX_CAPACITY, spec.default_max_running)
            elif _is_int(src.get("max_running")):
                cap = _clamp_int(
                    src.get("max_running"), MIN_CAPACITY, MAX_CAPACITY, spec.default_max_running
                )
            else:
                cap = spec.default_max_running
        else:
            cap = _clamp_int(entry_max, MIN_CAPACITY, MAX_CAPACITY, spec.default_max_running)
        resources[spec.name] = {"max_running": cap}

    model_max = resources[DEFAULT_RESOURCE]["max_running"]
    return {
        "enabled": bool(src.get("enabled", DEFAULT_WORK_QUEUE_CONFIG["enabled"])),
        "max_running": model_max,
        "aging_minutes": _clamp_int(
            src.get("aging_minutes"),
            MIN_AGING_MINUTES,
            MAX_AGING_MINUTES,
            DEFAULT_WORK_QUEUE_CONFIG["aging_minutes"],
        ),
        "role_priority": roles,
        "system_priority": _clamp_int(
            src.get("system_priority"),
            MIN_PRIORITY,
            MAX_PRIORITY,
            DEFAULT_WORK_QUEUE_CONFIG["system_priority"],
        ),
        "resources": resources,
    }


def _read_box_root_config_raw() -> Dict[str, Any]:
    path = _box_config_path()
    path_key = str(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        with _CONFIG_CACHE_LOCK:
            _CONFIG_CACHE.pop(path_key, None)
        return {}
    except OSError:
        return {}

    sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    with _CONFIG_CACHE_LOCK:
        cached = _CONFIG_CACHE.get(path_key)
        if cached is not None and cached[0] == sig[0] and cached[1] == sig[1] and cached[2] == sig[2]:
            return cached[3]

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

    with _CONFIG_CACHE_LOCK:
        _CONFIG_CACHE[path_key] = (sig[0], sig[1], sig[2], data)
    return data


def _resolve_queue_config(config: Optional[dict] = None) -> Dict[str, Any]:
    if config is not None:
        if "work_queue" in config and isinstance(config["work_queue"], dict):
            return _normalize_queue_config(config["work_queue"])
        if any(
            k in config
            for k in (
                "enabled",
                "max_running",
                "aging_minutes",
                "role_priority",
                "system_priority",
                "resources",
            )
        ):
            return _normalize_queue_config(config)
        return _normalize_queue_config({})
    raw = _read_box_root_config_raw()
    return _normalize_queue_config(raw.get("work_queue"))


def resource_capacity(resource: str = DEFAULT_RESOURCE, config: Optional[dict] = None) -> int:
    """Return configured ``max_running`` capacity for ``resource``."""
    cfg = _resolve_queue_config(config)
    clean = str(resource or DEFAULT_RESOURCE).strip().lower() or DEFAULT_RESOURCE
    res_entry = cfg.get("resources", {}).get(clean)
    if isinstance(res_entry, dict) and _is_int(res_entry.get("max_running")):
        return int(res_entry["max_running"])
    spec = get_resource(clean)
    if spec is not None:
        return int(spec.default_max_running)
    return int(cfg["max_running"])


def enabled(config: Optional[dict] = None) -> bool:
    """Whether the box-wide work queue is enabled."""
    return bool(_resolve_queue_config(config)["enabled"])


def priority_for(role: Optional[str], config: Optional[dict] = None) -> int:
    """Default base priority (1..5) for ``role`` (or ``system_priority`` when None/unknown)."""
    cfg = _resolve_queue_config(config)
    if role is None:
        return int(cfg["system_priority"])
    key = str(role).strip().lower()
    if key in cfg["role_priority"]:
        return int(cfg["role_priority"][key])
    return int(cfg["system_priority"])


# ── Process liveness & start-time fingerprinting ─────────────────────────────


def _process_start_time(pid: int) -> Optional[float]:
    """Return a stable start-time fingerprint for ``pid``, or None if unavailable."""
    if sys.platform == "linux":
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
            # Field 2 (comm) is wrapped in parentheses and may contain spaces/parens;
            # split after the last ')' to index fields reliably.
            rparen = stat.rfind(")")
            if rparen != -1:
                fields = stat[rparen + 2 :].split()
                # After comm (field 2), index 0 is field 3 (state), so field 22
                # (starttime in clock ticks since boot) is index 19.
                if len(fields) > 19:
                    return float(int(fields[19]))
        except Exception:
            pass
    try:
        import psutil  # type: ignore

        return float(psutil.Process(pid).create_time())
    except Exception:
        return None


def _pid_alive(pid: Any, pid_start: Any = None) -> bool:
    """Return True iff ``pid`` is alive (not zombie) and matches ``pid_start``."""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False

    try:
        from gateway.status import _pid_exists

        if not _pid_exists(pid_int):
            return False
    except Exception:
        try:
            import psutil  # type: ignore

            if not psutil.pid_exists(pid_int):
                return False
        except Exception:
            return False

    if sys.platform == "linux":
        try:
            with open(f"/proc/{pid_int}/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("State:"):
                        if "Z" in line.split(":", 1)[1]:
                            return False
                        break
        except (FileNotFoundError, ProcessLookupError):
            return False
        except OSError:
            pass

    if pid_start is not None:
        try:
            expected = float(pid_start)
        except (TypeError, ValueError):
            return True
        current = _process_start_time(pid_int)
        if current is not None and abs(current - expected) > 1.0:
            return False
    return True


# ── SQLite connection & transaction helpers ──────────────────────────────────


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Ensure pre-existing ``work_units`` tables have the ``resource`` column."""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(work_units)").fetchall()}
    if "resource" not in cols:
        try:
            conn.execute("ALTER TABLE work_units ADD COLUMN resource TEXT NOT NULL DEFAULT 'model'")
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc).lower():
                raise
        conn.execute(
            "UPDATE work_units SET resource = 'model' WHERE resource IS NULL OR resource = ''"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_work_units_resource_state ON work_units(resource, state)"
    )


def _init_db(conn: sqlite3.Connection) -> None:
    """Initialize WAL mode and schema, retrying on transient SQLITE_BUSY/LOCKED.

    SQLite does not always invoke the busy handler when two connections race on
    the first ``PRAGMA journal_mode=WAL`` or schema DDL on a brand-new DB, so
    we retry lock contention with jittered backoff for cross-process races.
    """
    from hermes_state import apply_wal_with_fallback

    delay = 0.01
    for attempt in range(10):
        try:
            apply_wal_with_fallback(conn, db_label="work_queue.db")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(_SCHEMA_SQL)
            _migrate_schema(conn)
            return
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < 9:
                time.sleep(delay + random.uniform(0.0, delay))
                delay = min(0.25, delay * 2.0)
                continue
            raise


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 30000")

        key = str(db_path.resolve())
        with _INITIALIZED_DBS_LOCK:
            if key not in _INITIALIZED_DBS:
                _init_db(conn)
                _INITIALIZED_DBS.add(key)
    except Exception:
        conn.close()
        raise
    return conn


def _run_write(db_path: Path, fn: Callable[[sqlite3.Connection], Any]) -> Any:
    """Run ``fn(conn)`` inside an IMMEDIATE transaction with lock-contention retry."""
    conn = _connect(db_path)
    try:
        delay = 0.01
        for attempt in range(8):
            try:
                with write_txn(conn):
                    return fn(conn)
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 7:
                    time.sleep(delay + random.uniform(0.0, delay))
                    delay = min(0.25, delay * 2.0)
                    continue
                raise
    finally:
        conn.close()


def _notify_waiters(db_path: Optional[Path] = None) -> None:
    global _WAKE_SEQ
    with _WAKE_COND:
        _WAKE_SEQ += 1
        _WAKE_COND.notify_all()
    wake_path = _wake_file_path(db_path)
    try:
        wake_path.parent.mkdir(parents=True, exist_ok=True)
        # Touch/overwrite with a tiny token so mtime_ns advances across processes.
        wake_path.write_text(f"{time.time_ns()}\n", encoding="ascii")
    except OSError:
        pass


def _read_wake_stamp(db_path: Path) -> int:
    try:
        return _wake_file_path(db_path).stat().st_mtime_ns
    except OSError:
        return 0


# ── Effective priority, sorting, cleanup & formatting ────────────────────────


def _effective_priority(priority: int, enqueued_at: float, now: float, aging_minutes: int) -> Tuple[int, int]:
    """Return ``(effective_priority, aged_levels)``."""
    waited_s = max(0.0, now - enqueued_at)
    aging_s = max(1, aging_minutes) * 60.0
    gained = int(waited_s // aging_s)
    eff = max(MIN_PRIORITY, int(priority) - gained)
    actual_aged = int(priority) - eff
    return eff, actual_aged


def _sort_waiting(
    rows: List[sqlite3.Row], now: float, aging_minutes: int
) -> List[Tuple[sqlite3.Row, int, int]]:
    """Return waiting rows sorted by admission order as ``(row, eff_prio, aged_levels)``."""
    enriched: List[Tuple[Tuple[int, int, int, float, str], sqlite3.Row, int, int]] = []
    for row in rows:
        eff, aged = _effective_priority(int(row["priority"]), float(row["enqueued_at"]), now, aging_minutes)
        key = (
            eff,
            -int(row["resume_boost"] or 0),
            -int(bool(row["watched"])),
            float(row["enqueued_at"]),
            str(row["id"]),
        )
        enriched.append((key, row, eff, aged))
    enriched.sort(key=lambda item: item[0])
    return [(row, eff, aged) for _, row, eff, aged in enriched]


def _cleanup_dead_locked(conn: sqlite3.Connection, now: float) -> int:
    """Remove units whose owning process died or missed its heartbeat (> 2 min).

    Must be called inside an active write transaction.
    """
    rows = conn.execute(
        "SELECT id, pid, pid_start, heartbeat_at FROM work_units "
        "WHERE state IN ('waiting', 'running', 'suspended')"
    ).fetchall()
    dead_ids: List[str] = []
    for row in rows:
        hb = float(row["heartbeat_at"] or 0.0)
        if (now - hb) > HEARTBEAT_TIMEOUT_S or not _pid_alive(row["pid"], row["pid_start"]):
            dead_ids.append(str(row["id"]))
    if dead_ids:
        placeholders = ",".join("?" for _ in dead_ids)
        conn.execute(f"DELETE FROM work_units WHERE id IN ({placeholders})", dead_ids)

    # Prune old terminal rows so the DB never grows without bound.
    cutoff = now - COMPLETED_RETENTION_S
    conn.execute(
        "DELETE FROM work_units WHERE state IN ('done', 'cancelled') AND ended_at IS NOT NULL AND ended_at < ?",
        (cutoff,),
    )
    return len(dead_ids)


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return _dt.datetime.fromtimestamp(float(ts), tz=_dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_ref(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _format_user(user_id: Optional[str]) -> Optional[Dict[str, Optional[str]]]:
    if not user_id:
        return None
    return {"id": str(user_id), "name": None}


def _row_resource(row: sqlite3.Row) -> str:
    try:
        val = row["resource"]
    except (IndexError, KeyError):
        val = None
    clean = str(val).strip().lower() if val else ""
    return clean or DEFAULT_RESOURCE


def _format_running(row: sqlite3.Row, now: float) -> Dict[str, Any]:
    started = float(row["started_at"]) if row["started_at"] is not None else now
    return {
        "id": str(row["id"]),
        "resource": _row_resource(row),
        "kind": str(row["kind"]),
        "title": str(row["title"]),
        "profile": str(row["profile"]),
        "ref": _parse_ref(row["ref"]),
        "user": _format_user(row["user_id"]),
        "role": row["role"],
        "watched": bool(row["watched"]),
        "priority": int(row["priority"]),
        "started_at": _iso(started),
        "running_s": int(max(0.0, now - started)),
    }


def _format_waiting(
    row: sqlite3.Row, position: int, eff: int, aged: int, now: float
) -> Dict[str, Any]:
    enqueued = float(row["enqueued_at"])
    return {
        "id": str(row["id"]),
        "resource": _row_resource(row),
        "kind": str(row["kind"]),
        "title": str(row["title"]),
        "profile": str(row["profile"]),
        "ref": _parse_ref(row["ref"]),
        "user": _format_user(row["user_id"]),
        "role": row["role"],
        "watched": bool(row["watched"]),
        "position": position,
        "priority": int(row["priority"]),
        "effective_priority": eff,
        "aged_levels": aged,
        "priority_set_by": row["priority_set_by"],
        "enqueued_at": _iso(enqueued),
        "waited_s": int(max(0.0, now - enqueued)),
    }


def _format_cancelled(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": str(row["id"]),
        "resource": _row_resource(row),
        "state": "cancelled",
        "kind": str(row["kind"]),
        "title": str(row["title"]),
        "profile": str(row["profile"]),
        "ref": _parse_ref(row["ref"]),
        "user": _format_user(row["user_id"]),
        "role": row["role"],
        "watched": bool(row["watched"]),
        "priority": int(row["priority"]),
        "priority_set_by": row["priority_set_by"],
        "enqueued_at": _iso(row["enqueued_at"]),
        "ended_at": _iso(row["ended_at"]),
        "cancelled_by": row["cancelled_by"],
    }


# ── Process-wide heartbeat thread ────────────────────────────────────────────


def _heartbeat_loop() -> None:
    while True:
        time.sleep(HEARTBEAT_INTERVAL_S)
        with _HEARTBEAT_LOCK:
            items = list(_ACTIVE_SLOTS.items())
        if not items:
            continue
        by_db: Dict[Path, List[str]] = {}
        for uid, path in items:
            by_db.setdefault(path, []).append(uid)
        now = time.time()
        for path, uids in by_db.items():
            try:
                def _beat(conn: sqlite3.Connection, _uids=uids, _now=now) -> None:
                    placeholders = ",".join("?" for _ in _uids)
                    conn.execute(
                        f"UPDATE work_units SET heartbeat_at = ? "
                        f"WHERE id IN ({placeholders}) AND state IN ('running', 'suspended', 'waiting')",
                        [_now, *_uids],
                    )

                _run_write(path, _beat)
            except Exception as exc:
                _log.debug("work_queue heartbeat failed: %s", exc)


def _register_heartbeat(unit_id: str, db_path: Path) -> None:
    global _HEARTBEAT_THREAD
    with _HEARTBEAT_LOCK:
        _ACTIVE_SLOTS[unit_id] = db_path
        if _HEARTBEAT_THREAD is None or not _HEARTBEAT_THREAD.is_alive():
            _HEARTBEAT_THREAD = threading.Thread(
                target=_heartbeat_loop,
                name="hermes-work-queue-heartbeat",
                daemon=True,
            )
            _HEARTBEAT_THREAD.start()


def _unregister_heartbeat(unit_id: str) -> None:
    with _HEARTBEAT_LOCK:
        _ACTIVE_SLOTS.pop(unit_id, None)


# ── WorkSlot ─────────────────────────────────────────────────────────────────


class WorkSlot:
    """Handle to an acquired work-queue slot.

    Use as a context manager (``with acquire(spec) as slot:``) or call
    :meth:`release` explicitly. Nested acquires inside an active slot return a
    no-op ``WorkSlot`` whose :meth:`release` leaves the parent slot untouched.
    """

    def __init__(
        self,
        unit_id: str,
        *,
        resource: str = DEFAULT_RESOURCE,
        db_path: Optional[Path] = None,
        noop: bool = False,
    ) -> None:
        self.id: str = unit_id
        self.resource: str = str(resource or DEFAULT_RESOURCE)
        self._db_path: Optional[Path] = db_path
        self._noop: bool = noop
        self._released: bool = False
        self._suspended: bool = False
        self._lock = threading.Lock()
        self._ctx_token: Optional[contextvars.Token] = None

    def _bind_context(self) -> None:
        if not self._noop:
            existing = _CURRENT_SLOTS.get()
            updated = dict(existing) if existing else {}
            updated[self.resource] = self
            self._ctx_token = _CURRENT_SLOTS.set(updated)

    def _unbind_context(self) -> None:
        if self._noop:
            return
        existing = _CURRENT_SLOTS.get()
        if existing and existing.get(self.resource) is self:
            if self._ctx_token is not None:
                try:
                    _CURRENT_SLOTS.reset(self._ctx_token)
                except ValueError:
                    # Released from a different context/thread than acquire().
                    updated = {k: v for k, v in existing.items() if k != self.resource}
                    _CURRENT_SLOTS.set(updated or None)
            else:
                updated = {k: v for k, v in existing.items() if k != self.resource}
                _CURRENT_SLOTS.set(updated or None)
        self._ctx_token = None

    def release(self) -> None:
        """Mark the unit done and free its slot. Idempotent."""
        if self._noop:
            return
        with self._lock:
            if self._released:
                return
            self._released = True
            self._suspended = False
        _unregister_heartbeat(self.id)
        db_path = self._db_path or queue_db_path()
        now = time.time()

        def _done(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE work_units SET state = 'done', ended_at = ?, heartbeat_at = ? "
                "WHERE id = ? AND state IN ('waiting', 'running', 'suspended')",
                (now, now, self.id),
            )

        try:
            _run_write(db_path, _done)
        finally:
            _notify_waiters(db_path)
            self._unbind_context()

    def suspend(self) -> None:
        """Release the running slot while waiting on a human (keeps the unit)."""
        if self._noop:
            return
        with self._lock:
            if self._released or self._suspended:
                return
            self._suspended = True
        db_path = self._db_path or queue_db_path()
        now = time.time()

        def _susp(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE work_units SET state = 'suspended', heartbeat_at = ? "
                "WHERE id = ? AND state = 'running'",
                (now, self.id),
            )

        _run_write(db_path, _susp)
        _notify_waiters(db_path)

    def resume(
        self,
        on_wait: Optional[Callable[[QueuePosition], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Re-enter the queue at the head of this unit's priority level and block until admitted."""
        if self._noop:
            return
        with self._lock:
            if self._released or not self._suspended:
                return
        db_path = self._db_path or queue_db_path()
        admitted, pos = _requeue_suspended(db_path, self.id)
        if admitted:
            with self._lock:
                self._suspended = False
            return
        _wait_for_admission_sync(
            db_path,
            self.id,
            initial_pos=pos,
            on_wait=on_wait,
            cancel_event=cancel_event,
        )
        with self._lock:
            self._suspended = False

    async def resume_async(
        self,
        on_wait: Optional[Callable[[QueuePosition], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Async variant of :meth:`resume`."""
        if self._noop:
            return
        with self._lock:
            if self._released or not self._suspended:
                return
        db_path = self._db_path or queue_db_path()
        admitted, pos = await asyncio.to_thread(_requeue_suspended, db_path, self.id)
        if admitted:
            with self._lock:
                self._suspended = False
            return
        await _wait_for_admission_async(
            db_path,
            self.id,
            initial_pos=pos,
            on_wait=on_wait,
            cancel_event=cancel_event,
        )
        with self._lock:
            self._suspended = False

    def __enter__(self) -> "WorkSlot":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def current_slot(resource: Optional[str] = None) -> Optional[WorkSlot]:
    """Return the active ``WorkSlot`` in the current context, or ``None``.

    When ``resource`` is omitted, returns the active ``model`` slot if present,
    otherwise the most recently bound active slot (preserving existing callers).
    When ``resource`` is specified, returns the active slot for that resource only.
    """
    slots = _CURRENT_SLOTS.get()
    if not slots:
        return None
    if resource is not None:
        slot = slots.get(str(resource).strip().lower() or DEFAULT_RESOURCE)
        if slot is not None and not slot._released:
            return slot
        return None
    model_slot = slots.get(DEFAULT_RESOURCE)
    if model_slot is not None and not model_slot._released:
        return model_slot
    for slot in reversed(list(slots.values())):
        if slot is not None and not slot._released:
            return slot
    return None


@contextlib.contextmanager
def slot_context(slot: Optional[WorkSlot]):
    """Re-enter ``slot`` in another thread (``contextvars`` do not cross threads).

    Passing ``None`` clears all active slots in this context so nested work
    competes for a fresh slot.
    """
    if slot is None:
        token = _CURRENT_SLOTS.set(None)
    else:
        existing = _CURRENT_SLOTS.get()
        updated = dict(existing) if existing else {}
        updated[slot.resource] = slot
        token = _CURRENT_SLOTS.set(updated)
    try:
        yield slot
    finally:
        _CURRENT_SLOTS.reset(token)


# ── Core enqueue / admission logic ───────────────────────────────────────────


def _validate_priority(priority: Any) -> int:
    if not _is_int(priority) or not (MIN_PRIORITY <= priority <= MAX_PRIORITY):
        raise ValueError(f"priority must be an integer between {MIN_PRIORITY} and {MAX_PRIORITY}")
    return int(priority)


def _enqueue_or_admit(db_path: Path, spec: WorkSpec) -> Tuple[str, bool, Optional[QueuePosition]]:
    """Insert ``spec`` into ``work_units`` and admit immediately if eligible."""
    resource = _normalize_resource_name(spec.resource)
    base_prio = (
        _validate_priority(spec.priority)
        if spec.priority is not None
        else priority_for(spec.role)
    )
    unit_id = uuid.uuid4().hex
    pid = os.getpid()
    pid_start = _process_start_time(pid)
    ref_json = json.dumps(spec.ref if isinstance(spec.ref, dict) else {}, separators=(",", ":"))

    def _txn(conn: sqlite3.Connection) -> Tuple[str, bool, Optional[QueuePosition]]:
        now = time.time()
        _cleanup_dead_locked(conn, now)
        cfg = _resolve_queue_config()
        capacity = resource_capacity(resource, cfg)
        aging_minutes = int(cfg["aging_minutes"])

        running_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM work_units WHERE state = 'running' AND resource = ?",
                (resource,),
            ).fetchone()[0]
        )
        waiting_rows = conn.execute(
            "SELECT * FROM work_units WHERE state = 'waiting' AND resource = ?",
            (resource,),
        ).fetchall()

        if running_count < capacity and len(waiting_rows) == 0:
            conn.execute(
                "INSERT INTO work_units "
                "(id, state, kind, resource, watched, profile, user_id, role, priority, priority_set_by, "
                " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
                " resume_boost, cancelled_by) "
                "VALUES (?, 'running', ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL, ?, ?, ?, 0, NULL)",
                (
                    unit_id,
                    str(spec.kind),
                    resource,
                    1 if spec.watched else 0,
                    str(spec.profile or "default"),
                    spec.user_id,
                    spec.role,
                    base_prio,
                    str(spec.title or ""),
                    ref_json,
                    now,
                    now,
                    pid,
                    pid_start,
                    now,
                ),
            )
            return unit_id, True, None

        total_waiting = int(
            conn.execute("SELECT COUNT(*) FROM work_units WHERE state = 'waiting'").fetchone()[0]
        )
        if total_waiting >= MAX_WAITING:
            raise QueueFull("The box is very busy, try again in a few minutes")

        conn.execute(
            "INSERT INTO work_units "
            "(id, state, kind, resource, watched, profile, user_id, role, priority, priority_set_by, "
            " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
            " resume_boost, cancelled_by) "
            "VALUES (?, 'waiting', ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, NULL, NULL, ?, ?, ?, 0, NULL)",
            (
                unit_id,
                str(spec.kind),
                resource,
                1 if spec.watched else 0,
                str(spec.profile or "default"),
                spec.user_id,
                spec.role,
                base_prio,
                str(spec.title or ""),
                ref_json,
                now,
                pid,
                pid_start,
                now,
            ),
        )

        all_waiting = conn.execute(
            "SELECT * FROM work_units WHERE state = 'waiting' AND resource = ?",
            (resource,),
        ).fetchall()
        ordered = _sort_waiting(all_waiting, now, aging_minutes)
        free_slots = max(0, capacity - running_count)
        idx = next(i for i, (r, _, _) in enumerate(ordered) if str(r["id"]) == unit_id)

        if idx < free_slots:
            conn.execute(
                "UPDATE work_units SET state = 'running', started_at = ?, heartbeat_at = ? "
                "WHERE id = ?",
                (now, now, unit_id),
            )
            return unit_id, True, None

        pos = QueuePosition(
            position=idx + 1,
            ahead=idx,
            waiting=len(ordered),
            running=running_count,
            capacity=capacity,
            resource=resource,
        )
        return unit_id, False, pos

    return _run_write(db_path, _txn)


def _requeue_suspended(db_path: Path, unit_id: str) -> Tuple[bool, Optional[QueuePosition]]:
    """Move a suspended unit back to waiting (head of its level) or admit immediately."""

    def _txn(conn: sqlite3.Connection) -> Tuple[bool, Optional[QueuePosition]]:
        now = time.time()
        _cleanup_dead_locked(conn, now)
        cfg = _resolve_queue_config()
        aging_minutes = int(cfg["aging_minutes"])

        row = conn.execute("SELECT * FROM work_units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            raise QueueCancelled("Work unit no longer exists", by_user=None)
        if row["state"] == "cancelled":
            raise QueueCancelled("Cancelled by admin", by_user=row["cancelled_by"])
        if row["state"] == "running":
            return True, None

        resource = _row_resource(row)
        capacity = resource_capacity(resource, cfg)

        conn.execute(
            "UPDATE work_units SET state = 'waiting', resume_boost = 1, "
            "enqueued_at = ?, heartbeat_at = ? WHERE id = ?",
            (now, now, unit_id),
        )

        running_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM work_units WHERE state = 'running' AND resource = ?",
                (resource,),
            ).fetchone()[0]
        )
        all_waiting = conn.execute(
            "SELECT * FROM work_units WHERE state = 'waiting' AND resource = ?",
            (resource,),
        ).fetchall()
        ordered = _sort_waiting(all_waiting, now, aging_minutes)
        free_slots = max(0, capacity - running_count)
        idx = next(i for i, (r, _, _) in enumerate(ordered) if str(r["id"]) == unit_id)

        if idx < free_slots:
            conn.execute(
                "UPDATE work_units SET state = 'running', started_at = ?, "
                "heartbeat_at = ?, resume_boost = 0 WHERE id = ?",
                (now, now, unit_id),
            )
            return True, None

        pos = QueuePosition(
            position=idx + 1,
            ahead=idx,
            waiting=len(ordered),
            running=running_count,
            capacity=capacity,
            resource=resource,
        )
        return False, pos

    return _run_write(db_path, _txn)


def _poll_admission(db_path: Path, unit_id: str) -> Tuple[bool, Optional[QueuePosition]]:
    """One atomic poll step for a waiting unit.

    Returns ``(True, None)`` when admitted, ``(False, QueuePosition)`` when
    still waiting, or raises ``QueueCancelled`` if cancelled by an admin.
    """

    def _txn(conn: sqlite3.Connection) -> Tuple[bool, Optional[QueuePosition]]:
        now = time.time()
        _cleanup_dead_locked(conn, now)
        row = conn.execute("SELECT * FROM work_units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            raise QueueCancelled("Work unit was removed", by_user=None)
        if row["state"] == "cancelled":
            raise QueueCancelled("Cancelled by admin", by_user=row["cancelled_by"])
        if row["state"] == "running":
            return True, None

        conn.execute(
            "UPDATE work_units SET heartbeat_at = ? WHERE id = ?",
            (now, unit_id),
        )

        resource = _row_resource(row)
        cfg = _resolve_queue_config()
        capacity = resource_capacity(resource, cfg)
        aging_minutes = int(cfg["aging_minutes"])

        running_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM work_units WHERE state = 'running' AND resource = ?",
                (resource,),
            ).fetchone()[0]
        )
        all_waiting = conn.execute(
            "SELECT * FROM work_units WHERE state = 'waiting' AND resource = ?",
            (resource,),
        ).fetchall()
        ordered = _sort_waiting(all_waiting, now, aging_minutes)
        free_slots = max(0, capacity - running_count)
        idx = next(
            (i for i, (r, _, _) in enumerate(ordered) if str(r["id"]) == unit_id),
            None,
        )
        if idx is None:
            raise QueueCancelled("Work unit was removed", by_user=None)

        if idx < free_slots:
            conn.execute(
                "UPDATE work_units SET state = 'running', started_at = ?, "
                "heartbeat_at = ?, resume_boost = 0 WHERE id = ?",
                (now, now, unit_id),
            )
            return True, None

        pos = QueuePosition(
            position=idx + 1,
            ahead=idx,
            waiting=len(ordered),
            running=running_count,
            capacity=capacity,
            resource=resource,
        )
        return False, pos

    return _run_write(db_path, _txn)


def _cancel_by_caller(db_path: Path, unit_id: str) -> None:
    now = time.time()

    def _txn(conn: sqlite3.Connection) -> None:
        conn.execute(
            "UPDATE work_units SET state = 'cancelled', ended_at = ?, cancelled_by = NULL "
            "WHERE id = ? AND state IN ('waiting', 'running', 'suspended')",
            (now, unit_id),
        )

    try:
        _run_write(db_path, _txn)
    finally:
        _notify_waiters(db_path)


def _sleep_until_wake(
    db_path: Path,
    last_seq: int,
    last_stamp: int,
    cancel_event: Optional[threading.Event],
) -> Tuple[int, int]:
    """Wait up to ``POLL_INTERVAL_S``, waking early on in-process notify, wake file, or cancel."""
    deadline = time.monotonic() + POLL_INTERVAL_S
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return last_seq, last_stamp
        stamp = _read_wake_stamp(db_path)
        if stamp != last_stamp:
            return _WAKE_SEQ, stamp
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _WAKE_SEQ, stamp
        step = min(WAKE_CHECK_STEP_S, remaining)
        with _WAKE_COND:
            if _WAKE_SEQ != last_seq:
                return _WAKE_SEQ, _read_wake_stamp(db_path)
            _WAKE_COND.wait(timeout=step)
            if _WAKE_SEQ != last_seq:
                return _WAKE_SEQ, _read_wake_stamp(db_path)


def _wait_for_admission_sync(
    db_path: Path,
    unit_id: str,
    *,
    initial_pos: Optional[QueuePosition],
    on_wait: Optional[Callable[[QueuePosition], None]],
    cancel_event: Optional[threading.Event],
) -> None:
    last_pos: Optional[QueuePosition] = None
    if initial_pos is not None:
        last_pos = initial_pos
        if on_wait is not None:
            on_wait(initial_pos)

    last_seq = _WAKE_SEQ
    last_stamp = _read_wake_stamp(db_path)

    while True:
        if cancel_event is not None and cancel_event.is_set():
            _cancel_by_caller(db_path, unit_id)
            raise QueueCancelled("Cancelled by caller", by_user=None)

        last_seq, last_stamp = _sleep_until_wake(db_path, last_seq, last_stamp, cancel_event)

        if cancel_event is not None and cancel_event.is_set():
            _cancel_by_caller(db_path, unit_id)
            raise QueueCancelled("Cancelled by caller", by_user=None)

        admitted, pos = _poll_admission(db_path, unit_id)
        if admitted:
            return
        if pos is not None and pos != last_pos:
            last_pos = pos
            if on_wait is not None:
                on_wait(pos)


async def _wait_for_admission_async(
    db_path: Path,
    unit_id: str,
    *,
    initial_pos: Optional[QueuePosition],
    on_wait: Optional[Callable[[QueuePosition], None]],
    cancel_event: Optional[threading.Event],
) -> None:
    last_pos: Optional[QueuePosition] = None
    if initial_pos is not None:
        last_pos = initial_pos
        if on_wait is not None:
            on_wait(initial_pos)

    last_stamp = _read_wake_stamp(db_path)
    last_seq = _WAKE_SEQ
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                await asyncio.to_thread(_cancel_by_caller, db_path, unit_id)
                raise QueueCancelled("Cancelled by caller", by_user=None)

            deadline = time.monotonic() + POLL_INTERVAL_S
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    break
                stamp = _read_wake_stamp(db_path)
                if stamp != last_stamp or _WAKE_SEQ != last_seq:
                    last_stamp = stamp
                    last_seq = _WAKE_SEQ
                    break
                await asyncio.sleep(min(WAKE_CHECK_STEP_S, max(0.0, deadline - time.monotonic())))

            if cancel_event is not None and cancel_event.is_set():
                await asyncio.to_thread(_cancel_by_caller, db_path, unit_id)
                raise QueueCancelled("Cancelled by caller", by_user=None)

            admitted, pos = await asyncio.to_thread(_poll_admission, db_path, unit_id)
            if admitted:
                return
            if pos is not None and pos != last_pos:
                last_pos = pos
                if on_wait is not None:
                    on_wait(pos)
    except asyncio.CancelledError:
        await asyncio.to_thread(_cancel_by_caller, db_path, unit_id)
        raise


def acquire(
    spec: WorkSpec,
    *,
    on_wait: Optional[Callable[[QueuePosition], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> WorkSlot:
    """Block until ``spec`` is admitted to a box-wide slot, then return its ``WorkSlot``.

    If the queue is disabled, or a slot for the same resource is already active
    in this context, returns a no-op ``WorkSlot`` immediately so nested work
    reuses the parent's slot without deadlocking. Acquiring a *different*
    resource (e.g. ``app-build`` or ``web-capture`` from inside a ``model``
    turn) acquires a real slot for that resource.
    """
    resource = _normalize_resource_name(spec.resource)
    parent = current_slot(resource)
    if parent is not None:
        return WorkSlot(parent.id, resource=resource, noop=True)
    if not enabled():
        return WorkSlot("", resource=resource, noop=True)

    if cancel_event is not None and cancel_event.is_set():
        raise QueueCancelled("Cancelled by caller", by_user=None)

    db_path = queue_db_path()
    unit_id, admitted, pos = _enqueue_or_admit(db_path, spec)
    if not admitted:
        _wait_for_admission_sync(
            db_path,
            unit_id,
            initial_pos=pos,
            on_wait=on_wait,
            cancel_event=cancel_event,
        )

    slot = WorkSlot(unit_id, resource=resource, db_path=db_path)
    _register_heartbeat(unit_id, db_path)
    slot._bind_context()
    return slot


async def acquire_async(
    spec: WorkSpec,
    *,
    on_wait: Optional[Callable[[QueuePosition], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> WorkSlot:
    """Async variant of :func:`acquire` for asyncio callers."""
    resource = _normalize_resource_name(spec.resource)
    parent = current_slot(resource)
    if parent is not None:
        return WorkSlot(parent.id, resource=resource, noop=True)
    if not enabled():
        return WorkSlot("", resource=resource, noop=True)

    if cancel_event is not None and cancel_event.is_set():
        raise QueueCancelled("Cancelled by caller", by_user=None)

    db_path = queue_db_path()
    unit_id, admitted, pos = await asyncio.to_thread(_enqueue_or_admit, db_path, spec)
    if not admitted:
        await _wait_for_admission_async(
            db_path,
            unit_id,
            initial_pos=pos,
            on_wait=on_wait,
            cancel_event=cancel_event,
        )

    slot = WorkSlot(unit_id, resource=resource, db_path=db_path)
    _register_heartbeat(unit_id, db_path)
    slot._bind_context()
    return slot


# ── Admin API (used by REST routes) ──────────────────────────────────────────


def _settings_payload(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "enabled": bool(cfg["enabled"]),
        "capacity": int(cfg["max_running"]),
        "aging_minutes": int(cfg["aging_minutes"]),
        "role_priority": dict(cfg["role_priority"]),
        "system_priority": int(cfg["system_priority"]),
        "resources": {
            name: {"max_running": int(entry["max_running"])}
            for name, entry in cfg.get("resources", {}).items()
        },
    }


def snapshot(config: Optional[dict] = None) -> Dict[str, Any]:
    """Return the GET /api/work-queue body (with ``user.name`` left ``None``)."""
    cfg = _resolve_queue_config(config)
    now = time.time()
    db_path = queue_db_path()

    running_by_res: Dict[str, List[Dict[str, Any]]] = {}
    waiting_by_res: Dict[str, List[Dict[str, Any]]] = {}

    if db_path.exists():
        def _read(
            conn: sqlite3.Connection,
        ) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, List[Dict[str, Any]]]]:
            _cleanup_dead_locked(conn, now)
            run_rows = conn.execute(
                "SELECT * FROM work_units WHERE state = 'running' ORDER BY started_at ASC, id ASC"
            ).fetchall()
            wait_rows = conn.execute(
                "SELECT * FROM work_units WHERE state = 'waiting'"
            ).fetchall()

            r_map: Dict[str, List[Dict[str, Any]]] = {}
            for r in run_rows:
                res = _row_resource(r)
                r_map.setdefault(res, []).append(_format_running(r, now))

            w_rows_by_res: Dict[str, List[sqlite3.Row]] = {}
            for r in wait_rows:
                res = _row_resource(r)
                w_rows_by_res.setdefault(res, []).append(r)

            w_map: Dict[str, List[Dict[str, Any]]] = {}
            aging_minutes = int(cfg["aging_minutes"])
            for res, rows in w_rows_by_res.items():
                ordered = _sort_waiting(rows, now, aging_minutes)
                w_map[res] = [
                    _format_waiting(r, idx + 1, eff, aged, now)
                    for idx, (r, eff, aged) in enumerate(ordered)
                ]
            return r_map, w_map

        running_by_res, waiting_by_res = _run_write(db_path, _read)

    registered = list_resources()
    seen: set[str] = set()
    resources_payload: List[Dict[str, Any]] = []
    for spec in registered:
        seen.add(spec.name)
        r_list = running_by_res.get(spec.name, [])
        w_list = waiting_by_res.get(spec.name, [])
        resources_payload.append(
            {
                "name": spec.name,
                "label_key": spec.label_key,
                "label": spec.label,
                "capacity": resource_capacity(spec.name, cfg),
                "counts": {
                    "running": len(r_list),
                    "waiting": len(w_list),
                    "longest_wait_s": max((u["waited_s"] for u in w_list), default=0),
                },
                "running": r_list,
                "waiting": w_list,
            }
        )

    # Include any unregistered resource that happens to have live rows in DB.
    extra_names = sorted((set(running_by_res) | set(waiting_by_res)) - seen)
    for extra in extra_names:
        r_list = running_by_res.get(extra, [])
        w_list = waiting_by_res.get(extra, [])
        resources_payload.append(
            {
                "name": extra,
                "label_key": f"queue.resource.{extra}",
                "label": extra,
                "capacity": resource_capacity(extra, cfg),
                "counts": {
                    "running": len(r_list),
                    "waiting": len(w_list),
                    "longest_wait_s": max((u["waited_s"] for u in w_list), default=0),
                },
                "running": r_list,
                "waiting": w_list,
            }
        )

    model_running = running_by_res.get(DEFAULT_RESOURCE, [])
    model_waiting = waiting_by_res.get(DEFAULT_RESOURCE, [])
    longest_wait_s = max((u["waited_s"] for u in model_waiting), default=0)
    return {
        **_settings_payload(cfg),
        "counts": {
            "running": len(model_running),
            "waiting": len(model_waiting),
            "longest_wait_s": longest_wait_s,
        },
        "running": model_running,
        "waiting": model_waiting,
        "resources": resources_payload,
        "updated_at": _iso(now),
    }


def set_priority(unit_id: str, priority: int, by_user: str) -> Dict[str, Any]:
    """Change a waiting unit's base priority (1..5). Raises KeyError or NotWaiting."""
    prio = _validate_priority(priority)
    db_path = queue_db_path()
    if not db_path.exists():
        raise KeyError(unit_id)

    def _txn(conn: sqlite3.Connection) -> Dict[str, Any]:
        now = time.time()
        _cleanup_dead_locked(conn, now)
        row = conn.execute("SELECT * FROM work_units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            raise KeyError(unit_id)
        if row["state"] != "waiting":
            raise NotWaiting(unit_id)
        resource = _row_resource(row)
        conn.execute(
            "UPDATE work_units SET priority = ?, priority_set_by = ? WHERE id = ?",
            (prio, str(by_user), unit_id),
        )
        cfg = _resolve_queue_config()
        wait_rows = conn.execute(
            "SELECT * FROM work_units WHERE state = 'waiting' AND resource = ?",
            (resource,),
        ).fetchall()
        ordered = _sort_waiting(wait_rows, now, int(cfg["aging_minutes"]))
        for idx, (r, eff, aged) in enumerate(ordered):
            if str(r["id"]) == unit_id:
                return _format_waiting(r, idx + 1, eff, aged, now)
        raise KeyError(unit_id)

    result = _run_write(db_path, _txn)
    _notify_waiters(db_path)
    return result


def cancel(unit_id: str, by_user: str) -> Dict[str, Any]:
    """Cancel a waiting unit. Raises KeyError or NotWaiting."""
    db_path = queue_db_path()
    if not db_path.exists():
        raise KeyError(unit_id)

    def _txn(conn: sqlite3.Connection) -> Dict[str, Any]:
        now = time.time()
        _cleanup_dead_locked(conn, now)
        row = conn.execute("SELECT * FROM work_units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            raise KeyError(unit_id)
        if row["state"] != "waiting":
            raise NotWaiting(unit_id)
        conn.execute(
            "UPDATE work_units SET state = 'cancelled', ended_at = ?, cancelled_by = ? "
            "WHERE id = ?",
            (now, str(by_user), unit_id),
        )
        updated = conn.execute("SELECT * FROM work_units WHERE id = ?", (unit_id,)).fetchone()
        return _format_cancelled(updated)

    result = _run_write(db_path, _txn)
    _notify_waiters(db_path)
    return result


def update_settings(
    *,
    max_running: Optional[int] = None,
    aging_minutes: Optional[int] = None,
    role_priority: Optional[Dict[str, int]] = None,
    system_priority: Optional[int] = None,
    resources: Optional[Dict[str, Dict[str, int]]] = None,
    by_user: str,
) -> Dict[str, Any]:
    """Update box-root ``config.yaml`` ``work_queue`` settings and return the settings dict."""
    if max_running is not None:
        if not _is_int(max_running) or not (MIN_CAPACITY <= max_running <= MAX_CAPACITY):
            raise ValueError(f"max_running must be an integer between {MIN_CAPACITY} and {MAX_CAPACITY}")
    if aging_minutes is not None:
        if not _is_int(aging_minutes) or not (MIN_AGING_MINUTES <= aging_minutes <= MAX_AGING_MINUTES):
            raise ValueError(
                f"aging_minutes must be an integer between {MIN_AGING_MINUTES} and {MAX_AGING_MINUTES}"
            )
    if system_priority is not None:
        _validate_priority(system_priority)
    if role_priority is not None:
        if not isinstance(role_priority, dict):
            raise ValueError("role_priority must be a mapping of role to priority (1..5)")
        for k, v in role_priority.items():
            if k not in VALID_ROLES:
                raise ValueError(f"unknown role {k!r}; expected one of {', '.join(VALID_ROLES)}")
            _validate_priority(v)
    normalized_res_updates: Dict[str, int] = {}
    if resources is not None:
        if not isinstance(resources, dict):
            raise ValueError("resources must be a mapping of resource name to settings")
        for res_name, res_cfg in resources.items():
            clean = _normalize_resource_name(res_name)
            if not isinstance(res_cfg, dict) or "max_running" not in res_cfg:
                raise ValueError(f"resources.{clean} must be a mapping with max_running")
            extra_keys = set(res_cfg.keys()) - {"max_running"}
            if extra_keys:
                raise ValueError(f"unknown key(s) in resources.{clean}: {', '.join(sorted(extra_keys))}")
            cap = res_cfg["max_running"]
            if not _is_int(cap) or not (MIN_CAPACITY <= cap <= MAX_CAPACITY):
                raise ValueError(
                    f"resources.{clean}.max_running must be an integer between {MIN_CAPACITY} and {MAX_CAPACITY}"
                )
            normalized_res_updates[clean] = int(cap)

    from utils import atomic_yaml_write

    config_path = _box_config_path()
    with _CONFIG_WRITE_LOCK:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        raw: Dict[str, Any] = {}
        if config_path.exists():
            try:
                loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception:
                raw = {}

        current = _normalize_queue_config(raw.get("work_queue"))
        wq_section = dict(raw.get("work_queue")) if isinstance(raw.get("work_queue"), dict) else {}
        res_section = (
            dict(wq_section.get("resources"))
            if isinstance(wq_section.get("resources"), dict)
            else {}
        )

        if max_running is not None:
            current["max_running"] = int(max_running)
            current["resources"][DEFAULT_RESOURCE] = {"max_running": int(max_running)}
            wq_section["max_running"] = int(max_running)
            if DEFAULT_RESOURCE in res_section:
                res_section[DEFAULT_RESOURCE] = {
                    **(res_section[DEFAULT_RESOURCE] if isinstance(res_section[DEFAULT_RESOURCE], dict) else {}),
                    "max_running": int(max_running),
                }
        if normalized_res_updates:
            for clean, cap in normalized_res_updates.items():
                current["resources"][clean] = {"max_running": cap}
                existing_entry = res_section.get(clean)
                res_section[clean] = {
                    **(existing_entry if isinstance(existing_entry, dict) else {}),
                    "max_running": cap,
                }
                if clean == DEFAULT_RESOURCE:
                    current["max_running"] = cap
                    wq_section["max_running"] = cap
        if res_section:
            wq_section["resources"] = res_section
        if aging_minutes is not None:
            current["aging_minutes"] = int(aging_minutes)
            wq_section["aging_minutes"] = int(aging_minutes)
        if role_priority is not None:
            merged_roles = dict(current["role_priority"])
            for k, v in role_priority.items():
                merged_roles[k] = int(v)
            current["role_priority"] = merged_roles
            wq_section["role_priority"] = dict(merged_roles)
        if system_priority is not None:
            current["system_priority"] = int(system_priority)
            wq_section["system_priority"] = int(system_priority)

        raw["work_queue"] = wq_section
        atomic_yaml_write(config_path, raw)
        with _CONFIG_CACHE_LOCK:
            _CONFIG_CACHE.pop(str(config_path), None)

    _log.info("work_queue settings updated by %s: %s", by_user, _settings_payload(current))
    _notify_waiters()
    return _settings_payload(current)


def redact_snapshot_for_viewer(
    data: Dict[str, Any], *, viewer_user_id: Optional[str]
) -> Dict[str, Any]:
    """Redact ``title`` and ``ref`` to ``None`` for items not owned by ``viewer_user_id``.

    Mutates ``data`` in place and returns it. Owners and admins bypass this helper.
    """
    uid = str(viewer_user_id) if viewer_user_id else ""

    def _redact_unit(unit: Dict[str, Any]) -> None:
        u = unit.get("user")
        owner_id = str(u.get("id") or "") if isinstance(u, dict) else ""
        if not uid or owner_id != uid:
            unit["title"] = None
            unit["ref"] = None

    seen: set[int] = set()
    for group in (data.get("running") or [], data.get("waiting") or []):
        for unit in group:
            if id(unit) not in seen:
                seen.add(id(unit))
                _redact_unit(unit)
    for res in data.get("resources") or []:
        for group in (res.get("running") or [], res.get("waiting") or []):
            for unit in group:
                if id(unit) not in seen:
                    seen.add(id(unit))
                    _redact_unit(unit)
    return data


def my_positions_from_snapshot(
    data: Dict[str, Any],
    user_id: Optional[str],
    *,
    resource: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Extract ``user_id``'s waiting items from an unredacted ``snapshot()`` dict."""
    if not user_id:
        return []
    uid = str(user_id)
    want_res = str(resource).strip().lower() if resource and str(resource).strip() else None
    out: List[Dict[str, Any]] = []
    for res in data.get("resources") or []:
        res_name = str(res.get("name") or DEFAULT_RESOURCE)
        if want_res is not None and res_name != want_res:
            continue
        counts = res.get("counts") or {}
        for unit in res.get("waiting") or []:
            u = unit.get("user")
            if isinstance(u, dict) and str(u.get("id") or "") == uid:
                pos = int(unit.get("position") or 1)
                out.append(
                    {
                        "id": unit["id"],
                        "resource": res_name,
                        "resource_label_key": res.get("label_key") or f"queue.resource.{res_name}",
                        "resource_label": res.get("label") or res_name,
                        "kind": unit["kind"],
                        "title": unit.get("title"),
                        "ref": unit.get("ref"),
                        "position": pos,
                        "ahead": max(0, pos - 1),
                        "waiting": int(counts.get("waiting", 0)),
                        "running": int(counts.get("running", 0)),
                        "capacity": int(res.get("capacity", 1)),
                        "waited_s": int(unit.get("waited_s", 0)),
                    }
                )
    return out


def my_positions(
    user_id: Optional[str],
    *,
    resource: Optional[str] = None,
    config: Optional[dict] = None,
) -> List[Dict[str, Any]]:
    """Return ``user_id``'s currently waiting queue items across all (or one) resource."""
    if not user_id:
        return []
    data = snapshot(config=config)
    return my_positions_from_snapshot(data, user_id, resource=resource)


DEFAULT_STUCK_WAIT_S = 600  # 10 minutes


def diagnose_stuck_slots(
    *,
    max_wait_s: Optional[int] = None,
    config: Optional[dict] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Inspect ``work_queue.db`` without mutating it and flag stuck slots per resource.

    Flags two classes of problem per resource:
      - ``dead_running``: a ``running`` row whose owning PID is dead or whose
        heartbeat is older than ``HEARTBEAT_TIMEOUT_S``.
      - ``stuck_waiting``: a ``waiting`` row older than ``max_wait_s`` seconds
        (default 600s, overridable via ``work_queue.stuck_wait_seconds`` in
        ``config.yaml``).
    """
    cfg_raw = config if config is not None else _read_box_root_config_raw()
    wq_raw = (cfg_raw.get("work_queue") or {}) if isinstance(cfg_raw, dict) else {}
    if max_wait_s is None:
        raw_thresh = wq_raw.get("stuck_wait_seconds")
        max_wait_s = int(raw_thresh) if _is_int(raw_thresh) and raw_thresh > 0 else DEFAULT_STUCK_WAIT_S

    db_path = queue_db_path()
    ts = time.time() if now is None else float(now)

    by_resource: Dict[str, Dict[str, Any]] = {}
    for spec in list_resources():
        by_resource[spec.name] = {
            "name": spec.name,
            "label": spec.label or spec.name,
            "dead_running": [],
            "stuck_waiting": [],
        }

    if db_path.exists():
        conn = _connect(db_path)
        try:
            rows = conn.execute(
                "SELECT id, resource, kind, title, pid, enqueued_at, started_at, heartbeat_at, state "
                "FROM work_units WHERE state IN ('running', 'waiting')"
            ).fetchall()
        finally:
            conn.close()

        for row in rows:
            res_name = str(row["resource"] or DEFAULT_RESOURCE)
            bucket = by_resource.setdefault(
                res_name,
                {
                    "name": res_name,
                    "label": res_name,
                    "dead_running": [],
                    "stuck_waiting": [],
                },
            )
            state = str(row["state"])
            if state == "running":
                pid = int(row["pid"]) if row["pid"] is not None else 0
                hb = float(row["heartbeat_at"] or 0.0)
                started = float(row["started_at"] or row["enqueued_at"] or ts)
                reason: Optional[str] = None
                if pid <= 0 or not _pid_alive(pid):
                    reason = "dead_pid"
                elif hb > 0 and (ts - hb) > HEARTBEAT_TIMEOUT_S:
                    reason = "stale_heartbeat"
                if reason is not None:
                    bucket["dead_running"].append(
                        {
                            "id": row["id"],
                            "pid": pid,
                            "kind": row["kind"],
                            "title": row["title"],
                            "reason": reason,
                            "running_s": max(0, int(ts - started)),
                        }
                    )
            elif state == "waiting":
                enqueued = float(row["enqueued_at"] or ts)
                waited_s = max(0, int(ts - enqueued))
                if waited_s >= max_wait_s:
                    bucket["stuck_waiting"].append(
                        {
                            "id": row["id"],
                            "kind": row["kind"],
                            "title": row["title"],
                            "waited_s": waited_s,
                        }
                    )

    issues: List[str] = []
    resources_out = list(by_resource.values())
    for bucket in resources_out:
        res_name = bucket["name"]
        dead = bucket["dead_running"]
        stuck = bucket["stuck_waiting"]
        if dead:
            pids = ", ".join(str(d["pid"]) for d in dead[:3])
            issues.append(
                f"work-queue[{res_name}]: {len(dead)} stuck running slot(s) "
                f"(dead PID / stale heartbeat: {pids})"
            )
        if stuck:
            oldest = max(int(s["waited_s"]) for s in stuck)
            issues.append(
                f"work-queue[{res_name}]: {len(stuck)} waiting item(s) older than "
                f"{max_wait_s}s (oldest: {oldest}s)"
            )

    return {
        "healthy": len(issues) == 0,
        "max_wait_s": max_wait_s,
        "resources": resources_out,
        "issues": issues,
    }
