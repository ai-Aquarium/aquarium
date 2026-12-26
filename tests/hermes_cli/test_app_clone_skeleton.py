"""Unit tests for Phase 1 skeleton: app_clones table, private Evidence store,
safety gates, and `hermes app clone` CLI (start/capture/analyze + extensibility).
"""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import os
import stat
import time
from pathlib import Path

import pytest

from hermes_cli.app_clone_cmd import (
    CLONE_VERBS,
    acquire_capture_slot,
    cmd_clone_capture,
    cmd_clone_start,
    register_app_subparser,
    register_clone_verb,
)
from hermes_cli.app_clone_safety import (
    ApprovalRequiredError,
    CloneDisabledError,
    OriginNotAllowedError,
    UnsafeTargetError,
    assert_same_origin_redirect,
    get_clone_config,
    normalize_origin,
    validate_target_url,
)
from hermes_cli.app_clone_store import (
    REDACTED,
    AppCloneStore,
    EvidenceStore,
    extract_routes_and_endpoints,
    redact_evidence,
    unwrap_evidence_record,
)


def test_app_clones_lifecycle_and_approver_roles(tmp_path: Path) -> None:
    store = AppCloneStore(hermes_home=tmp_path)
    rec = store.create(
        requester="user-alice",
        source_urls=["https://app.example.com/"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this staging app.",
        project="demo-proj",
        target_hosting="local",
    )
    assert rec.status == "pending_approval"
    assert rec.confirmed_by is None
    assert rec.evidence_digests == {}

    # Members and viewers cannot approve or decline
    with pytest.raises(PermissionError):
        store.approve(rec.id, confirmed_by="user-bob", role="member")
    with pytest.raises(PermissionError):
        store.decline(rec.id, confirmed_by="user-viewer", role="viewer")

    # Owner or admin can approve
    approved = store.approve(rec.id, confirmed_by="user-owner", role="owner")
    assert approved.status == "approved"
    assert approved.confirmed_by == "user-owner"
    assert approved.confirmed_at is not None

    # Record evidence digest, target app, and Phase 2 metadata
    updated = store.record_evidence_digest(rec.id, "raw/browser-scenario.evidence.json", "abc123")
    assert updated.evidence_digests["raw/browser-scenario.evidence.json"] == "abc123"
    updated = store.set_target_app(rec.id, "pulseboard-clone", "local")
    assert updated.target_app_slug == "pulseboard-clone"
    updated = store.update_metadata(rec.id, {"spec_version": 1})
    assert updated.metadata["spec_version"] == 1


def test_evidence_store_private_permissions_and_retention(tmp_path: Path) -> None:
    store = AppCloneStore(hermes_home=tmp_path)
    ev = EvidenceStore(hermes_home=tmp_path)
    rec = store.create(
        requester="user-alice",
        source_urls=["https://app.example.com/"],
        allowed_origins=["https://app.example.com"],
        permission_statement="Authorized copy.",
    )

    # Never allowed inside app repos ($HERMES_HOME/tools)
    with pytest.raises(ValueError, match="never be inside app repos"):
        EvidenceStore(root=tmp_path / "tools" / "my-app", hermes_home=tmp_path)

    raw_path, digest = ev.write_raw_json(rec.id, "browser-scenario.evidence.json", {"records": [{"id": "ev_1"}]})
    assert len(digest) == 64
    assert stat.S_IMODE(raw_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(ev.clone_dir(rec.id).stat().st_mode) == 0o700

    spec_path, _ = ev.write_artifact_json(rec.id, "spec", "clone-spec.json", {"screens": []})
    assert spec_path.exists()

    # Backdate raw file mtime to 10 days ago and run 7-day retention purge
    old_ts = time.time() - 10 * 86400
    os.utime(raw_path, (old_ts, old_ts))
    os.utime(raw_path.parent, (old_ts, old_ts))

    purged = ev.purge_expired_raw(store, retention_days=7)
    assert purged == [rec.id]
    assert not raw_path.exists()
    assert spec_path.exists()  # spec survives raw retention cleanup
    refreshed = store.get(rec.id)
    assert refreshed is not None and refreshed.raw_purged_at is not None


def test_unwrap_evidence_bundle_and_graph_nodes_fallback() -> None:
    bundle = {
        "bundle_version": 1,
        "records": [
            {
                "evidence_id": "ev_js_1",
                "normalized_result": {
                    "graph": {
                        "nodes": [
                            {"id": "n1", "kind": "endpoint", "endpoint_kind": "route", "path": "/issues/:id", "mechanism": "property:path"},
                            {"id": "n2", "kind": "endpoint", "endpoint_kind": "api", "path": "/api/issues", "method": "POST"},
                            {"id": "n3", "kind": "symbol", "name": "render"},
                        ]
                    }
                },
            }
        ],
    }
    rec = unwrap_evidence_record(bundle)
    assert rec["evidence_id"] == "ev_js_1"
    extracted = extract_routes_and_endpoints(bundle)
    assert len(extracted["routes"]) == 1
    assert extracted["routes"][0]["path"] == "/issues/:id"
    assert len(extracted["endpoints"]) == 1
    assert extracted["endpoints"][0]["path"] == "/api/issues"


def test_redact_evidence_strips_custom_headers_and_tokens() -> None:
    sample = {
        "headers": [
            {"name": "Content-Type", "value": "application/json"},
            {"name": "X-Api-Key", "value": "super-secret-key"},
            {"name": "Authorization", "value": "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123456789"},
        ],
        "body": {
            "access_token": "tok_live_123",
            "note": "Authorization: Bearer my-secret-token-value-12345",
            "title": "PulseBoard",
        },
    }
    redacted = redact_evidence(sample)
    assert redacted["headers"][0]["value"] == "application/json"
    assert redacted["headers"][1]["value"] == REDACTED
    assert redacted["headers"][2]["value"] == REDACTED
    assert redacted["body"]["access_token"] == REDACTED
    assert "my-secret-token-value-12345" not in redacted["body"]["note"]
    assert redacted["body"]["title"] == "PulseBoard"


def test_safety_gates_origin_ssrf_and_dns_rebinding() -> None:
    assert get_clone_config({})["enabled"] is False
    assert normalize_origin("HTTPS://Example.COM:443/a/b") == "https://example.com"

    # Private / loopback / metadata IPs refused
    for bad_url in (
        "http://127.0.0.1:8080/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://100.64.0.1/",
        "http://localhost:3000/",
        "file:///etc/passwd",
    ):
        with pytest.raises(UnsafeTargetError):
            validate_target_url(bad_url)

    # DNS rebinding: first lookup public, second lookup private -> refused
    lookups = iter([["93.184.216.34"], ["127.0.0.1"]])
    with pytest.raises(UnsafeTargetError, match="non-public"):
        validate_target_url("https://rebind.example.com/", resolver=lambda h, p: next(lookups))

    # Stable public DNS -> allowed
    origin, ips = validate_target_url(
        "https://app.example.com/dashboard",
        allowed_origins=["https://app.example.com"],
        resolver=lambda h, p: ["93.184.216.34"],
    )
    assert origin == "https://app.example.com"
    assert ips == ["93.184.216.34"]

    # Disallowed origin & cross-origin redirect refused
    with pytest.raises(OriginNotAllowedError):
        validate_target_url(
            "https://other.example.com/",
            allowed_origins=["https://app.example.com"],
            resolver=lambda h, p: ["93.184.216.34"],
        )
    with pytest.raises(OriginNotAllowedError):
        assert_same_origin_redirect(
            "https://app.example.com/start",
            "https://evil.example.com/login",
            ["https://app.example.com"],
        )


def test_cli_start_and_capture_gates_and_phase2_extensibility(tmp_path: Path, capsys) -> None:
    store = AppCloneStore(hermes_home=tmp_path)
    ev = EvidenceStore(hermes_home=tmp_path)

    # 1. start creates pending_approval row
    start_args = argparse.Namespace(
        as_user="user-alice",
        url=["https://app.example.com/"],
        allow_origin=None,
        permission_statement="I own this app.",
        project="demo",
        hosting="local",
        target_slug=None,
        login_method="none",
        json=True,
    )
    assert cmd_clone_start(start_args, store=store) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "pending_approval"

    # 2. capture refused when feature flag is disabled
    cap_args = argparse.Namespace(
        as_user="user-alice",
        clone_id=created["id"],
        scenario_file=None,
        json=True,
    )
    with pytest.raises(CloneDisabledError):
        cmd_clone_capture(cap_args, store=store, evidence_store=ev, config={"apps": {"clone": {"enabled": False}}})

    # 3. capture refused when enabled but not yet approved
    with pytest.raises(ApprovalRequiredError):
        cmd_clone_capture(cap_args, store=store, evidence_store=ev, config={"apps": {"clone": {"enabled": True}}})

    # 4. Phase 2 verb registration hook works cleanly
    def _build_spec(sub):
        p = sub.add_parser("spec")
        p.add_argument("clone_id")
        p.set_defaults(app_action="clone", clone_verb="spec")

    try:
        register_clone_verb("spec", _build_spec, lambda a: 0)
        root = argparse.ArgumentParser()
        register_app_subparser(root.add_subparsers(dest="command"))
        parsed = root.parse_args(["app", "clone", "spec", created["id"]])
        assert parsed.clone_verb == "spec"
        assert parsed.clone_id == created["id"]
    finally:
        CLONE_VERBS.pop("spec", None)


def test_hermes_tools_cli_allowlists_app_clone_and_requires_ticket() -> None:
    cli_path = Path(__file__).resolve().parents[2] / "deploy" / "hermes-tools-cli"
    loader = importlib.machinery.SourceFileLoader("hermes_tools_cli_mod", str(cli_path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)

    path = mod.check([
        "app", "clone", "start",
        "--url", "https://app.example.com",
        "--permission-statement", "I own this app",
        "--json",
    ])
    assert path == ["app", "clone", "start"]
    assert mod.check(["app", "clone", "capture", "clone_0123456789abcdef"]) == ["app", "clone", "capture"]
    assert mod.check(["app", "clone", "analyze", "clone_0123456789abcdef"]) == ["app", "clone", "analyze"]

    # Missing ticket must be refused for `hermes app`
    with pytest.raises(mod.Refused):
        mod.as_requester(["app", "clone", "start"], ["app", "clone", "start"], "", b"secret-key")


def test_acquire_capture_slot_uses_web_capture_queue_resource(tmp_path: Path, monkeypatch) -> None:
    from hermes_cli import work_queue

    monkeypatch.setattr(work_queue, "get_default_hermes_root", lambda: tmp_path)
    monkeypatch.setattr(work_queue, "enabled", lambda: True)

    with acquire_capture_slot("clone_0123456789abcdef", requester="user-alice", title="Capture demo") as unit_id:
        assert unit_id
        snap = work_queue.snapshot()
        web_cap = next(r for r in snap["resources"] if r["name"] == "web-capture")
        assert any(u["id"] == unit_id and u["kind"] == "capture" for u in web_cap["running"])
