"""Python runtime layer for FG-33 local apps (P8-1 item 1.4).

Everything that touches the box goes through two root helpers, called with
``sudo -n`` from the ``hermes`` user only (never from the agent's
``hermes-tools`` shell, which reaches this module through allowlisted
``hermes tool …`` verbs):

* ``/usr/local/sbin/aquarium-app-helper <verb>`` with a JSON spec on stdin
  (``{"slug", "mode"}`` plus the verb's own fields, e.g. ``build`` takes
  ``sha``/``approval_ref``) and JSON on stdout. Verbs: ``allocate|build|start|
  stop|restart|route|unroute|set-secret|logs|status|remove`` (item 1.2 owns
  the helper; it re-validates every spec and refuses unknown fields).
* ``/usr/local/sbin/aquarium apps db <verb> <mode>`` (item 1.3) with a JSON
  object on stdin (``slug`` plus ``approval_ref``, ``migrations``,
  ``confirm``, ``backup_ref``), verbs
  ``create|migrate|status|suspend|resume|drop|archive|restore``.

:class:`HelperClient` builds those argv lists and validates the specs first, so
a bad slug or a prod verb without an approval never reaches sudo.
:class:`AppRuntime` is what the CLI verbs, the API routes and
``promote_tool``'s local promotion plan call. It checks C2 through the tool
registry, admission through ``hermes_cli.app_quota`` (item 1.6; skipped while
that module is absent), records ``app_deployments``/``tool_runtime`` rows and
C5 changes.

Paths (decision 4): a local app is served under the main site at
``/apps/<slug>`` (prod) and ``/apps-dev/<slug>`` (dev), the same paths as
``tool_scaffold.app_base_path`` (Next ``basePath``) and the front door.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import json
import logging
import os
import re
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from hermes_cli.access import Principal

logger = logging.getLogger(__name__)

HELPER = "/usr/local/sbin/aquarium-app-helper"
#: Item 2.6's egress helper: ``aquarium-app-egress set`` with ``{"slug", "mode",
#: "hosts"}`` on stdin replaces the instance's internet allowlist.
EGRESS_HELPER = "/usr/local/sbin/aquarium-app-egress"
PROVISIONER = "/usr/local/sbin/aquarium"
SUDO: Tuple[str, ...] = ("sudo", "-n")

MODES = ("dev", "prod")
HELPER_VERBS = (
    "allocate", "build", "start", "stop", "restart", "route", "unroute",
    "set-secret", "logs", "status", "remove",
)
DB_VERBS = ("create", "migrate", "status", "suspend", "resume", "drop", "archive", "restore")
#: Optional stdin fields per helper verb, besides ``slug``/``mode`` (the helper
#: refuses any other field).
HELPER_FIELDS: Dict[str, Tuple[str, ...]] = {
    "allocate": (), "start": ("limits",), "stop": (), "restart": ("limits",), "route": (), "unroute": (),
    "status": (), "build": ("sha", "approval_ref"), "logs": ("lines", "build"),
    "remove": ("confirm",), "set-secret": ("name", "value", "delete"),
}
#: Activating a prod release needs an approved ``approval_ref`` (the rows
#: ``promote_tool`` writes); every prod database verb but ``status`` too.
PROD_GATED_VERBS = frozenset({"build"})
PROD_GATED_DB_VERBS = frozenset({"create", "migrate", "suspend", "resume", "drop", "archive", "restore"})
#: The app's MCP bearer, delivered to the unit as a systemd credential.
MCP_TOKEN_NAME = "APP_MCP_TOKEN"

#: A local app's slug is its tool name and becomes a URL path segment and a
#: unit instance name, so it is stricter than a tool name.
#: Same rule as ``aquarium apps db`` (``deploy/aquarium.py`` ``APP_SLUG_RE``) and the helper.
SLUG_RE = re.compile(r"^[a-z](?:[a-z0-9-]{0,38}[a-z0-9])?$")
_REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
#: An ``apps db archive`` copy (the provisioner re-checks it is its own file).
_BACKUP_REF_RE = re.compile(r"^/[A-Za-z0-9_./-]{1,400}/lapp_[a-z0-9_]+-[0-9]{8}T[0-9]{6}Z-archive\.dump$")
_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")
_SECRET_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
#: Names a person may not set through the secrets form: the unit's own
#: environment, the DSNs and the runtime-managed MCP bearer (``APP_*``). The
#: helper refuses most of these too; this keeps them from reaching sudo.
USER_SECRET_RESERVED_PREFIXES = ("DATABASE_URL", "NEXT_PUBLIC_", "NODE_", "APP_", "CREDENTIALS_")
USER_SECRET_RESERVED_NAMES = frozenset({"PORT", "HOSTNAME", "HOME", "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH"})
#: Same host rule and default cap as ``deploy/aquarium-app-egress`` (the helper
#: re-checks both, and its admin policy may lower the cap).
MAX_EGRESS_HOSTS = 20
_EGRESS_HOST_RE = re.compile(
    r"^(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)
_EGRESS_REFUSED_SUFFIXES = (".local", ".internal", ".localhost", ".localdomain", ".lan", ".arpa")

PROD_PATH = "/apps/{slug}"
DEV_PATH = "/apps-dev/{slug}"

MAX_LOG_LINES = 500
MAX_OUTPUT_CHARS = 64 * 1024
HELPER_TIMEOUT_S = 30 * 60
BUILD_LOCK_POLL_S = 2.0
BUILD_LOCK_WAIT_TIMEOUT_S = HELPER_TIMEOUT_S
_BUILD_LOCK_BUSY_MARKERS = (
    "another build or live-edit session is running",
    "one slot box-wide",
)


def _is_build_lock_busy(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _BUILD_LOCK_BUSY_MARKERS)

TEMPLATES = ("minimal", "nextjs-supabase")
HOSTINGS = ("local", "external")
PROVIDERS = ("vercel", "railway", "aws_amplify", "alibaba_fc")

Runner = Callable[[List[str], Optional[str], float], Tuple[int, str, str]]


class HelperError(Exception):
    """A root helper refused or failed; the message is safe to show."""


class AdmissionRefused(Exception):
    """``app_quota.check_admission`` refused the act; the message names why."""

    def __init__(self, reason: str, *, needs_approval: bool = False) -> None:
        super().__init__(reason)
        self.needs_approval = needs_approval


def app_path(slug: str, mode: str) -> str:
    """Browser path of a local app instance on the main site."""
    validate_slug(slug)
    validate_mode(mode)
    return (PROD_PATH if mode == "prod" else DEV_PATH).format(slug=slug)


def validate_slug(slug: str) -> str:
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug) or "--" in slug:
        raise ValueError(
            f"Invalid app slug: {slug!r} (starts with a lowercase letter; letters, "
            "digits and single '-', at most 40 characters)"
        )
    return slug


def validate_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"Invalid mode: {mode!r}")
    return mode


def app_db_name(slug: str, mode: str) -> str:
    """``lapp_<id>_<mode>``: a slug-derived identifier plus a hash suffix."""
    validate_slug(slug)
    validate_mode(mode)
    ident = slug.replace("-", "_")[:30]
    return f"lapp_{ident}_{hashlib.sha256(slug.encode()).hexdigest()[:8]}_{mode}"


def endpoint_name(slug: str) -> str:
    """The app's FG-11 endpoint name (tools come out as ``mcp_la_<slug>_*``)."""
    return f"la-{validate_slug(slug)}"


def secret_ref(slug: str, mode: str) -> str:
    """Token file name under ``$HERMES_HOME/auth/mcp-secrets/`` for one instance."""
    return f"la-{validate_slug(slug)}-{validate_mode(mode)}"


def mcp_transport(port: int, slug: str, mode: str) -> dict:
    """The loopback Streamable-HTTP MCP transport of one instance (bearer auth)."""
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise HelperError(f"helper returned an invalid port: {port!r}")
    return {
        "type": "http",
        "url": f"http://127.0.0.1:{port}{app_path(slug, mode)}/api/mcp",
        "auth": "bearer",
    }


def validate_user_secret_name(name: Any) -> str:
    if not isinstance(name, str) or not _SECRET_NAME_RE.fullmatch(name):
        raise ValueError("A secret name is UPPER_SNAKE_CASE, at most 64 characters")
    if name in USER_SECRET_RESERVED_NAMES or name.startswith(USER_SECRET_RESERVED_PREFIXES):
        raise ValueError(f"{name} is reserved for the app runtime")
    return name


def validate_egress_hosts(hosts: Any) -> List[str]:
    """A sorted, de-duplicated list of public DNS names (a leading ``*.`` is allowed; no ports)."""
    if not isinstance(hosts, (list, tuple)):
        raise ValueError("hosts must be a list of host names")
    out = set()
    for raw in hosts:
        host = raw.strip().lower() if isinstance(raw, str) else ""
        if not _EGRESS_HOST_RE.fullmatch(host):
            raise ValueError(f"Not a public host name: {raw!r}")
        if host.endswith(_EGRESS_REFUSED_SUFFIXES):
            raise ValueError(f"Not a public host name: {raw!r}")
        out.add(host)
    if len(out) > MAX_EGRESS_HOSTS:
        raise ValueError(f"At most {MAX_EGRESS_HOSTS} egress hosts per app")
    return sorted(out)


def _default_runner(argv: List[str], stdin: Optional[str], timeout: float) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            argv, input=stdin, capture_output=True, text=True, timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {int(timeout)} s"
    return proc.returncode, proc.stdout, proc.stderr


def _cap(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = text or ""
    return text if len(text) <= limit else text[-limit:]


def _parse(stdout: str) -> dict:
    text = (stdout or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"output": _cap(text)}
    return data if isinstance(data, dict) else {"result": data}


class HelperClient:
    """Builds and runs the exact argv + stdin of the two root helpers."""

    def __init__(
        self,
        runner: Optional[Runner] = None,
        *,
        helper: str = HELPER,
        provisioner: str = PROVISIONER,
        sudo: Sequence[str] = SUDO,
        timeout: float = HELPER_TIMEOUT_S,
    ) -> None:
        self._run = runner or _default_runner
        self.helper = helper
        self.provisioner = provisioner
        self.sudo = tuple(sudo)
        self.timeout = timeout

    # -- argv + spec (pure; what the sudoers rules and helpers accept) -------

    def helper_argv(self, verb: str) -> List[str]:
        if verb not in HELPER_VERBS:
            raise ValueError(f"Unknown helper verb: {verb!r}")
        return [*self.sudo, self.helper, verb]

    def helper_spec(self, verb: str, spec: Dict[str, Any]) -> str:
        if verb not in HELPER_VERBS:
            raise ValueError(f"Unknown helper verb: {verb!r}")
        spec = {k: v for k, v in spec.items() if v is not None}
        if verb == "status" and spec.get("all"):
            if set(spec) != {"all"}:
                raise ValueError("status with all takes no other field")
            return json.dumps({"all": True}, sort_keys=True)
        extra = set(spec) - {"slug", "mode"} - set(HELPER_FIELDS[verb])
        if extra:
            raise ValueError(f"Unknown fields for helper {verb}: {sorted(extra)}")
        slug = validate_slug(spec.get("slug"))
        mode = validate_mode(spec.get("mode"))
        ref = spec.get("approval_ref")
        if ref is not None and not _REF_RE.fullmatch(str(ref)):
            raise ValueError(f"Invalid approval_ref: {ref!r}")
        if mode == "prod" and verb in PROD_GATED_VERBS and not ref:
            raise PermissionError(
                f"`{verb}` on a prod instance needs an approved approval_ref "
                "(promote the app first)"
            )
        if verb == "build" and not _SHA_RE.fullmatch(str(spec.get("sha", ""))):
            raise ValueError(f"Invalid release sha: {spec.get('sha')!r}")
        if verb == "remove" and spec.get("confirm") != slug:
            raise ValueError("remove needs confirm=<slug>")
        if verb == "set-secret" and not _SECRET_NAME_RE.fullmatch(str(spec.get("name", ""))):
            raise ValueError(f"Invalid secret name: {spec.get('name')!r}")
        if "lines" in spec:
            spec["lines"] = max(1, min(int(spec["lines"]), MAX_LOG_LINES))
        if "limits" in spec:
            limits = spec["limits"]
            if not isinstance(limits, dict) or set(limits) - set(UNIT_LIMIT_KEYS) or not all(
                isinstance(v, int) and not isinstance(v, bool) for v in limits.values()
            ):
                raise ValueError(f"Invalid unit limits: {limits!r}")
        return json.dumps(spec, sort_keys=True)

    def db_argv(self, verb: str, slug: str, mode: str) -> List[str]:
        if verb not in DB_VERBS:
            raise ValueError(f"Unknown apps db verb: {verb!r}")
        validate_slug(slug)
        validate_mode(mode)
        return [*self.sudo, self.provisioner, "apps", "db", verb, mode]

    def db_spec(
        self, verb: str, slug: str, mode: str, *, approval_ref: Optional[str] = None,
        migrations: Optional[List[Dict[str, str]]] = None, confirm: Optional[str] = None,
        backup_ref: Optional[str] = None,
    ) -> str:
        spec: Dict[str, Any] = {"slug": validate_slug(slug)}
        if approval_ref is not None:
            if not _REF_RE.fullmatch(approval_ref):
                raise ValueError(f"Invalid approval_ref: {approval_ref!r}")
            spec["approval_ref"] = approval_ref
        elif mode == "prod" and verb in PROD_GATED_DB_VERBS:
            raise PermissionError(f"`apps db {verb}` on prod needs an approved approval_ref")
        if migrations is not None:
            if verb != "migrate":
                raise ValueError("only migrate takes migrations")
            spec["migrations"] = [{"name": m["name"], "sql": m["sql"]} for m in migrations]
        if verb == "drop":
            if confirm != slug:
                raise ValueError("drop needs confirm=<slug>")
            spec["confirm"] = confirm
        if (backup_ref is not None) != (verb == "restore"):
            raise ValueError("restore needs backup_ref (the archive copy), and only restore takes it")
        if backup_ref is not None:
            if not _BACKUP_REF_RE.fullmatch(backup_ref):
                raise ValueError(f"Invalid backup_ref: {backup_ref!r}")
            spec["backup_ref"] = backup_ref
        if verb == "status" and set(spec) != {"slug"}:
            raise ValueError("apps db status takes no fields")
        return json.dumps(spec, sort_keys=True)

    # -- calls ---------------------------------------------------------------

    def _exec(self, argv: List[str], stdin: Optional[str], what: str) -> dict:
        code, out, err = self._run(argv, stdin, self.timeout)
        if code == 127:
            raise HelperError(
                f"{what}: not installed on this box ({argv[len(self.sudo)]}); "
                "the owner has to install the FG-33 app runtime first"
            )
        parsed = _parse(out)
        if code != 0 or parsed.get("ok") is False or (
            isinstance(parsed.get("error"), str) and code != 0
        ):
            detail = parsed.get("error") if isinstance(parsed.get("error"), str) else ""
            detail = detail or (_cap(err, 2000) or _cap(out, 2000)).strip() or f"exit {code}"
            fix = parsed.get("fix") if isinstance(parsed.get("fix"), str) else ""
            raise HelperError(f"{what} failed: {detail[:2000]}" + (f" ({fix[:300]})" if fix else ""))
        return parsed

    def call(self, verb: str, **spec: Any) -> dict:
        argv = self.helper_argv(verb)
        return self._exec(argv, self.helper_spec(verb, spec), f"aquarium-app-helper {verb}")

    def set_secret(
        self, slug: str, mode: str, name: str, *, value: Optional[str] = None,
        delete: bool = False,
    ) -> dict:
        """Set or delete one app secret (helper ``set-secret``); never logs the value."""
        name = validate_user_secret_name(name)
        if delete:
            if value is not None:
                raise ValueError("give either a value or delete, not both")
            return self.call("set-secret", slug=slug, mode=mode, name=name, delete=True)
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("a secret value must be a non-empty string")
        return self.call("set-secret", slug=slug, mode=mode, name=name, value=value)

    def set_egress(self, slug: str, mode: str, hosts: Sequence[str]) -> dict:
        """Replace an instance's internet allowlist through item 2.6's egress helper."""
        spec = {
            "slug": validate_slug(slug),
            "mode": validate_mode(mode),
            "hosts": validate_egress_hosts(hosts),
        }
        argv = [*self.sudo, EGRESS_HELPER, "set"]
        return self._exec(argv, json.dumps(spec, sort_keys=True), "aquarium-app-egress set")

    def db(
        self, verb: str, slug: str, mode: str, *, approval_ref: Optional[str] = None,
        migrations: Optional[List[Dict[str, str]]] = None, confirm: Optional[str] = None,
        backup_ref: Optional[str] = None,
    ) -> dict:
        argv = self.db_argv(verb, slug, mode)
        stdin = self.db_spec(verb, slug, mode, approval_ref=approval_ref,
                             migrations=migrations, confirm=confirm, backup_ref=backup_ref)
        return self._exec(argv, stdin, f"aquarium apps db {verb}")


# ---------------------------------------------------------------------------
# admission (item 1.6) — guarded so this layer works before it lands
# ---------------------------------------------------------------------------


def _verdict(result: Any) -> Tuple[str, str]:
    """Normalise ``check_admission``'s result to ``(verdict, reason)``."""
    if result is None or result is True:
        return "ok", ""
    if result is False:
        return "refused", "refused by the app quota policy"
    if isinstance(result, str):
        return result, ""
    if isinstance(result, (tuple, list)) and result:
        return str(result[0]), str(result[1]) if len(result) > 1 else ""
    if isinstance(result, dict):
        verdict = result.get("verdict") or result.get("status") or (
            "ok" if result.get("ok") else "refused"
        )
        return str(verdict), str(result.get("reason") or "")
    for attr in ("verdict", "status", "decision"):
        value = getattr(result, attr, None)
        if isinstance(value, str):
            return value, str(getattr(result, "reason", "") or "")
    ok = getattr(result, "ok", None)
    if isinstance(ok, bool):
        return ("ok" if ok else "refused"), str(getattr(result, "reason", "") or "")
    return "ok", ""


def check_admission(
    principal: Principal, action: str, *, usage: Any = None, box: Any = None, **context: Any,
) -> None:
    """Raise :class:`AdmissionRefused` unless ``app_quota`` admits ``action``.

    With item 1.6's pure ``check_admission(principal, action, *, usage, box,
    request)``, ``usage``/``box`` are measured by :func:`measure_usage`.
    """
    try:
        from hermes_cli import app_quota
    except ImportError:
        return
    check = getattr(app_quota, "check_admission", None)
    if check is None:
        return
    if usage is not None and box is not None:
        request_cls = getattr(app_quota, "AdmissionRequest", None)
        kwargs: Dict[str, Any] = {"usage": usage, "box": box}
        if request_cls is not None:
            kwargs["request"] = request_cls(tool=str(context.get("tool") or ""))
        result = check(principal, action, **kwargs)
    else:
        try:
            result = check(principal, action, **context)
        except TypeError:
            result = check(principal, action)
    if hasattr(result, "__await__"):
        raise RuntimeError("app_quota.check_admission must be synchronous here")
    verdict, reason = _verdict(result)
    if verdict == "ok":
        return
    if verdict == "needs_approval":
        raise AdmissionRefused(
            reason or f"{action} needs the owner's approval under the app quota policy",
            needs_approval=True,
        )
    raise AdmissionRefused(reason or f"{action} refused by the app quota policy")


async def measure_usage(registry: Any, principal: Principal) -> Tuple[Any, Any]:
    """``(MemberUsage, BoxUsage)`` for item 1.6's admission, or ``(None, None)``.

    Counts the member's local apps (registered, and running in either mode)
    from the registry and ``tool_runtime`` of the registry's mode; the box
    side is ``app_quota.probe_box`` (slice memory, MemAvailable, free space).
    """
    try:
        from hermes_cli import app_quota
    except ImportError:
        return None, None
    member_cls = getattr(app_quota, "MemberUsage", None)
    probe = getattr(app_quota, "probe_box", None)
    if member_cls is None or probe is None:
        return None, None
    conn = await registry.store.connect()
    try:
        rows = await conn.fetch(
            """
            SELECT t.name, t.owner_user_id, r.runtime_state
            FROM tools t LEFT JOIN tool_runtime r ON r.tool_id = t.id
            WHERE t.hosting = 'local'
            """
        ) if await conn.fetchval("SELECT to_regclass('tool_runtime')") is not None else await conn.fetch(
            "SELECT name, owner_user_id, NULL AS runtime_state FROM tools WHERE hosting = 'local'"
        )
    finally:
        await conn.close()
    mine = [r for r in rows if r["owner_user_id"] == principal.user_id]
    usage = member_cls(
        registered=frozenset(r["name"] for r in mine),
        running=frozenset(r["name"] for r in mine if r["runtime_state"] in ("running", "starting")),
    )
    box = await asyncio.to_thread(lambda: probe(apps_registered=len({r["name"] for r in rows})))
    return usage, box


#: Per-app limits the helper writes into each app's systemd unit (50-limits.conf).
UNIT_LIMIT_KEYS = ("memory_high_mb", "memory_max_mb", "cpu_quota_pct")


async def unit_limits(tool: Any) -> Optional[Dict[str, int]]:
    """The app owner's per-app memory/CPU limits, for the helper's ``start``/``restart``.

    ``app_quota`` resolves them from the owner's role tier (member or admin) and
    their per-person overrides; the root helper can read neither, so it gets them
    here (only ``hermes`` may run it) and still bounds-checks them. ``None`` (no
    owner, unlimited, or the stores are unreachable) leaves the helper's own
    defaults → app-quotas.yaml → Settings member tier.
    """
    owner_id = getattr(tool, "owner_user_id", None)
    if not owner_id:
        return None
    try:
        from hermes_cli import app_quota
        from hermes_cli.access import PrincipalStore
        from hermes_cli.config import load_config
        from hermes_cli.datastore import get_store

        store = get_store("supabase-app", "prod", config=load_config() or {})
        owner = await PrincipalStore(store).get(owner_id)
        if owner is None or not owner.active:
            return None
        per_app = (await app_quota.QuotaStore(store).limits_for(owner)).per_app
    except Exception as exc:  # noqa: BLE001 - the helper's own policy still applies
        logger.warning("app limits for %s: owner tier unavailable (%s)", getattr(tool, "name", "?"), exc)
        return None
    limits = {
        key: per_app[key] for key in UNIT_LIMIT_KEYS
        if isinstance(per_app.get(key), int) and not isinstance(per_app.get(key), bool)
    }
    return limits or None


async def admit(registry: Any, principal: Principal, action: str, **context: Any) -> None:
    usage, box = await measure_usage(registry, principal)
    check_admission(principal, action, usage=usage, box=box, **context)


# ---------------------------------------------------------------------------
# runtime
# ---------------------------------------------------------------------------


@dataclass
class LocalPromotion:
    """What the local promotion plan did (FG-33 §3.7), for ``promote_tool``."""

    slug: str
    release_sha: str
    tag: str
    port: int
    secret_ref: str
    transport: dict
    db_name: str
    backup_ref: Optional[str] = None
    applied_migrations: List[Any] = field(default_factory=list)


def _can_manage(principal: Principal, tool: Any) -> bool:
    if principal.role == "viewer":
        return False
    return (
        principal.is_owner
        or principal.role == "admin"
        or tool.owner_user_id == principal.user_id
    )


def _git_raw(repo: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise HelperError(f"git {args[0]} failed: {_cap(proc.stderr, 500).strip()}")
    return proc.stdout


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise HelperError(f"git {args[0]} failed: {_cap(proc.stderr, 500).strip()}")
    return proc.stdout.strip()


class AppRuntime:
    """Lifecycle of local apps: provision, build, start/stop, logs, promote, remove."""

    def __init__(
        self,
        helper: Optional[HelperClient] = None,
        *,
        tools_root: Optional[Path] = None,
        secrets_dir: Optional[Path] = None,
        config: Optional[dict] = None,
    ) -> None:
        self.helper = helper or HelperClient()
        #: Datastore config for the prod audit store (``None`` = config.yaml).
        self.config = config
        self._tools_root = tools_root
        self._secrets_dir = secrets_dir

    # -- paths ---------------------------------------------------------------

    @property
    def tools_root(self) -> Path:
        if self._tools_root is not None:
            return self._tools_root
        from hermes_constants import get_hermes_home

        return get_hermes_home() / "tools"

    @property
    def secrets_dir(self) -> Path:
        if self._secrets_dir is not None:
            return self._secrets_dir
        from tools.registry_mcp import _secrets_dir

        return _secrets_dir()

    def repo_for(self, tool: Any) -> Path:
        return Path(tool.repo_path) if getattr(tool, "repo_path", None) else self.tools_root / tool.name

    def write_secret(self, ref: str, token: str) -> None:
        """Store an instance's MCP bearer where ``registry_mcp.read_secret`` reads it."""
        if not token or not isinstance(token, str) or "\n" in token.strip():
            raise HelperError("helper returned no usable MCP token")
        directory = self.secrets_dir
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / ref
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, token.strip().encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(path, 0o600)

    # -- helper calls off the event loop -------------------------------------

    async def _call(self, verb: str, **spec: Any) -> dict:
        return await asyncio.to_thread(lambda: self.helper.call(verb, **spec))

    async def _call_build_waiting_for_lock(self, **spec: Any) -> dict:
        """Call helper ``build``, retrying while an external holder owns ``build.lock``."""
        import time

        deadline = time.monotonic() + BUILD_LOCK_WAIT_TIMEOUT_S
        logged = False
        while True:
            try:
                return await self._call("build", **spec)
            except HelperError as exc:
                if not _is_build_lock_busy(exc) or time.monotonic() >= deadline:
                    raise
                if not logged:
                    logger.info(
                        "app build %s: waiting for helper build.lock to clear",
                        spec.get("slug", "?"),
                    )
                    logged = True
                await asyncio.sleep(BUILD_LOCK_POLL_S)

    def _call_build_waiting_for_lock_sync(
        self,
        *,
        cancel_event: Optional[Any] = None,
        **spec: Any,
    ) -> dict:
        """Sync variant of ``_call_build_waiting_for_lock`` for ``promote_local``."""
        import time
        from hermes_cli import work_queue as _wq

        deadline = time.monotonic() + BUILD_LOCK_WAIT_TIMEOUT_S
        logged = False
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise _wq.QueueCancelled("Cancelled by caller", by_user=None)
            try:
                return self.helper.call("build", **spec)
            except HelperError as exc:
                if not _is_build_lock_busy(exc) or time.monotonic() >= deadline:
                    raise
                if not logged:
                    logger.info(
                        "app promote %s: waiting for helper build.lock to clear",
                        spec.get("slug", "?"),
                    )
                    logged = True
                if cancel_event is not None:
                    if cancel_event.wait(BUILD_LOCK_POLL_S):
                        raise _wq.QueueCancelled("Cancelled by caller", by_user=None) from exc
                else:
                    time.sleep(BUILD_LOCK_POLL_S)

    async def _db(self, verb: str, slug: str, mode: str, **kwargs: Any) -> dict:
        return await asyncio.to_thread(lambda: self.helper.db(verb, slug, mode, **kwargs))

    # -- tool resolution (C2) ------------------------------------------------

    @staticmethod
    async def resolve(registry: Any, principal: Principal, name: str, *, write: bool) -> Any:
        """The tool if ``principal`` may see it (else ``KeyError``, never a leak)."""
        tool = await registry.get_for_principal(principal, name)
        if tool is None:
            raise KeyError(f"No such tool: {name}")
        if write and not _can_manage(principal, tool):
            raise PermissionError(f"{principal.user_id} may not manage tool {name!r}")
        return tool

    @staticmethod
    def require_local(tool: Any) -> str:
        if getattr(tool, "hosting", None) != "local":
            raise ValueError(f"Tool {tool.name!r} is not a local app")
        return validate_slug(tool.name)

    @staticmethod
    def _store_for(registry: Any):
        from hermes_cli.app_store import AppStore

        return AppStore(registry.store)

    # -- provisioning (``hermes tool new --hosting local``) ------------------

    def allocate(self, slug: str, mode: str) -> Tuple[int, str]:
        """Allocate the instance port and mint its MCP bearer; returns ``(port, secret_ref)``.

        The token goes to the unit as the ``APP_MCP_TOKEN`` credential (helper
        ``set-secret``) and to ``$HERMES_HOME/auth/mcp-secrets/<secret_ref>``
        for the agent's MCP client. It is never stored in a registry row.
        """
        out = self.helper.call("allocate", slug=slug, mode=mode)
        port = out.get("port")
        mcp_transport(port, slug, mode)
        token = secrets.token_urlsafe(32)
        self.helper.call("set-secret", slug=slug, mode=mode, name=MCP_TOKEN_NAME, value=token)
        ref = secret_ref(slug, mode)
        self.write_secret(ref, token)
        return port, ref

    @staticmethod
    def migrations(repo: Path, sha: str) -> List[Dict[str, str]]:
        """``supabase/migrations/*.sql`` at ``sha``, for ``apps db migrate``."""
        names = _git(repo, "ls-tree", "--name-only", sha, "supabase/migrations/").split()
        return [
            {"name": Path(n).name, "sql": _git_raw(repo, "show", f"{sha}:{n}")}
            for n in sorted(names) if n.endswith(".sql")
        ]

    async def record_dev_database(self, registry: Any, tool: Any, provisioned: dict) -> dict:
        store = self._store_for(registry)
        await store.initialize()
        db = await store.upsert_database(
            tool.id, "dev", provisioned.get("database") or app_db_name(tool.name, "dev"),
            status="ready",
        )
        await store.set_runtime(tool.id, runtime="local", unit=f"aquarium-app@{tool.name}-dev",
                                port=provisioned.get("port"), runtime_state="stopped")
        return db.as_dict()

    # -- build / start / stop / restart --------------------------------------

    async def build(
        self,
        registry: Any,
        principal: Principal,
        name: str,
        *,
        on_wait: Optional[Callable[[Any], None]] = None,
    ) -> dict:
        """Build the ``dev`` HEAD into a release and (re)start the dev instance."""
        from hermes_cli import work_queue as _wq

        mode = registry.mode
        if mode != "dev":
            raise PermissionError(
                "prod releases are built only by `hermes tool promote` (after approval)"
            )
        tool = await self.resolve(registry, principal, name, write=True)
        slug = self.require_local(tool)
        await admit(registry, principal, "build", tool=tool.name, mode=mode)
        sha = await asyncio.to_thread(
            _git, self.repo_for(tool), "rev-parse", "--verify", "dev^{commit}"
        )
        store = self._store_for(registry)
        await store.initialize()

        wait_positions: List[Dict[str, Any]] = []

        def _handle_wait(pos: _wq.QueuePosition) -> None:
            wait_positions.append(
                {
                    "resource": pos.resource,
                    "position": pos.position,
                    "ahead": pos.ahead,
                    "waiting": pos.waiting,
                    "running": pos.running,
                    "capacity": pos.capacity,
                }
            )
            logger.info(
                "app build %s: Waiting · #%d in App builds (%d/%d running)",
                slug,
                pos.position,
                pos.running,
                pos.capacity,
            )
            if on_wait is not None:
                on_wait(pos)

        spec = _wq.WorkSpec(
            resource="app-build",
            kind="build",
            profile=os.environ.get("HERMES_PROFILE") or "default",
            title=f"Build {slug}",
            ref={"type": "build", "tool": slug, "mode": mode, "sha": sha[:12]},
            user_id=getattr(principal, "user_id", None),
            role=getattr(principal, "role", None),
            watched=True,
        )
        slot = await _wq.acquire_async(spec, on_wait=_handle_wait)
        try:
            await store.set_tool_build(tool.id, "building")
            await store.set_runtime(tool.id, runtime="local", runtime_state="building")
            try:
                migrations = await asyncio.to_thread(self.migrations, self.repo_for(tool), sha)
                await self._db("migrate", slug, mode, migrations=migrations)
                built = await self._call_build_waiting_for_lock(slug=slug, mode=mode, sha=sha)
                started = await self._call("restart", slug=slug, mode=mode, limits=await unit_limits(tool))
                await self._call("route", slug=slug, mode=mode)
            except HelperError as exc:
                await store.set_tool_build(tool.id, "failed")
                await store.set_runtime(tool.id, runtime="local", runtime_state="failed")
                await store.record_deployment(
                    tool.id, mode=mode, target="dev", source_sha=sha,
                    actor_user_id=principal.user_id, ready_state="failed", error=str(exc),
                )
                raise
        finally:
            slot.release()
        await store.set_tool_build(tool.id, "ready", release_sha=sha)
        await store.set_runtime(
            tool.id, runtime="local", unit=f"aquarium-app@{slug}-{mode}",
            port=started.get("port") or built.get("port"), runtime_state="running",
        )
        deployment = await store.record_deployment(
            tool.id, mode=mode, target="dev", source_sha=sha,
            actor_user_id=principal.user_id, ready_state="ready", url=app_path(slug, mode),
        )
        source_publish = await self.publish_source(tool)
        await self._record(registry, principal, tool, f"hermes tool build {slug}",
                           {"release_sha": sha, "deployment": deployment,
                            "source_publish": source_publish})
        review_notification = await self._maybe_raise_review_notification(tool)
        project_delivery = await self._maybe_deliver_to_project(
            registry, principal, slug, mode
        )
        out = {"tool": slug, "mode": mode, "release_sha": sha, "deployment": deployment,
               "path": app_path(slug, mode), "log": _cap(built.get("output", ""), 4000),
               "source_publish": source_publish,
               "review_notification_id": review_notification,
               "project_delivery": project_delivery}
        if wait_positions:
            out["queue_waited"] = True
            out["queue_wait_positions"] = wait_positions
        return out

    async def _maybe_deliver_to_project(
        self, registry: Any, principal: Any, slug: str, mode: str
    ) -> Optional[Dict[str, Any]]:
        """Auto-link and deliver a built app to its project (CLI or Tools-page build)."""
        try:
            from hermes_cli import projects_links_apps as app_links

            built_tool = await registry.get_for_principal(principal, slug)
            if built_tool is None:
                return None
            return await app_links.auto_link_app(
                built_tool, principal, registry, deliver=True, mode=mode
            )
        except Exception as exc:  # noqa: BLE001 - best-effort auto-deliver
            logger.warning("app build %s: could not auto-deliver to project: %s", slug, exc)
            return None

    async def _maybe_raise_review_notification(self, tool: Any) -> Optional[str]:
        """Raise one deduped Needs You review item on first successful dev build."""
        try:
            from hermes_cli.app_store import AppStore
            from hermes_cli.datastore import get_store
            from hermes_cli.human_comms import (
                NOTIFICATIONS_TABLE,
                NotificationStore,
            )
            from hermes_cli.tools_registry import ToolRegistry

            if getattr(tool, "lifecycle_state", None) in ("purged", "archived"):
                return None
            dev_store = get_store("supabase-app", "dev", config=self.config)
            dev_app_store = AppStore(dev_store)
            await dev_app_store.initialize()
            dev_rt = await dev_app_store.get_runtime(tool.id)
            if (dev_rt or {}).get("lifecycle_state") in ("purged", "archived"):
                return None

            prod_store = get_store("supabase-app", "prod", config=self.config)
            prod_reg = ToolRegistry(prod_store)
            await prod_reg.initialize()
            if await prod_reg.get(tool.name) is not None:
                return None

            notif_store = NotificationStore(prod_store)
            await notif_store.initialize()
            dedupe_key = f"app-review:{tool.name}"
            conn = await prod_store.connect()
            try:
                existing_id = await conn.fetchval(
                    f"SELECT id FROM {NOTIFICATIONS_TABLE} WHERE dedupe_key = $1 LIMIT 1",
                    dedupe_key,
                )
            finally:
                await conn.close()
            if existing_id is not None:
                return str(existing_id)

            label = tool.display_name or tool.name
            preview_path = app_path(tool.name, "dev") + "/"
            href = f"/tools/{tool.name}?mode=dev"
            res = await notif_store.create(
                kind="proactive_ask",
                target_user_id=tool.owner_user_id,
                title=f"Review your new app {label}",
                body=f"Preview built at {preview_path}. Open {href} to review and promote.",
                dedupe_key=dedupe_key,
                visibility=tool.visibility,
                context={
                    "tool_name": tool.name,
                    "mode": "dev",
                    "preview_path": preview_path,
                    "href": href,
                },
            )
            return res.notification.id if res.notification is not None else None
        except Exception as exc:  # noqa: BLE001 - best-effort notification
            logger.warning("app %s: could not create review notification: %s", tool.name, exc)
            return None

    async def control(self, registry: Any, principal: Principal, name: str, verb: str) -> dict:
        """``start|stop|restart`` the instance of the registry's mode."""
        if verb not in ("start", "stop", "restart"):
            raise ValueError(f"Unknown control verb: {verb!r}")
        mode = registry.mode
        tool = await self.resolve(registry, principal, name, write=True)
        slug = self.require_local(tool)
        store = self._store_for(registry)
        await store.initialize()
        approval_ref = None
        if mode == "prod":
            approval_ref = await store.latest_approval_ref(tool.id)
            if approval_ref is None:
                raise PermissionError(f"{slug!r} has no approved prod release; promote it first")
        if verb != "stop":
            await admit(registry, principal, "start", tool=tool.name, mode=mode)
            if not tool.release_sha:
                raise ValueError(f"{slug!r} has no release yet; run `hermes tool build {slug}`")
        out = await self._call(verb, slug=slug, mode=mode)
        state = "stopped" if verb == "stop" else "running"
        runtime = await store.set_runtime(
            tool.id, runtime="local", unit=f"aquarium-app@{slug}-{mode}", runtime_state=state,
            **({"port": out["port"]} if isinstance(out.get("port"), int) else {}),
        )
        await self._record(registry, principal, tool, f"hermes tool {verb} {slug}",
                           {"mode": mode, "runtime_state": state})
        return {"tool": slug, "mode": mode, "runtime_state": runtime["runtime_state"]}

    async def wake(self, registry: Any, principal: Principal, name: str) -> dict:
        """Start an idle-stopped dev instance for anyone who may open it (FG-33 decision 7).

        The front door calls this on a page visit. ``state`` is ``running``
        (answering on its port), ``starting``, ``stopped`` (a person's Stop
        holds it down), ``failed`` (crashed; a person restarts it) or
        ``no_release``. Reading is enough: the instance was
        admitted when it was built or started, and the helper still checks box
        memory and applies the app owner's limits.
        """
        if registry.mode != "dev":
            raise ValueError("only dev previews start on a visit")
        tool = await self.resolve(registry, principal, name, write=False)
        slug = self.require_local(tool)
        if not tool.release_sha:
            return {"tool": slug, "mode": "dev", "state": "no_release"}
        live = await self._call("status", slug=slug, mode="dev")
        if live.get("active_state") == "active":
            return {"tool": slug, "mode": "dev",
                    "state": "running" if live.get("listening") else "starting"}
        if live.get("active_state") in ("activating", "reloading"):
            return {"tool": slug, "mode": "dev", "state": "starting"}
        if live.get("active_state") == "failed":
            # A crash loop stays down until a person restarts it; a visit's
            # start would reset systemd's restart limit on every reload.
            return {"tool": slug, "mode": "dev", "state": "failed"}
        if live.get("stopped_by_owner"):
            return {"tool": slug, "mode": "dev", "state": "stopped"}
        try:
            out = await self._call("start", slug=slug, mode="dev", limits=await unit_limits(tool))
        except HelperError as exc:
            if "cannot start" in str(exc):
                raise AdmissionRefused(str(exc)) from exc
            raise
        store = self._store_for(registry)
        await store.initialize()
        await store.set_runtime(
            tool.id, runtime="local", unit=f"aquarium-app@{slug}-dev", runtime_state="running",
            **({"port": out["port"]} if isinstance(out.get("port"), int) else {}),
        )
        return {"tool": slug, "mode": "dev",
                "state": "running" if out.get("listening") else "starting"}

    # -- reads ---------------------------------------------------------------

    async def logs(self, registry: Any, principal: Principal, name: str, *, lines: int = 200) -> dict:
        tool = await self.resolve(registry, principal, name, write=True)
        slug = self.require_local(tool)
        out = await self._call("logs", slug=slug, mode=registry.mode, lines=lines)
        text = out.get("lines") if out.get("lines") is not None else out.get("output", "")
        if isinstance(text, list):
            text = "\n".join(str(x) for x in text)
        return {"tool": slug, "mode": registry.mode, "lines": _cap(str(text or ""))}

    async def runtime(self, registry: Any, principal: Principal, name: str) -> dict:
        tool = await self.resolve(registry, principal, name, write=False)
        store = self._store_for(registry)
        await store.initialize()
        payload = {
            "tool": tool.name, "mode": registry.mode, "hosting": tool.hosting,
            "build_state": tool.build_state, "release_sha": tool.release_sha,
            "runtime": await store.get_runtime(tool.id),
            "deployments": await store.list_deployments(tool.id, limit=10),
        }
        if tool.hosting == "local":
            payload["path"] = app_path(tool.name, registry.mode)
        return payload

    async def status(self, registry: Any, principal: Principal, name: str) -> dict:
        """Live helper status of the instance, mirrored into ``tool_runtime``."""
        tool = await self.resolve(registry, principal, name, write=False)
        slug = self.require_local(tool)
        out = await self._call("status", slug=slug, mode=registry.mode)
        store = self._store_for(registry)
        await store.initialize()
        active = out.get("active_state") == "active" if "active_state" in out else out.get("active")
        if isinstance(active, bool):
            await store.set_runtime(
                tool.id, runtime="local",
                runtime_state="running" if active else (
                    "idle_stopped" if registry.mode == "dev" and tool.release_sha else "stopped"
                ),
            )
        payload = await self.runtime(registry, principal, name)
        payload["live"] = {k: v for k, v in out.items() if k in (
            "active_state", "sub_state", "port", "base_path", "release", "active_since",
            "memory_bytes", "restarts", "routed")}
        return payload

    async def database(self, registry: Any, principal: Principal, name: str) -> dict:
        tool = await self.resolve(registry, principal, name, write=False)
        slug = self.require_local(tool)
        store = self._store_for(registry)
        await store.initialize()
        db = await store.get_database(tool.id, registry.mode)
        payload = {"tool": slug, "mode": registry.mode, "database": db.as_dict() if db else None}
        if db is not None and _can_manage(principal, tool):
            try:
                live = await self._db("status", slug, registry.mode)
            except HelperError as exc:
                live = {"error": str(exc)}
            payload["live"] = {k: v for k, v in live.items() if k != "dsn"}
        return payload

    def preview(self, tool: Any, mode: str) -> str:
        return app_path(self.require_local(tool), mode)

    async def doctor(self, registries: Dict[str, Any], principal: Principal) -> dict:
        """Reconcile registry rows × helper instances × app databases (read-only)."""
        problems: List[dict] = []
        try:
            status = await self._call("status", all=True)
            instances = status.get("instances") or []
        except HelperError as exc:
            return {"ok": False, "problems": [{"kind": "helper", "detail": str(exc)}]}
        live = {(i.get("slug"), i.get("mode")): i for i in instances if isinstance(i, dict)}
        problems.extend({"kind": "host", "detail": d} for d in status.get("host_problems") or [])
        from urllib.parse import urlparse
        from hermes_cli import projects_db
        from hermes_cli.projects_links_apps import LINK_KIND, _APP_PATH_ANY_RE, is_loopback_ref

        seen = set()
        sees_all = principal.is_owner or principal.role == "admin"
        linked_tool_slugs: set[str] = set()
        loopback_deliveries: List[dict] = []
        loopback_links: List[dict] = []
        if projects_db.projects_db_path().exists():
            try:
                with projects_db.connect_closing() as pconn:
                    for row in pconn.execute(
                        "SELECT ref FROM project_links WHERE kind = ?", (LINK_KIND,)
                    ).fetchall():
                        if row[0]:
                            linked_tool_slugs.add(str(row[0]))
                    if sees_all:
                        for row in pconn.execute(
                            "SELECT id, output_id, link_ref FROM project_output_deliveries "
                            "WHERE link_ref IS NOT NULL"
                        ).fetchall():
                            if is_loopback_ref(row["link_ref"]) is not None:
                                loopback_deliveries.append({
                                    "kind": "loopback_delivery",
                                    "delivery_id": row["id"],
                                    "output_id": row["output_id"],
                                    "link_ref": row["link_ref"],
                                })
                        for row in pconn.execute(
                            "SELECT project_id, ref FROM project_links WHERE kind = 'url'"
                        ).fetchall():
                            if is_loopback_ref(row["ref"]) is not None:
                                loopback_links.append({
                                    "kind": "loopback_link",
                                    "project_id": row["project_id"],
                                    "ref": row["ref"],
                                })
            except Exception as exc:  # noqa: BLE001 - best-effort projects scan
                logger.warning("app doctor: could not scan projects db: %s", exc)

        tools_by_mode: Dict[str, Dict[str, Any]] = {}
        lifecycles_by_mode: Dict[str, Dict[str, Optional[str]]] = {}
        purged_mode_slugs: set[tuple[str, str]] = set()
        for mode, registry in registries.items():
            store = self._store_for(registry)
            await store.initialize()
            tools = {t.id: t for t in await registry.list_for_principal(principal)}
            active_tools: Dict[str, Any] = {}
            mode_lifecycles: Dict[str, Optional[str]] = {}
            for tool in tools.values():
                if tool.hosting != "local":
                    active_tools[tool.name] = tool
                    continue
                seen.add((tool.name, mode))
                lifecycle = (await store.get_runtime(tool.id) or {}).get("lifecycle_state")
                mode_lifecycles[tool.name] = lifecycle
                if lifecycle == "purged":
                    purged_mode_slugs.add((tool.name, mode))
                    continue
                active_tools[tool.name] = tool
                if tool.release_sha and lifecycle != "archived" and (tool.name, mode) not in live:
                    problems.append({"kind": "missing_instance", "tool": tool.name, "mode": mode})
                db = await store.get_database(tool.id, mode)
                if db is None or db.status in ("dropped", "failed"):
                    problems.append({"kind": "missing_database", "tool": tool.name, "mode": mode})
                if (
                    not getattr(tool, "project_slug", None)
                    and not getattr(tool, "origin_session_id", None)
                    and tool.name not in linked_tool_slugs
                ):
                    problems.append({"kind": "missing_origin", "tool": tool.name, "mode": mode})
                expected_path = app_path(tool.name, mode)
                raw_url = (tool.web_url or "").strip()
                if is_loopback_ref(raw_url) is not None:
                    problems.append({
                        "kind": "loopback_web_url",
                        "tool": tool.name,
                        "mode": mode,
                        "web_url": raw_url,
                    })
                elif raw_url and raw_url.rstrip("/") != expected_path:
                    problems.append({
                        "kind": "unreachable_address",
                        "tool": tool.name,
                        "mode": mode,
                        "web_url": raw_url,
                        "expected": expected_path + "/",
                    })
                elif not raw_url and tool.release_sha:
                    problems.append({
                        "kind": "unreachable_address",
                        "tool": tool.name,
                        "mode": mode,
                        "web_url": None,
                        "expected": expected_path + "/",
                    })
            tools_by_mode[mode] = active_tools
            lifecycles_by_mode[mode] = mode_lifecycles
            if sees_all:
                for db in await store.list_databases():
                    if db.tool_id not in tools and db.status != "dropped":
                        problems.append({"kind": "orphan_database", "db_name": db.db_name,
                                         "mode": mode})

        def _ref_for_purged_app(ref: Optional[str]) -> bool:
            if not purged_mode_slugs:
                return False
            parsed = urlparse(str(ref or "").strip())
            match = _APP_PATH_ANY_RE.match(parsed.path or "")
            if not match:
                return False
            ref_mode = "dev" if match.group(1) == "apps-dev" else "prod"
            return (match.group(2), ref_mode) in purged_mode_slugs

        for item in loopback_deliveries:
            if not _ref_for_purged_app(item.get("link_ref")):
                problems.append(item)
        for item in loopback_links:
            if not _ref_for_purged_app(item.get("ref")):
                problems.append(item)

        # Check built dev-only apps have a review notification.
        prod_reg = registries.get("prod")
        dev_tools = tools_by_mode.get("dev") or {}
        prod_tools = tools_by_mode.get("prod") or {}
        dev_lifecycles = lifecycles_by_mode.get("dev") or {}
        if prod_reg is not None and dev_tools:
            review_keys: Optional[set[str]] = None
            try:
                from hermes_cli.human_comms import NOTIFICATIONS_TABLE

                conn = await prod_reg.store.connect()
                try:
                    if await conn.fetchval(f"SELECT to_regclass('{NOTIFICATIONS_TABLE}')") is not None:
                        rows = await conn.fetch(
                            f"SELECT dedupe_key FROM {NOTIFICATIONS_TABLE} "
                            "WHERE dedupe_key LIKE 'app-review:%'"
                        )
                        review_keys = {str(r["dedupe_key"]) for r in rows}
                finally:
                    await conn.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("app doctor: could not check review notifications: %s", exc)
            if review_keys is not None:
                for slug, tool in dev_tools.items():
                    if tool.hosting != "local" or slug in prod_tools:
                        continue
                    if dev_lifecycles.get(slug) in ("purged", "archived"):
                        continue
                    if tool.build_state == "ready" and f"app-review:{slug}" not in review_keys:
                        problems.append({
                            "kind": "missing_review_item",
                            "tool": slug,
                            "mode": "dev",
                        })

        if sees_all:
            for (slug, mode) in sorted(k for k in live if k not in seen and None not in k):
                problems.append({"kind": "orphan_instance", "tool": slug, "mode": mode})
        from hermes_cli.app_clone_doctor import check_rea_runtime

        rea_clone = check_rea_runtime(self.config)
        if rea_clone.get("enabled") and not rea_clone.get("ok"):
            problems.extend(rea_clone.get("problems") or [])
        return {"ok": not problems, "problems": problems, "rea_clone": rea_clone}

    # -- remove (one explicit confirmation; irreversible) ---------------------

    async def remove(self, registry: Any, principal: Principal, name: str, *, confirm: str) -> dict:
        """Delete an app in the registry's mode: instance, database, rows."""
        mode = registry.mode
        tool = await self.resolve(registry, principal, name, write=True)
        if confirm != tool.name:
            raise ValueError(
                f"Removing {tool.name!r} deletes its {mode} data for good; "
                f"confirm by passing the tool name ({tool.name!r})"
            )
        store = self._store_for(registry)
        await store.initialize()
        dropped = None
        if tool.hosting == "local":
            slug = validate_slug(tool.name)
            approval_ref = None
            if mode == "prod":
                approval_ref = await self._approve(registry, principal, "tool.remove", slug)
            await self._call("remove", slug=slug, mode=mode, confirm=slug)
            db = await store.get_database(tool.id, mode)
            if db is not None and db.status != "dropped":
                out = await self._db("drop", slug, mode, approval_ref=approval_ref, confirm=slug)
                await store.upsert_database(tool.id, mode, db.db_name, status="dropped",
                                            last_backup_ref=out.get("backup_ref"))
                dropped = db.db_name
            try:
                (self.secrets_dir / secret_ref(slug, mode)).unlink()
            except OSError:
                pass
        await store.forget_tool(tool.id)
        if tool.mcp_endpoint_ref:
            await _delete_endpoint(registry, tool.mcp_endpoint_ref)
        await registry.delete(principal, tool.name)
        await self._record(registry, principal, tool, f"hermes tool delete {tool.name}",
                           {"mode": mode, "dropped_database": dropped}, reversible=False)
        return {"tool": tool.name, "mode": mode, "removed": True, "dropped_database": dropped}

    # -- source publishing (decision 14) -------------------------------------

    async def publish_source(self, tool: Any) -> dict:
        """Push the app's git history to GitHub when Settings has a token.

        Best-effort: never raises, so a GitHub problem never fails the app
        operation. Without a token (or box git) it is a no-op and the source
        stays in the local repo. The result says what happened.
        """
        from hermes_cli import app_source_publish
        from hermes_cli.datastore import get_store

        slug = getattr(tool, "name", "")
        try:
            out = await app_source_publish.publish_app_source(
                slug, self.repo_for(tool),
                app_store=get_store("supabase-app", "prod", config=self.config),
            )
        except Exception as exc:  # noqa: BLE001 - publishing is best-effort
            logger.warning("app %s: source not pushed to GitHub (%s)", slug, type(exc).__name__)
            return {"published": False, "reason": "error", "error": "publishing failed"}
        if out.get("published"):
            logger.info("app %s: source pushed to GitHub %s", slug, out.get("repo"))
        elif out.get("reason") != "local-only":
            logger.warning("app %s: source not pushed to GitHub: %s", slug, out.get("error"))
        return out

    # -- promotion (called by tools_registry.promote_tool after C6) ----------

    def promote_local(
        self,
        tool: Any,
        *,
        approval_ref: str,
        has_prod_db: bool,
        limits: Optional[Dict[str, int]] = None,
        principal: Any = None,
        actor: Optional[str] = None,
        on_wait: Optional[Callable[[Any], None]] = None,
        cancel_event: Optional[Any] = None,
    ) -> LocalPromotion:
        """FG-33 §3.7 steps 1-3: tag ``vN`` on ``main``, migrate prod, build, flip, restart.

        ``approval_ref`` must already be committed as an approved row, because
        the provisioner and the helper check it before any prod verb.
        """
        from hermes_cli import work_queue as _wq

        slug = self.require_local(tool)
        repo = self.repo_for(tool)
        sha = _git(repo, "rev-parse", "--verify", "dev^{commit}")

        def _handle_wait(pos: _wq.QueuePosition) -> None:
            logger.info(
                "app promote %s: Waiting · #%d in App builds (%d/%d running)",
                slug,
                pos.position,
                pos.running,
                pos.capacity,
            )
            if on_wait is not None:
                on_wait(pos)

        spec = _wq.WorkSpec(
            resource="app-build",
            kind="build",
            profile=os.environ.get("HERMES_PROFILE") or "default",
            title=f"Promote {slug}",
            ref={"type": "build", "tool": slug, "mode": "prod", "sha": sha[:12]},
            user_id=getattr(principal, "user_id", None) or actor,
            role=getattr(principal, "role", None),
            watched=True,
        )
        with _wq.acquire(spec, on_wait=_handle_wait, cancel_event=cancel_event):
            import contextlib
            import fcntl

            lock_dir = repo / ".git" if (repo / ".git").is_dir() else repo
            lock_path = lock_dir / "promote.lock"
            with contextlib.ExitStack() as stack:
                lock_fh = stack.enter_context(open(lock_path, "a+", encoding="utf-8"))
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                stack.callback(fcntl.flock, lock_fh.fileno(), fcntl.LOCK_UN)

                has_main = subprocess.run(  # noqa: S603
                    ["git", "-C", str(repo), "rev-parse", "--verify", "-q", "main^{commit}"],
                    capture_output=True, text=True, check=False,
                ).returncode == 0
                if has_main and subprocess.run(  # noqa: S603
                    ["git", "-C", str(repo), "merge-base", "--is-ancestor", "main", sha],
                    capture_output=True, check=False,
                ).returncode != 0:
                    raise HelperError(f"`main` of {slug!r} is not an ancestor of `dev`; refusing a non-fast-forward promote")
                tags = _git(repo, "tag", "--list", "v*").split()
                numbers = [int(t[1:]) for t in tags if t[1:].isdigit()]
                tag = f"v{max(numbers, default=0) + 1}"

                created = {}
                if not has_prod_db:
                    created = self.helper.db("create", slug, "prod", approval_ref=approval_ref)
                migrated = self.helper.db("migrate", slug, "prod", approval_ref=approval_ref,
                                          migrations=self.migrations(repo, sha))
                self._call_build_waiting_for_lock_sync(
                    cancel_event=cancel_event,
                    slug=slug,
                    mode="prod",
                    sha=sha,
                    approval_ref=approval_ref,
                )
                port, ref = self.allocate(slug, "prod")
                self.helper.call("restart", slug=slug, mode="prod", limits=limits)
                self.helper.call("route", slug=slug, mode="prod")
                _git(repo, "update-ref", "refs/heads/main", sha)
                _git(repo, "tag", tag, sha)

        return LocalPromotion(
            slug=slug, release_sha=sha, tag=tag, port=port, secret_ref=ref,
            transport=mcp_transport(port, slug, "prod"),
            db_name=migrated.get("database") or created.get("database") or app_db_name(slug, "prod"),
            backup_ref=migrated.get("backup_ref"),
            applied_migrations=list(migrated.get("applied") or migrated.get("applied_migrations") or []),
        )

    async def record_promotion(
        self, connection: Any, prod_tool_id: str, plan: LocalPromotion, *,
        actor: str, approval_ref: str, change_ref: str,
    ) -> None:
        """Mirror a local promotion into the prod schema's runtime tables."""
        from hermes_cli.app_store import AppStore

        store = AppStore(_NoStore())
        await store.initialize(connection=connection)
        await store.upsert_database(
            prod_tool_id, "prod", plan.db_name, status="ready",
            last_backup_ref=plan.backup_ref, applied_migrations=plan.applied_migrations,
            connection=connection,
        )
        await store.record_deployment(
            prod_tool_id, mode="prod", target="prod", source_sha=plan.release_sha,
            actor_user_id=actor, ready_state="ready", approval_ref=approval_ref,
            change_ref=change_ref, url=app_path(plan.slug, "prod"),
            connection=connection,
        )
        await store.set_runtime(
            prod_tool_id, runtime="local", unit=f"aquarium-app@{plan.slug}-prod",
            port=plan.port, runtime_state="running", connection=connection,
        )

    # -- audit ---------------------------------------------------------------

    async def _approve(self, registry: Any, principal: Principal, action: str, slug: str) -> str:
        """Commit the explicit confirmation as an approved C6 row the helpers can check."""
        from hermes_cli.changes import initialize_changes
        from hermes_cli.datastore import app_schema, get_store

        prod_store = get_store("supabase-app", "prod", config=self.config)
        ref = f"apr_{uuid.uuid4().hex}"
        conn = await prod_store.connect()
        try:
            await initialize_changes(conn)
            await conn.execute(
                f"INSERT INTO {app_schema('prod')}.approvals (id, action, target_ref, actor, decision) "
                "VALUES ($1, $2, $3, $4, 'approved')",
                ref, action, f"tool:{slug}", principal.user_id,
            )
        finally:
            await conn.close()
        return ref

    async def _record(
        self, registry: Any, principal: Principal, tool: Any, action: str, payload: dict,
        *, reversible: bool = True,
    ) -> None:
        """A pre-approved C5 change; best-effort like ``tool_cmd._record_provenance``."""
        from hermes_cli.changes import ChangeLog, initialize_changes
        from hermes_cli.datastore import get_store

        op = {"op": "record", "path": f"/tools/{tool.name}", "value": payload}
        try:
            prod_store = get_store("supabase-app", "prod", config=self.config)
            conn = await prod_store.connect()
            try:
                await initialize_changes(conn)
            finally:
                await conn.close()
            await ChangeLog(prod_store).record(
                actor_user_id=principal.user_id, target_kind="code", op=[op],
                inverse_op=[op] if reversible else None, reversible=reversible,
                action=action, target_ref=tool.name, mode=registry.mode,
                visibility=tool.visibility, payload=payload, approved=True,
            )
        except Exception as exc:  # noqa: BLE001 - provenance is best-effort
            print(f"warning: could not record provenance change: {exc}")


class _NoStore:
    """``AppStore`` needs a store only when it opens its own connection."""

    mode = "prod"
    schema = ""

    async def connect(self):  # pragma: no cover - always given a connection
        raise RuntimeError("record_promotion runs on promote_tool's connection")


async def _delete_endpoint(registry: Any, name: str) -> None:
    """Drop the app's FG-11 endpoint row (the caller already owns the tool)."""
    conn = await registry.store.connect()
    try:
        if await conn.fetchval("SELECT to_regclass('mcp_endpoints')") is not None:
            await conn.execute("DELETE FROM mcp_endpoints WHERE name = $1", name)
    finally:
        await conn.close()


__all__ = [
    "AdmissionRefused",
    "AppRuntime",
    "DEV_PATH",
    "HelperClient",
    "HelperError",
    "LocalPromotion",
    "PROD_PATH",
    "app_db_name",
    "app_path",
    "check_admission",
    "endpoint_name",
    "mcp_transport",
    "secret_ref",
    "validate_egress_hosts",
    "validate_slug",
    "validate_user_secret_name",
]
