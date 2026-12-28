"""``hermes app clone`` — Aquarium wrapper CLI for REA-backed web-app cloning.

Footprint ladder rung 2 (CLI + skill, zero model-tool schema cost).
Coder profiles (``internal-coder``, ``external-coder``) forbid ``mcp_servers``
in their config overlay, so cloning capabilities live behind this allowlisted
CLI command instead of an MCP server.

Phase 1 verbs:
* ``start``   — record source URLs, allowed origins, and permission statement;
                raise a Needs You ``Approve copying <site>`` item.
* ``capture`` — run REA ``capture-browser-scenario`` after human approval,
                enforcing origin lock, SSRF/DNS-rebinding checks, queue slot
                (``web-capture``), and private Evidence storage.
* ``analyze`` — run offline REA analysis (``export-web-scripts``,
                ``analyze-javascript-application --semantic-analysis structure-only``,
                ``analyze-web-bundle``, ``environment-build``) on captured Evidence.
* ``status``  — inspect a clone record and its artifacts.
* ``list``    — list clone records.

Extension point for Phase 2 (``spec`` and ``compare``):
Call :func:`register_clone_verb` or add entries to :data:`CLONE_VERBS` to wire
additional subcommands onto ``hermes app clone``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence
from urllib.parse import urlparse

from hermes_cli.app_clone_doctor import check_rea_runtime, find_chromium_executable
from hermes_cli.app_clone_safety import (
    ApprovalRequiredError,
    CloneSafetyError,
    assert_same_origin_redirect,
    get_clone_config,
    normalize_origin,
    require_clone_enabled,
    validate_origin_allowed,
    validate_target_url,
)
from hermes_cli.app_clone_store import (
    AppCloneRecord,
    AppCloneStore,
    EvidenceStore,
    extract_blocked_third_party_origins,
    extract_routes_and_endpoints,
    redact_evidence,
    unwrap_evidence_record,
)

logger = logging.getLogger(__name__)

_NO_TICKET = (
    "refused: `hermes app clone` from the agent's terminal needs the requester's "
    "principal ticket, and this call has no valid one (missing, forged or "
    "expired). Ask again from a chat signed in as the person the clone is for."
)


def _agent_requester() -> Optional[str]:
    """Return the verified principal user_id for agent-shell calls, or None for local shell."""
    from hermes_cli import principal_ticket

    ticket = os.environ.get(principal_ticket.ENV_VAR, "").strip()
    if not ticket and not os.environ.get("HERMES_TOOLS_CLI"):
        return None
    user_id = principal_ticket.verify(ticket)
    if user_id is None:
        raise SystemExit(_NO_TICKET)
    return user_id


def _resolve_actor_context(as_user: Optional[str]) -> tuple[str, bool]:
    """Return ``(actor_id, is_ticket_restricted)`` for ownership checks."""
    requester = _agent_requester()
    if requester is not None:
        if as_user and as_user != requester:
            raise SystemExit("refused: --as does not match the requester's principal ticket.")
        return requester, True
    if as_user and as_user.strip():
        return as_user.strip(), False
    return (os.environ.get("USER") or "owner"), False


def _resolve_actor(as_user: Optional[str]) -> str:
    """Resolve the acting user_id, enforcing principal ticket verification from agent shells."""
    actor, _ = _resolve_actor_context(as_user)
    return actor


def _card_project_context() -> Optional[dict]:
    """Return the active kanban card's project context if running inside a card worker."""
    if not (os.environ.get("HERMES_KANBAN_TASK") or "").strip():
        return None
    try:
        from hermes_cli.projects_links_apps import resolve_kanban_project_context

        return resolve_kanban_project_context()
    except Exception:
        return None


def _require_clone_access(record: AppCloneRecord, actor: str, is_ticket_restricted: bool) -> None:
    if not is_ticket_restricted:
        return
    if record.requester == actor:
        return
    card_ctx = _card_project_context()
    if card_ctx and record.project:
        rec_proj = record.project.strip()
        if rec_proj and rec_proj in (
            str(card_ctx.get("project_slug") or "").strip(),
            str(card_ctx.get("project_id") or "").strip(),
        ):
            return
    raise SystemExit(f"Clone {record.id!r} not found.")


def _validate_agent_app_dir(
    app_dir: Optional[Path | str],
    *,
    is_ticket_restricted: bool,
) -> Optional[Path]:
    """Restrict ``--app-dir`` from the agent terminal to ``<HERMES_HOME>/tools/<slug>``."""
    if app_dir is None:
        return None
    raw = str(app_dir).strip()
    if not raw:
        raise SystemExit("refused: --app-dir must not be empty.")
    if not is_ticket_restricted:
        return Path(raw)
    if not os.path.isabs(raw):
        raise SystemExit("refused: --app-dir must be an absolute path inside the box's app repos root.")
    if ".." in Path(raw).parts:
        raise SystemExit("refused: --app-dir must not contain '..'.")
    from hermes_constants import get_hermes_home

    apps_root = (get_hermes_home() / "tools").resolve()
    real = Path(raw).resolve()
    if real == apps_root or not real.is_relative_to(apps_root):
        raise SystemExit(
            f"refused: --app-dir must be an app directory inside {apps_root}."
        )
    return real


@contextlib.contextmanager
def acquire_capture_slot(
    clone_id: str,
    *,
    requester: str,
    title: str,
    role: Optional[str] = None,
) -> Iterator[Optional[str]]:
    """Acquire a shared box queue slot on the ``web-capture`` resource."""
    from hermes_cli import work_queue

    spec = work_queue.WorkSpec(
        kind="capture",
        resource="web-capture",
        profile=os.environ.get("HERMES_PROFILE") or "default",
        title=title,
        ref={"clone_id": clone_id},
        user_id=requester,
        role=role,
    )
    with work_queue.acquire(spec) as slot:
        yield slot.id or None


async def raise_clone_approval_notification(
    record: AppCloneRecord,
    *,
    store: Any = None,
    notif_store: Any = None,
) -> Optional[str]:
    """Best-effort durable notification for a pending clone approval request."""
    site = record.allowed_origins[0] if record.allowed_origins else record.source_urls[0]
    host = urlparse(site).hostname or urlparse(site).netloc or site
    try:
        if notif_store is None:
            from hermes_cli.datastore import get_store
            from hermes_cli.human_comms import NotificationStore

            prod_store = store if store is not None else get_store("supabase-app", "prod")
            notif_store = NotificationStore(prod_store)
        await notif_store.initialize()
        res = await notif_store.create(
            kind="proactive_ask",
            target_user_id=record.requester,
            title=f"Approve copying {host}",
            body=(
                f"Clone request {record.id} for {host} is pending owner/admin approval "
                f"via /api/app-clones/{record.id}/approve."
            ),
            dedupe_key=f"app-clone-approve:{record.id}",
            context={
                "clone_id": record.id,
                "host": host,
                "approve_endpoint": f"/api/app-clones/{record.id}/approve",
                "decline_endpoint": f"/api/app-clones/{record.id}/decline",
            },
        )
        notif = getattr(res, "notification", None)
        notif_id = getattr(notif, "id", None) or getattr(res, "id", None)
        return str(notif_id or "") or None
    except Exception as exc:
        logger.debug("Could not raise Needs You notification for %s: %s", record.id, exc)
        return None


async def expire_clone_approval_notification(
    clone_id: str,
    *,
    store: Any = None,
    notif_store: Any = None,
) -> int:
    """Best-effort expire the pending approval notification once a clone is decided."""
    try:
        if notif_store is None:
            from hermes_cli.datastore import get_store
            from hermes_cli.human_comms import NotificationStore

            prod_store = store if store is not None else get_store("supabase-app", "prod")
            notif_store = NotificationStore(prod_store)
        await notif_store.initialize()
        return int(await notif_store.expire_pending([f"app-clone-approve:{clone_id}"]))
    except Exception as exc:
        logger.debug("Could not expire clone approval notification for %s: %s", clone_id, exc)
        return 0


def _raise_approval_notification(record: AppCloneRecord) -> Optional[str]:
    """Sync CLI wrapper around :func:`raise_clone_approval_notification`."""
    try:
        import asyncio

        return asyncio.run(raise_clone_approval_notification(record))
    except Exception as exc:
        logger.debug("Could not raise Needs You notification for %s: %s", record.id, exc)
        return None


def _rea_bin(cfg: Mapping[str, Any]) -> Path:
    prefix = Path(str(cfg.get("rea_prefix") or "/opt/aquarium/rea"))
    return prefix / "node_modules" / ".bin" / "rea"


def _rea_path(cfg: Mapping[str, Any]) -> str:
    path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    node_bin = Path(str(cfg.get("node_prefix") or "/opt/aquarium/node")) / "bin"
    if (node_bin / "node").is_file():
        return f"{node_bin}{os.pathsep}{path}"
    return path


def _rea_env(cfg: Mapping[str, Any]) -> Dict[str, str]:
    env = {
        "PATH": _rea_path(cfg),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "NO_UPDATE_NOTIFIER": "1",
        "CI": "true",
        "npm_config_update_notifier": "false",
    }
    browsers_path = str(cfg.get("browsers_path") or "").strip()
    if browsers_path:
        env["PLAYWRIGHT_BROWSERS_PATH"] = browsers_path
    return env


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    killpg = getattr(os, "killpg", None)
    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
    if killpg is not None:
        try:
            killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
    else:
        proc.terminate()
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        if killpg is not None:
            try:
                killpg(proc.pid, sigkill)
            except OSError:
                proc.kill()
        else:
            proc.kill()
        proc.communicate()


def _run_rea_subprocess(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout_seconds: int = 300,
    cwd: Optional[Path] = None,
    stdin_text: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    """Run an REA CLI command, terminating cleanly with SIGTERM (never SIGKILL first)."""
    proc = subprocess.Popen(
        list(argv),
        cwd=str(cwd) if cwd is not None else None,
        env=dict(env),
        stdin=subprocess.PIPE if stdin_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        raise TimeoutError(
            f"REA command timed out after {timeout_seconds}s: {' '.join(argv[:3])}"
        )
    except BaseException:
        _terminate_process_group(proc)
        raise
    return subprocess.CompletedProcess(list(argv), proc.returncode, stdout, stderr)


def _rea_version(cfg: Mapping[str, Any]) -> Optional[str]:
    prefix = Path(str(cfg.get("rea_prefix") or "/opt/aquarium/rea"))
    pkg = prefix / "node_modules" / "rea-agents" / "package.json"
    if pkg.is_file():
        try:
            return str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "") or None
        except Exception:
            return None
    return None


def _extract_url_candidate(value: Any) -> Optional[str]:
    """Extract an HTTP(S) URL from either a plain string or REA's structured URL dict."""
    if isinstance(value, str):
        return value if value.startswith(("http://", "https://")) else None
    if isinstance(value, Mapping):
        for key in ("value", "url", "href"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                return candidate
    return None


def _audit_captured_redirects(
    bundle: Mapping[str, Any],
    start_url: str,
    allowed_origins: Sequence[str],
) -> None:
    """Verify every visited page URL in the captured Evidence stayed on an approved origin."""
    rec = unwrap_evidence_record(bundle)
    norm = rec.get("normalized_result") if isinstance(rec.get("normalized_result"), Mapping) else rec
    if not isinstance(norm, Mapping):
        return

    for top_key in ("start_url", "final_url", "url"):
        top_url = _extract_url_candidate(norm.get(top_key))
        if top_url:
            validate_origin_allowed(top_url, allowed_origins)

    steps = norm.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, Mapping):
                continue
            artifacts = step.get("artifacts") if isinstance(step.get("artifacts"), Mapping) else {}
            candidates = (
                step.get("before_url"),
                step.get("after_url"),
                step.get("final_url"),
                step.get("url"),
                artifacts.get("url"),
                artifacts.get("final_url"),
            )
            for raw_val in candidates:
                url_val = _extract_url_candidate(raw_val)
                if url_val:
                    validate_origin_allowed(url_val, allowed_origins)


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def _ephemeral_cdp_chrome(chromium_path: str, initial_url: str) -> Iterator[Optional[str]]:
    """Launch headless Chrome on a loopback CDP port with an ephemeral profile; SIGTERM on exit."""
    port = _free_loopback_port()
    with tempfile.TemporaryDirectory(prefix="aquarium-cdp-profile-") as profile_dir:
        proc = subprocess.Popen(
            [
                chromium_path,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile_dir}",
                initial_url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        cdp_url = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 10.0
            ready = False
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.15)
            yield cdp_url if ready else None
        finally:
            killpg = getattr(os, "killpg", None)
            sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
            if killpg is not None:
                try:
                    killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    proc.terminate()
            else:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                if killpg is not None:
                    try:
                        killpg(proc.pid, sigkill)
                    except OSError:
                        proc.kill()
                else:
                    proc.kill()
                proc.wait()


def _emit(payload: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, indent=2))


# ── Verb handlers ────────────────────────────────────────────────────────────


def cmd_clone_start(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> int:
    """Record a new clone request and raise a Needs You approval item."""
    actor = _resolve_actor(getattr(args, "as_user", None))
    urls: List[str] = list(getattr(args, "url", None) or [])
    if not urls:
        raise SystemExit("At least one --url is required.")
    permission = (getattr(args, "permission_statement", None) or "").strip()
    if not permission:
        raise SystemExit(
            "refused: --permission-statement is required (state that you own the app or have permission to copy it)."
        )

    explicit_origins = list(getattr(args, "allow_origin", None) or [])
    origins = sorted({normalize_origin(u) for u in (explicit_origins or urls)})
    # Ensure every requested source URL belongs to the declared allowed origins.
    for u in urls:
        origin = normalize_origin(u)
        if origin not in origins:
            raise SystemExit(f"refused: URL {u!r} origin {origin!r} is not in --allow-origin.")

    clone_store = store or AppCloneStore()
    record = clone_store.create(
        requester=actor,
        source_urls=urls,
        allowed_origins=origins,
        permission_statement=permission,
        project=getattr(args, "project", None) or (_card_project_context() or {}).get("project_slug"),
        login_method=getattr(args, "login_method", "none") or "none",
        target_app_slug=getattr(args, "target_slug", None),
        target_hosting=getattr(args, "hosting", None),
    )
    notif_id = _raise_approval_notification(record)
    if notif_id:
        record = clone_store.set_notification_id(record.id, notif_id)
    if record.project:
        from hermes_cli.app_clone_api import ensure_clone_source_link

        ensure_clone_source_link(record)

    _emit(record.to_dict(), as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_capture(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
    config: Optional[Mapping[str, Any]] = None,
    allow_loopback: bool = False,
) -> int:
    """Capture an approved clone's source URLs with REA into the private Evidence store."""
    actor, is_ticket_restricted = _resolve_actor_context(getattr(args, "as_user", None))
    cfg = require_clone_enabled(config)
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()

    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    _require_clone_access(record, actor, is_ticket_restricted)
    if record.status != "approved":
        raise ApprovalRequiredError(
            f"Clone {record.id!r} is not approved (status={record.status!r}). "
            "Approve it in agent-home before capturing."
        )

    # Validate every target URL against origin lock + SSRF + DNS rebinding.
    pre_source_urls = list(record.source_urls)
    pre_allowed_origins = list(record.allowed_origins)
    verified_targets: List[Dict[str, Any]] = []
    for url in pre_source_urls:
        origin, ips = validate_target_url(
            url,
            allowed_origins=pre_allowed_origins,
            allow_loopback=allow_loopback,
        )
        verified_targets.append({"url": url, "origin": origin, "ips": ips})

    sandbox_bin = "/usr/local/sbin/aquarium-capture-run"
    slice_unit = Path("/etc/systemd/system/aquarium-capture.slice")
    if not allow_loopback:
        if not (os.access(sandbox_bin, os.X_OK) and slice_unit.is_file()):
            raise CloneSafetyError(
                "Refusing unsandboxed capture: /usr/local/sbin/aquarium-capture-run or "
                "/etc/systemd/system/aquarium-capture.slice is not installed. "
                "Run `hermes app clone doctor` to inspect sandbox prerequisites."
            )

    rea = _rea_bin(cfg)
    if not rea.exists():
        raise SystemExit(
            f"REA binary not found at {rea}. Run the REA runtime install or check apps.clone.rea_prefix."
        )

    with acquire_capture_slot(
        record.id,
        requester=actor,
        title=f"Capture {record.allowed_origins[0]} ({record.id})",
    ) as unit_id:
        # Atomically claim the approved clone for capture so a concurrent origin edit
        # (which resets status to pending_approval) cannot race past the approval gate.
        try:
            record = clone_store.claim_approved_for_capture(record.id, queue_unit_id=unit_id)
        except (KeyError, ValueError) as exc:
            raise ApprovalRequiredError(str(exc)) from exc
        work_dir: Optional[Path] = None
        try:
            if (
                list(record.allowed_origins) != pre_allowed_origins
                or list(record.source_urls) != pre_source_urls
            ):
                for url in record.source_urls:
                    validate_target_url(
                        url,
                        allowed_origins=record.allowed_origins,
                        allow_loopback=allow_loopback,
                    )
            chromium = find_chromium_executable(cfg)
            scenario: Dict[str, Any] = {
                "browser": {
                    "mode": "launch",
                    "executable_path": chromium or "",
                    "headless": True,
                },
                "start_url": {"url": record.source_urls[0]},
                "actions": [
                    {
                        "step_id": f"goto-{idx + 1}",
                        "action": "goto",
                        "destination": {"url": u},
                        "wait_until": "load",
                    }
                    for idx, u in enumerate(record.source_urls)
                ],
                "retain_literal_credentials": False,
                "capture": {
                    "at_end": ["url", "dom", "screenshot"],
                    "events": ["network", "console", "page-errors"],
                    "network": {
                        "request_body": True,
                        "response_body": True,
                        "header_values": False,
                    },
                    "limits": {
                        "max_network_body_bytes": int(cfg["max_network_body_bytes"]),
                    },
                },
            }
            if getattr(args, "scenario_file", None):
                scenario = json.loads(Path(args.scenario_file).read_text(encoding="utf-8"))
                scenario.setdefault("retain_literal_credentials", False)
                scenario.setdefault("capture", {}).setdefault("limits", {}).setdefault(
                    "max_network_body_bytes", int(cfg["max_network_body_bytes"])
                )
                if chromium and isinstance(scenario.get("browser"), dict):
                    scenario["browser"].setdefault("mode", "launch")
                    scenario["browser"].setdefault("executable_path", chromium)

            # Place staging workdir inside the clone's private directory (never /tmp, which PrivateTmp hides).
            clone_root_dir = ev_store.clone_dir(record.id)
            work_dir = Path(tempfile.mkdtemp(prefix="work-", dir=str(clone_root_dir)))
            os.chmod(work_dir, 0o700)
            scenario_path = work_dir / "scenario.json"
            scenario_path.write_text(json.dumps(scenario, indent=2), encoding="utf-8")
            out_path = work_dir / "browser-scenario.evidence.json"

            if not allow_loopback:
                helper_req = json.dumps(
                    {
                        "clone_id": record.id,
                        "scenario_path": str(scenario_path),
                        "evidence_output": str(out_path),
                        "allowed_origins": record.allowed_origins,
                        "memory_max_mb": int(cfg["memory_max_mb"]),
                        "timeout_seconds": int(cfg["capture_timeout_seconds"]),
                        "clones_root": str(ev_store.root),
                        "rea_prefix": str(cfg.get("rea_prefix") or "/opt/aquarium/rea"),
                    }
                )
                res = _run_rea_subprocess(
                    ["sudo", "-n", sandbox_bin, "capture"],
                    env=_rea_env(cfg),
                    timeout_seconds=int(cfg["capture_timeout_seconds"]) + 15,
                    cwd=work_dir,
                    stdin_text=helper_req,
                )
            else:
                res = _run_rea_subprocess(
                    [
                        str(rea),
                        "capture-browser-scenario",
                        str(scenario_path),
                        "--detail",
                        "summary",
                        "--evidence_output",
                        str(out_path),
                        "--json",
                    ],
                    env=_rea_env(cfg),
                    timeout_seconds=int(cfg["capture_timeout_seconds"]),
                    cwd=work_dir,
                )

            if res.returncode != 0 or not out_path.exists():
                err_detail = (res.stderr.strip() or res.stdout.strip())[:500]
                raise RuntimeError(
                    f"REA capture failed (rc={res.returncode}): {err_detail}"
                )
            raw_bytes = out_path.read_bytes()
            parsed_bundle = json.loads(raw_bytes.decode("utf-8"))
            _audit_captured_redirects(parsed_bundle, record.source_urls[0], record.allowed_origins)
            blocked_origins = extract_blocked_third_party_origins(
                parsed_bundle, record.allowed_origins
            )
            _, digest = ev_store.write_raw(record.id, "browser-scenario.evidence.json", raw_bytes)
            record = clone_store.record_evidence_digest(
                record.id, "raw/browser-scenario.evidence.json", digest
            )
            if blocked_origins:
                record = clone_store.update_metadata(
                    record.id, {"blocked_third_party_origins": blocked_origins}
                )
            record = clone_store.update_status(record.id, "captured", rea_version=_rea_version(cfg))
        except BaseException as exc:
            clone_store.update_status(record.id, "failed", error=str(exc) or type(exc).__name__)
            raise
        finally:
            if work_dir is not None and work_dir.exists():
                import shutil as _shutil

                _shutil.rmtree(work_dir, ignore_errors=True)

    _emit(record.to_dict(), as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_analyze(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> int:
    """Run offline REA analysis on a captured clone's raw Evidence."""
    actor, is_ticket_restricted = _resolve_actor_context(getattr(args, "as_user", None))
    cfg = require_clone_enabled(config)
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()

    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    _require_clone_access(record, actor, is_ticket_restricted)
    if record.status not in ("captured", "analyzed"):
        raise SystemExit(
            f"Clone {record.id!r} must be captured before analyze (status={record.status!r})."
        )

    rea = _rea_bin(cfg)
    if not rea.exists():
        raise SystemExit(f"REA binary not found at {rea}.")

    raw_bundle = ev_store.read_raw_json(record.id, "browser-scenario.evidence.json")
    raw_record = unwrap_evidence_record(raw_bundle)

    with acquire_capture_slot(
        record.id,
        requester=actor,
        title=f"Analyze {record.allowed_origins[0]} ({record.id})",
    ) as unit_id:
        record = clone_store.update_status(record.id, "analyzing", queue_unit_id=unit_id)
        try:
            with tempfile.TemporaryDirectory(prefix="aquarium-rea-analyze-") as tmpdir:
                tmp = Path(tmpdir)
                rec_path = tmp / "browser-scenario-record.json"
                rec_path.write_text(json.dumps(raw_record), encoding="utf-8")
                scripts_dir = tmp / "exported-scripts"
                js_ev_path = tmp / "js-app-struct.evidence.json"
                env_dir = tmp / "mock-env"
                env = _rea_env(cfg)

                # 1. Export scripts from unwrapped Evidence record
                res_exp = _run_rea_subprocess(
                    [str(rea), "export-web-scripts", str(rec_path), str(scripts_dir), "--json"],
                    env=env,
                    timeout_seconds=int(cfg["capture_timeout_seconds"]),
                    cwd=tmp,
                )
                if res_exp.returncode != 0:
                    raise RuntimeError(f"export-web-scripts failed: {res_exp.stderr.strip()[:500]}")

                # 2. Static JS analysis in structure-only mode (avoids 41MB full-mode blowup)
                files_dir = scripts_dir / "files"
                routes_endpoints: Dict[str, List[Dict[str, Any]]] = {"routes": [], "endpoints": []}
                if files_dir.is_dir():
                    res_js = _run_rea_subprocess(
                        [
                            str(rea),
                            "analyze-javascript-application",
                            str(files_dir),
                            "--semantic-analysis",
                            "structure-only",
                            "--detail",
                            "summary",
                            "--evidence_output",
                            str(js_ev_path),
                            "--json",
                        ],
                        env=env,
                        timeout_seconds=int(cfg["capture_timeout_seconds"]),
                        cwd=tmp,
                    )
                    if res_js.returncode == 0 and js_ev_path.exists():
                        js_data = redact_evidence(json.loads(js_ev_path.read_text(encoding="utf-8")))
                        _, js_digest = ev_store.write_artifact_json(
                            record.id, "derived", "js-app-struct.evidence.json", js_data
                        )
                        clone_store.record_evidence_digest(
                            record.id, "derived/js-app-struct.evidence.json", js_digest
                        )
                        routes_endpoints = extract_routes_and_endpoints(js_data)

                # 3. Bundle & chunk map via analyze-web-bundle on loopback headless Chrome CDP
                chromium = find_chromium_executable(cfg)
                bundle_ok = False
                if chromium and getattr(args, "cdp_url", None):
                    bundle_ev_path = tmp / "web-bundle.evidence.json"
                    with _ephemeral_cdp_chrome(chromium, args.cdp_url) as cdp_endpoint:
                        if cdp_endpoint:
                            res_targets = _run_rea_subprocess(
                                [str(rea), "list-browser-targets", cdp_endpoint, "--json"],
                                env=env,
                                timeout_seconds=30,
                                cwd=tmp,
                            )
                            target_id = None
                            if res_targets.returncode == 0:
                                try:
                                    t_payload = unwrap_evidence_record(json.loads(res_targets.stdout))
                                    targets = (t_payload.get("normalized_result") or t_payload).get("targets") or []
                                    if targets and isinstance(targets[0], Mapping):
                                        target_id = targets[0].get("target_id") or targets[0].get("id")
                                except Exception:
                                    target_id = None
                            if target_id:
                                res_wb = _run_rea_subprocess(
                                    [
                                        str(rea),
                                        "analyze-web-bundle",
                                        cdp_endpoint,
                                        str(target_id),
                                        "--detail",
                                        "summary",
                                        "--evidence_output",
                                        str(bundle_ev_path),
                                        "--json",
                                    ],
                                    env=env,
                                    timeout_seconds=int(cfg["capture_timeout_seconds"]),
                                    cwd=tmp,
                                )
                                if res_wb.returncode == 0 and bundle_ev_path.exists():
                                    wb_data = redact_evidence(
                                        json.loads(bundle_ev_path.read_text(encoding="utf-8"))
                                    )
                                    _, wb_digest = ev_store.write_artifact_json(
                                        record.id, "derived", "web-bundle.evidence.json", wb_data
                                    )
                                    clone_store.record_evidence_digest(
                                        record.id, "derived/web-bundle.evidence.json", wb_digest
                                    )
                                    bundle_ok = True

                # 4. Data model / API contract via environment-build
                env_name = f"{record.id.replace('_', '-')}-env"
                res_env = _run_rea_subprocess(
                    [
                        str(rea),
                        "environment-build",
                        str(rec_path),
                        str(env_dir),
                        "--name",
                        env_name,
                        "--json",
                    ],
                    env=env,
                    timeout_seconds=int(cfg["capture_timeout_seconds"]),
                    cwd=tmp,
                )
                manifest_data: Dict[str, Any] = {}
                manifest_path = env_dir / "envs" / env_name / "manifest.json"
                if res_env.returncode == 0 and manifest_path.exists():
                    manifest_data = redact_evidence(
                        json.loads(manifest_path.read_text(encoding="utf-8"))
                    )
                elif res_env.returncode == 0 and res_env.stdout.strip():
                    try:
                        manifest_data = redact_evidence(json.loads(res_env.stdout))
                    except Exception:
                        manifest_data = {}
                if res_env.returncode != 0:
                    err_detail = (res_env.stderr.strip() or res_env.stdout.strip())[:500]
                    raise RuntimeError(
                        f"REA environment-build failed (rc={res_env.returncode}): {err_detail}"
                    )
                if manifest_data:
                    _, m_digest = ev_store.write_artifact_json(
                        record.id, "derived", "environment-manifest.json", manifest_data
                    )
                    clone_store.record_evidence_digest(
                        record.id, "derived/environment-manifest.json", m_digest
                    )

                blocked_origins = extract_blocked_third_party_origins(
                    raw_bundle, record.allowed_origins
                )
                if blocked_origins:
                    record = clone_store.update_metadata(
                        record.id, {"blocked_third_party_origins": blocked_origins}
                    )

                summary = redact_evidence(
                    {
                        "clone_id": record.id,
                        "routes": routes_endpoints["routes"],
                        "endpoints": routes_endpoints["endpoints"],
                        "has_environment_manifest": bool(manifest_data),
                        "blocked_third_party_origins": blocked_origins,
                    }
                )
                _, sum_digest = ev_store.write_artifact_json(
                    record.id, "derived", "analysis-summary.json", summary
                )
                record = clone_store.record_evidence_digest(
                    record.id, "derived/analysis-summary.json", sum_digest
                )
            record = clone_store.update_status(record.id, "analyzed")
        except BaseException as exc:
            clone_store.update_status(record.id, "failed", error=str(exc) or type(exc).__name__)
            raise

    _emit(record.to_dict(), as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_status(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
) -> int:
    actor, is_ticket_restricted = _resolve_actor_context(getattr(args, "as_user", None))
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()
    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    _require_clone_access(record, actor, is_ticket_restricted)
    payload = record.to_dict()
    payload["artifacts"] = ev_store.list_artifacts(record.id)
    _emit(payload, as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_list(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
) -> int:
    actor, is_ticket_restricted = _resolve_actor_context(getattr(args, "as_user", None))
    clone_store = store or AppCloneStore()
    records = clone_store.list(
        project=getattr(args, "project", None),
        requester=actor if is_ticket_restricted else None,
        status=getattr(args, "status", None),
        limit=getattr(args, "limit", 50),
    )
    _emit([r.to_dict() for r in records], as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_doctor(
    args: argparse.Namespace,
    *,
    config: Optional[Mapping[str, Any]] = None,
) -> int:
    _resolve_actor(getattr(args, "as_user", None))
    report = check_rea_runtime(config)
    _emit(report, as_json=bool(getattr(args, "json", False)))
    return 0 if report["ok"] else 1


# ── Extensible verb registry (Phase 2 adds `spec` and `compare` here) ────────

VerbBuilder = Callable[[argparse._SubParsersAction], None]
VerbHandler = Callable[[argparse.Namespace], int]

CLONE_VERBS: Dict[str, tuple[VerbBuilder, VerbHandler]] = {}


def register_clone_verb(name: str, builder: VerbBuilder, handler: VerbHandler) -> None:
    """Register an additional ``hermes app clone <name>`` verb (used by Phase 2)."""
    CLONE_VERBS[name] = (builder, handler)


def _register_builtin_extension_verbs() -> None:
    """Register ``spec``, ``compare`` and ``link-override`` verbs if not already present."""
    if "spec" not in CLONE_VERBS:
        from hermes_cli.app_clone_spec import _build_spec_subparser, cmd_clone_spec

        register_clone_verb("spec", _build_spec_subparser, cmd_clone_spec)
    if "compare" not in CLONE_VERBS:
        from hermes_cli.app_clone_compare import _build_compare_subparser, cmd_clone_compare

        register_clone_verb("compare", _build_compare_subparser, cmd_clone_compare)
    if "link-override" not in CLONE_VERBS:
        from hermes_cli.app_clone_links import _build_link_override_subparser, cmd_clone_link_override

        register_clone_verb("link-override", _build_link_override_subparser, cmd_clone_link_override)


def _dispatch_clone(args: argparse.Namespace) -> int:
    _register_builtin_extension_verbs()
    verb = getattr(args, "clone_verb", None)
    if verb == "start":
        return cmd_clone_start(args)
    if verb == "capture":
        return cmd_clone_capture(args)
    if verb == "analyze":
        return cmd_clone_analyze(args)
    if verb == "status":
        return cmd_clone_status(args)
    if verb == "list":
        return cmd_clone_list(args)
    if verb == "doctor":
        return cmd_clone_doctor(args)
    if verb in CLONE_VERBS:
        return CLONE_VERBS[verb][1](args)
    raise SystemExit(f"Unknown `hermes app clone` verb: {verb!r}")


def cmd_app(args: argparse.Namespace) -> int:
    try:
        if getattr(args, "app_action", None) == "clone":
            return _dispatch_clone(args)
        raise SystemExit("Specify an `app` subcommand (e.g. `hermes app clone start ...`).")
    except CloneSafetyError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _add_as_user_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--as",
        dest="as_user",
        default=argparse.SUPPRESS,
        help="Operate as this user_id (injected from principal ticket in agent shells)",
    )


def register_app_subparser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Wire ``hermes app`` (starting with ``hermes app clone``) into the root CLI."""
    app_parser = subparsers.add_parser(
        "app",
        help="App workflows (web-app cloning with REA)",
        description="Aquarium app workflows, including permission-gated web-app cloning.",
    )
    app_parser.add_argument(
        "--as",
        dest="as_user",
        default=None,
        help="Operate as this user_id (injected from principal ticket in agent shells)",
    )
    app_sub = app_parser.add_subparsers(dest="app_action")

    clone_parser = app_sub.add_parser(
        "clone",
        help="Clone an authorized web app into a clean-room behavioral spec",
    )
    _add_as_user_arg(clone_parser)
    clone_sub = clone_parser.add_subparsers(dest="clone_verb")

    # start
    p_start = clone_sub.add_parser(
        "start",
        help="Record source URLs + permission statement and request approval in agent-home",
    )
    _add_as_user_arg(p_start)
    p_start.add_argument("--url", action="append", required=True, help="Source URL (repeatable)")
    p_start.add_argument(
        "--allow-origin",
        action="append",
        default=None,
        help="Explicit allowed origin (defaults to origins of --url)",
    )
    p_start.add_argument(
        "--permission-statement",
        required=True,
        help="Required statement confirming ownership or permission to copy",
    )
    p_start.add_argument("--project", default=None, help="Associated project slug/ref")
    p_start.add_argument(
        "--hosting",
        choices=("local", "external"),
        default=None,
        help="Target app hosting (local=Internal app, external=External app)",
    )
    p_start.add_argument("--target-slug", default=None, help="Target app slug (if known)")
    p_start.add_argument(
        "--login-method",
        choices=("none", "credentials", "har_upload"),
        default="none",
        help="Login method (default: none)",
    )
    p_start.add_argument("--json", action="store_true", help="Output JSON")
    p_start.set_defaults(func=cmd_app, app_action="clone", clone_verb="start")

    # capture
    p_cap = clone_sub.add_parser(
        "capture",
        help="Capture an approved clone's source URLs with REA into private Evidence storage",
    )
    _add_as_user_arg(p_cap)
    p_cap.add_argument("clone_id", help="Clone ID from `hermes app clone start`")
    p_cap.add_argument("--scenario-file", default=None, help="Optional REA scenario JSON file")
    p_cap.add_argument("--json", action="store_true", help="Output JSON")
    p_cap.set_defaults(func=cmd_app, app_action="clone", clone_verb="capture")

    # analyze
    p_an = clone_sub.add_parser(
        "analyze",
        help="Run offline REA static + data-model analysis on captured Evidence",
    )
    _add_as_user_arg(p_an)
    p_an.add_argument("clone_id", help="Clone ID to analyze")
    p_an.add_argument(
        "--cdp-url",
        default=None,
        help="Optional local URL to load in loopback headless Chrome for analyze-web-bundle",
    )
    p_an.add_argument("--json", action="store_true", help="Output JSON")
    p_an.set_defaults(func=cmd_app, app_action="clone", clone_verb="analyze")

    # doctor
    p_doc = clone_sub.add_parser(
        "doctor",
        help="Verify REA runtime version/digest, Chromium, /bin/ps, and capture sandbox",
    )
    _add_as_user_arg(p_doc)
    p_doc.add_argument("--json", action="store_true", help="Output JSON")
    p_doc.set_defaults(func=cmd_app, app_action="clone", clone_verb="doctor")

    # status
    p_st = clone_sub.add_parser("status", help="Show status and artifacts for a clone")
    _add_as_user_arg(p_st)
    p_st.add_argument("clone_id", help="Clone ID")
    p_st.add_argument("--json", action="store_true", help="Output JSON")
    p_st.set_defaults(func=cmd_app, app_action="clone", clone_verb="status")

    # list
    p_ls = clone_sub.add_parser("list", help="List app clone records")
    _add_as_user_arg(p_ls)
    p_ls.add_argument("--project", default=None, help="Filter by project slug")
    p_ls.add_argument("--status", default=None, help="Filter by status")
    p_ls.add_argument("--limit", type=int, default=50, help="Max records to return")
    p_ls.add_argument("--json", action="store_true", help="Output JSON")
    p_ls.set_defaults(func=cmd_app, app_action="clone", clone_verb="list")

    # Extension verbs registered by Phase 2 (`spec`, `compare`, ...)
    _register_builtin_extension_verbs()
    for verb_name, (builder, _handler) in CLONE_VERBS.items():
        builder(clone_sub)

    return app_parser
