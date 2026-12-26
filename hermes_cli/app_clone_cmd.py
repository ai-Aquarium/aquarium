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
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence
from urllib.parse import urlparse

from hermes_cli.app_clone_safety import (
    ApprovalRequiredError,
    CloneSafetyError,
    get_clone_config,
    normalize_origin,
    require_clone_enabled,
    validate_target_url,
)
from hermes_cli.app_clone_store import (
    AppCloneRecord,
    AppCloneStore,
    EvidenceStore,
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


def _resolve_actor(as_user: Optional[str]) -> str:
    """Resolve the acting user_id, enforcing principal ticket verification from agent shells."""
    requester = _agent_requester()
    if requester is not None:
        if as_user and as_user != requester:
            raise SystemExit("refused: --as does not match the requester's principal ticket.")
        return requester
    if as_user and as_user.strip():
        return as_user.strip()
    return os.environ.get("USER") or "owner"


@contextlib.contextmanager
def acquire_capture_slot(
    clone_id: str,
    *,
    requester: str,
    title: str,
) -> Iterator[Optional[str]]:
    """Acquire a shared box queue slot on the ``web-capture`` resource.

    Wired to ``hermes_cli.work_queue`` once the Phase 0 multi-resource queue
    branch lands (``WorkSpec(resource="web-capture", ...)``). Until then, yields
    ``None`` cleanly when the installed ``work_queue`` does not yet support
    named resources.
    """
    try:
        from hermes_cli import work_queue

        spec_fields = getattr(work_queue.WorkSpec, "__dataclass_fields__", {})
        if "resource" in spec_fields and hasattr(work_queue, "acquire"):
            spec = work_queue.WorkSpec(
                kind="system",
                resource="web-capture",
                profile="default",
                title=title,
                ref={"clone_id": clone_id},
                user_id=requester,
            )
            with work_queue.acquire(spec) as handle:
                yield getattr(handle, "unit_id", None)
                return
    except Exception as exc:
        logger.debug("web-capture queue slot unavailable (falling back): %s", exc)
    yield None


def _raise_approval_notification(record: AppCloneRecord) -> Optional[str]:
    """Best-effort Needs You item: ``Approve copying <site>``."""
    site = record.allowed_origins[0] if record.allowed_origins else record.source_urls[0]
    host = urlparse(site).netloc or site
    try:
        import asyncio
        from hermes_cli.datastore import get_store
        from hermes_cli.human_comms import NotificationStore

        async def _create() -> Optional[str]:
            prod_store = get_store("supabase-app", "prod")
            notif_store = NotificationStore(prod_store)
            await notif_store.initialize()
            res = await notif_store.create(
                kind="proactive_ask",
                target_user_id=record.requester,
                title=f"Approve copying {host}",
                body=(
                    f"Clone request {record.id} for {', '.join(record.allowed_origins)}. "
                    f"Permission statement: {record.permission_statement}"
                ),
                dedupe_key=f"app-clone-approve:{record.id}",
                visibility="shared",
                context={
                    "clone_id": record.id,
                    "allowed_origins": record.allowed_origins,
                    "source_urls": record.source_urls,
                    "permission_statement": record.permission_statement,
                },
            )
            return str(getattr(res, "id", "") or "") or None

        return asyncio.run(_create())
    except Exception as exc:
        logger.debug("Could not raise Needs You notification for %s: %s", record.id, exc)
        return None


def _rea_bin(cfg: Mapping[str, Any]) -> Path:
    prefix = Path(str(cfg.get("rea_prefix") or "/opt/aquarium/rea"))
    return prefix / "node_modules" / ".bin" / "rea"


def _rea_env(cfg: Mapping[str, Any]) -> Dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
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


def _run_rea_subprocess(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout_seconds: int = 300,
    cwd: Optional[Path] = None,
) -> subprocess.CompletedProcess[str]:
    """Run an REA CLI command, terminating cleanly with SIGTERM (never SIGKILL first)."""
    proc = subprocess.Popen(
        list(argv),
        cwd=str(cwd) if cwd is not None else None,
        env=dict(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            stdout, stderr = proc.communicate()
        raise TimeoutError(
            f"REA command timed out after {timeout_seconds}s: {' '.join(argv[:3])}"
        )
    return subprocess.CompletedProcess(list(argv), proc.returncode, stdout, stderr)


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
        project=getattr(args, "project", None),
        login_method=getattr(args, "login_method", "none") or "none",
        target_app_slug=getattr(args, "target_slug", None),
        target_hosting=getattr(args, "hosting", None),
    )
    notif_id = _raise_approval_notification(record)
    if notif_id:
        record = clone_store.update_status(record.id, record.status, notification_id=notif_id)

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
    actor = _resolve_actor(getattr(args, "as_user", None))
    cfg = require_clone_enabled(config)
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()

    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    if record.status != "approved":
        raise ApprovalRequiredError(
            f"Clone {record.id!r} is not approved (status={record.status!r}). "
            "Approve it in agent-home before capturing."
        )

    # Validate every target URL against origin lock + SSRF + DNS rebinding.
    verified_targets: List[Dict[str, Any]] = []
    for url in record.source_urls:
        origin, ips = validate_target_url(
            url,
            allowed_origins=record.allowed_origins,
            allow_loopback=allow_loopback,
        )
        verified_targets.append({"url": url, "origin": origin, "ips": ips})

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
        record = clone_store.update_status(record.id, "capturing", queue_unit_id=unit_id)
        try:
            scenario = {
                "start_url": record.source_urls[0],
                "allowed_origins": record.allowed_origins,
                "capture": {
                    "network": {"header_values": False},
                    "limits": {
                        "max_network_body_bytes": int(cfg["max_network_body_bytes"]),
                    },
                },
                "steps": [{"action": "wait_for_timeout", "ms": 1000}],
            }
            if getattr(args, "scenario_file", None):
                scenario = json.loads(Path(args.scenario_file).read_text(encoding="utf-8"))
                scenario.setdefault("allowed_origins", record.allowed_origins)
                scenario.setdefault("capture", {}).setdefault("limits", {}).setdefault(
                    "max_network_body_bytes", int(cfg["max_network_body_bytes"])
                )

            with tempfile.TemporaryDirectory(prefix="aquarium-rea-capture-") as tmpdir:
                tmp = Path(tmpdir)
                scenario_path = tmp / "scenario.json"
                scenario_path.write_text(json.dumps(scenario, indent=2), encoding="utf-8")
                out_path = tmp / "browser-scenario.evidence.json"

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
                    cwd=tmp,
                )
                if res.returncode != 0 or not out_path.exists():
                    raise RuntimeError(
                        f"REA capture failed (rc={res.returncode}): {res.stderr.strip()[:500]}"
                    )
                raw_bytes = out_path.read_bytes()
                _, digest = ev_store.write_raw(record.id, "browser-scenario.evidence.json", raw_bytes)
                record = clone_store.record_evidence_digest(
                    record.id, "raw/browser-scenario.evidence.json", digest
                )
            record = clone_store.update_status(record.id, "captured")
        except Exception as exc:
            clone_store.update_status(record.id, "failed", error=str(exc))
            raise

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
    actor = _resolve_actor(getattr(args, "as_user", None))
    cfg = require_clone_enabled(config)
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()

    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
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

                # 3. Data model / API contract via environment-build
                res_env = _run_rea_subprocess(
                    [
                        str(rea),
                        "environment-build",
                        str(rec_path),
                        str(env_dir),
                        "--name",
                        f"{record.id}-env",
                        "--json",
                    ],
                    env=env,
                    timeout_seconds=int(cfg["capture_timeout_seconds"]),
                    cwd=tmp,
                )
                manifest_data: Dict[str, Any] = {}
                manifest_path = env_dir / "envs" / f"{record.id}-env" / "manifest.json"
                if res_env.returncode == 0 and manifest_path.exists():
                    manifest_data = redact_evidence(
                        json.loads(manifest_path.read_text(encoding="utf-8"))
                    )
                    _, m_digest = ev_store.write_artifact_json(
                        record.id, "derived", "environment-manifest.json", manifest_data
                    )
                    clone_store.record_evidence_digest(
                        record.id, "derived/environment-manifest.json", m_digest
                    )

                summary = redact_evidence(
                    {
                        "clone_id": record.id,
                        "routes": routes_endpoints["routes"],
                        "endpoints": routes_endpoints["endpoints"],
                        "has_environment_manifest": bool(manifest_data),
                    }
                )
                _, sum_digest = ev_store.write_artifact_json(
                    record.id, "derived", "analysis-summary.json", summary
                )
                record = clone_store.record_evidence_digest(
                    record.id, "derived/analysis-summary.json", sum_digest
                )
            record = clone_store.update_status(record.id, "analyzed")
        except Exception as exc:
            clone_store.update_status(record.id, "failed", error=str(exc))
            raise

    _emit(record.to_dict(), as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_status(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
    evidence_store: Optional[EvidenceStore] = None,
) -> int:
    _resolve_actor(getattr(args, "as_user", None))
    clone_store = store or AppCloneStore()
    ev_store = evidence_store or EvidenceStore()
    record = clone_store.get(args.clone_id)
    if record is None:
        raise SystemExit(f"Clone {args.clone_id!r} not found.")
    payload = record.to_dict()
    payload["artifacts"] = ev_store.list_artifacts(record.id)
    _emit(payload, as_json=bool(getattr(args, "json", False)))
    return 0


def cmd_clone_list(
    args: argparse.Namespace,
    *,
    store: Optional[AppCloneStore] = None,
) -> int:
    _resolve_actor(getattr(args, "as_user", None))
    clone_store = store or AppCloneStore()
    records = clone_store.list(
        project=getattr(args, "project", None),
        status=getattr(args, "status", None),
        limit=getattr(args, "limit", 50),
    )
    _emit([r.to_dict() for r in records], as_json=bool(getattr(args, "json", False)))
    return 0


# ── Extensible verb registry (Phase 2 adds `spec` and `compare` here) ────────

VerbBuilder = Callable[[argparse._SubParsersAction], None]
VerbHandler = Callable[[argparse.Namespace], int]

CLONE_VERBS: Dict[str, tuple[VerbBuilder, VerbHandler]] = {}


def register_clone_verb(name: str, builder: VerbBuilder, handler: VerbHandler) -> None:
    """Register an additional ``hermes app clone <name>`` verb (used by Phase 2)."""
    CLONE_VERBS[name] = (builder, handler)


def _dispatch_clone(args: argparse.Namespace) -> int:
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
    clone_sub = clone_parser.add_subparsers(dest="clone_verb")

    # start
    p_start = clone_sub.add_parser(
        "start",
        help="Record source URLs + permission statement and request approval in agent-home",
    )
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
    p_cap.add_argument("clone_id", help="Clone ID from `hermes app clone start`")
    p_cap.add_argument("--scenario-file", default=None, help="Optional REA scenario JSON file")
    p_cap.add_argument("--json", action="store_true", help="Output JSON")
    p_cap.set_defaults(func=cmd_app, app_action="clone", clone_verb="capture")

    # analyze
    p_an = clone_sub.add_parser(
        "analyze",
        help="Run offline REA static + data-model analysis on captured Evidence",
    )
    p_an.add_argument("clone_id", help="Clone ID to analyze")
    p_an.add_argument("--json", action="store_true", help="Output JSON")
    p_an.set_defaults(func=cmd_app, app_action="clone", clone_verb="analyze")

    # status
    p_st = clone_sub.add_parser("status", help="Show status and artifacts for a clone")
    p_st.add_argument("clone_id", help="Clone ID")
    p_st.add_argument("--json", action="store_true", help="Output JSON")
    p_st.set_defaults(func=cmd_app, app_action="clone", clone_verb="status")

    # list
    p_ls = clone_sub.add_parser("list", help="List app clone records")
    p_ls.add_argument("--project", default=None, help="Filter by project slug")
    p_ls.add_argument("--status", default=None, help="Filter by status")
    p_ls.add_argument("--limit", type=int, default=50, help="Max records to return")
    p_ls.add_argument("--json", action="store_true", help="Output JSON")
    p_ls.set_defaults(func=cmd_app, app_action="clone", clone_verb="list")

    # Extension verbs registered by Phase 2 (`spec`, `compare`, ...)
    for verb_name, (builder, _handler) in CLONE_VERBS.items():
        builder(clone_sub)

    return app_parser
