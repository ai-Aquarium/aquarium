"""Phase 1 tests: capture sandbox, doctor, agent-home API, and fixture SPA integration."""

from __future__ import annotations

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli.app_clone_api import router as clone_router
from hermes_cli.app_clone_cmd import (
    _audit_captured_redirects,
    cmd_clone_analyze,
    cmd_clone_capture,
)
from hermes_cli.app_clone_doctor import check_rea_runtime, find_chromium_executable
from hermes_cli.app_clone_safety import CloneSafetyError, OriginNotAllowedError
from hermes_cli.app_clone_store import (
    AppCloneStore,
    EvidenceStore,
    extract_blocked_third_party_origins,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_capture_run():
    path = _REPO_ROOT / "deploy" / "aquarium-capture-run"
    loader = importlib.machinery.SourceFileLoader("aquarium_capture_run", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_capture_sandbox_nftables_and_systemd_run(tmp_path: Path):
    mod = _load_capture_run()

    unit_a = "aquarium-capture-clone_0123456789abcdef-1111aaaa"
    unit_b = "aquarium-capture-clone_fedcba9876543210-2222bbbb"
    table_a = mod.make_nft_table_name(unit_a)
    table_b = mod.make_nft_table_name(unit_b)
    assert table_a != table_b

    # Per-unit table + level-3 cgroupv2 match + loopback LOCKED DOWN (no 127.0.0.1 accept!)
    rules = mod.build_nftables_ruleset(
        ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"],
        table_name=table_a,
        unit_name=unit_a,
        allow_dns_stub=False,
    )
    assert f"table inet {table_a}" in rules
    assert f'socket cgroupv2 level 3 "aquarium.slice/aquarium-capture.slice/{unit_a}.service"' in rules
    assert "93.184.216.34" in rules
    assert "2606:2800:220:1:248:1893:25c8:1946" in rules
    assert "tcp dport { 80, 443 } accept" in rules
    assert "127.0.0.1" not in rules
    assert "::1" not in rules
    assert "127.0.0.53" not in rules
    assert "drop" in rules

    # Optional DNS stub allows ONLY 127.0.0.53:53, never 127.0.0.1
    rules_dns = mod.build_nftables_ruleset(
        ["93.184.216.34"],
        table_name=table_a,
        unit_name=unit_a,
        allow_dns_stub=True,
    )
    assert "ip daddr 127.0.0.53 udp dport 53 accept" in rules_dns
    assert "127.0.0.1" not in rules_dns

    for bad_ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1", "192.168.1.5"):
        with pytest.raises(ValueError):
            mod.build_nftables_ruleset([bad_ip], table_name=table_a, unit_name=unit_a)

    # Refuses privileged run users (root, hermes)
    for bad_user in ("root", "hermes"):
        with pytest.raises(ValueError):
            mod.select_unprivileged_user(bad_user)
        with pytest.raises(ValueError):
            mod.build_systemd_run_argv(
                ["/opt/aquarium/rea/node_modules/.bin/rea"],
                unit_name=unit_a,
                table_name=table_a,
                allowed_ips=["93.184.216.34"],
                run_user=bad_user,
            )

    # Validates clone paths stay strictly inside clones_root/<clone_id>/
    clone_id = "clone_0123456789abcdef"
    cdir = tmp_path / clone_id
    cdir.mkdir()
    scen = cdir / "scenario.json"
    scen.write_text("{}", encoding="utf-8")
    mod.validate_clone_paths(clone_id, str(scen), str(cdir / "out.json"), clones_root=tmp_path)
    with pytest.raises(ValueError):
        mod.validate_clone_paths(clone_id, str(scen), "/tmp/escape.json", clones_root=tmp_path)

    # Re-resolves and rejects unstable DNS or private IPs inside root helper
    ips, host_map = mod.resolve_and_validate_origins(
        ["https://example.com"],
        resolver=lambda h, p: ["93.184.216.34"],
    )
    assert ips == ["93.184.216.34"]
    assert "MAP example.com 93.184.216.34" in mod.build_host_resolver_rules(host_map)
    with pytest.raises(ValueError):
        mod.resolve_and_validate_origins(
            ["https://internal.local"],
            resolver=lambda h, p: ["127.0.0.1"],
        )

    argv = mod.build_systemd_run_argv(
        ["/opt/aquarium/rea/node_modules/.bin/rea", "capture-browser-scenario", str(scen)],
        unit_name=unit_a,
        table_name=table_a,
        allowed_ips=["93.184.216.34"],
        run_user="nobody",
        memory_max_mb=1536,
        timeout_seconds=300,
    )
    assert "--slice=aquarium-capture.slice" in argv
    assert "--uid=nobody" in argv
    assert "--property=MemoryMax=1536M" in argv
    assert "--property=KillSignal=SIGTERM" in argv
    assert "--property=RuntimeMaxSec=300" in argv
    assert "--property=PrivateTmp=yes" in argv
    assert "--setenv=NO_UPDATE_NOTIFIER=1" in argv
    assert any(a.startswith("--property=ExecStartPre=+") and f"attach-nft {table_a} {unit_a}" in a for a in argv)
    assert any(a.startswith("--property=ExecStopPost=+") and f"detach-nft {table_a}" in a for a in argv)


def test_capture_fails_closed_when_sandbox_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    ev = EvidenceStore(root=tmp_path / "clones")
    rec = store.create(
        requester="yan",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="Owner test",
    )
    store.approve(rec.id, confirmed_by="yan", role="owner")
    cfg = {"apps": {"clone": {"enabled": True, "rea_prefix": str(tmp_path)}}}

    with (
        patch("hermes_cli.app_clone_cmd.validate_target_url", return_value=("https://example.com", ["93.184.216.34"])),
        patch("os.access", return_value=False),
    ):
        with pytest.raises(CloneSafetyError, match="Refusing unsandboxed capture"):
            cmd_clone_capture(
                argparse.Namespace(clone_id=rec.id, scenario_file=None, json=True, as_user="yan"),
                store=store,
                evidence_store=ev,
                config=cfg,
                allow_loopback=False,
            )


def test_extract_blocked_third_party_origins_marked_unknown():
    bundle = {
        "records": [
            {
                "normalized_result": {
                    "events": [
                        {"kind": "network", "url": "https://app.example.com/api/tasks", "status": 200},
                        {"kind": "network", "url": "https://fonts.googleapis.com/css2?family=Inter", "error": "net::ERR_CONNECTION_TIMED_OUT"},
                        {"kind": "network", "url": "https://cdn.analytics.test/v1.js", "status": 0},
                    ]
                }
            }
        ]
    }
    blocked = extract_blocked_third_party_origins(bundle, ["https://app.example.com"])
    assert [b["origin"] for b in blocked] == [
        "https://cdn.analytics.test",
        "https://fonts.googleapis.com",
    ]
    assert all(b["status"] == "unknown" for b in blocked)
    assert all(b["reason"] == "blocked_by_capture_egress_policy" for b in blocked)


def test_audit_captured_redirects_rejects_structured_off_origin_urls():
    from hermes_cli.app_clone_cmd import _audit_captured_redirects

    # Structured artifacts.url dict (REA 7.2.0 format) redirecting off-origin
    bundle_art = {
        "records": [
            {
                "normalized_result": {
                    "steps": [
                        {
                            "step_index": 0,
                            "before_url": "https://app.example.com/",
                            "artifacts": {"url": {"value": "https://evil.example.org/phish"}},
                        }
                    ]
                }
            }
        ]
    }
    with pytest.raises(CloneSafetyError):
        _audit_captured_redirects(bundle_art, "https://app.example.com/", ["https://app.example.com"])

    # Step after_url redirecting off-origin
    bundle_after = {
        "records": [
            {
                "normalized_result": {
                    "steps": [
                        {
                            "step_index": 0,
                            "before_url": "https://app.example.com/",
                            "after_url": "https://other.example.net/login",
                        }
                    ]
                }
            }
        ]
    }
    with pytest.raises(CloneSafetyError):
        _audit_captured_redirects(bundle_after, "https://app.example.com/", ["https://app.example.com"])

    # Second approved origin is permitted
    bundle_ok = {
        "records": [
            {
                "normalized_result": {
                    "steps": [
                        {
                            "step_index": 0,
                            "before_url": "https://app.example.com/",
                            "after_url": "https://api.example.com/v1",
                            "artifacts": {"url": {"value": "https://api.example.com/v1"}},
                        }
                    ]
                }
            }
        ]
    }
    _audit_captured_redirects(
        bundle_ok,
        "https://app.example.com/",
        ["https://app.example.com", "https://api.example.com"],
    )


def test_doctor_checks_rea_version_digest_chromium_and_ps(tmp_path: Path, monkeypatch):
    import hermes_cli.app_clone_doctor as doctor_mod

    monkeypatch.setattr(doctor_mod, "_USERNS_RESTRICT_SYSCTL", tmp_path / "no-such-sysctl")
    deploy_rea = tmp_path / "deploy_rea"
    deploy_rea.mkdir()
    (deploy_rea / "package.json").write_text(
        json.dumps({"dependencies": {"rea-agents": "7.2.0"}}), encoding="utf-8"
    )
    lock_bytes = b'{"name":"aquarium-rea-runtime","lockfileVersion":3}\n'
    (deploy_rea / "package-lock.json").write_bytes(lock_bytes)
    lock_sha = hashlib.sha256(lock_bytes).hexdigest()

    prefix = tmp_path / "rea_prefix"
    rea_bin = prefix / "node_modules" / ".bin" / "rea"
    rea_bin.parent.mkdir(parents=True)
    rea_bin.write_text("#!/bin/sh\necho 7.2.0\n", encoding="utf-8")
    rea_bin.chmod(0o755)
    pkg_dir = prefix / "node_modules" / "rea-agents"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.json").write_text(json.dumps({"version": "7.2.0"}), encoding="utf-8")
    (prefix / ".rea-lock-sha256").write_text(lock_sha + "\n", encoding="utf-8")

    browsers = tmp_path / "browsers"
    fake_chrome = browsers / "chromium-1234" / "chrome-linux" / "chrome"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_chrome.chmod(0o755)

    (deploy_rea / "node.json").write_text(json.dumps({"version": "22.24.0", "sha256": {}}), encoding="utf-8")
    node_prefix = tmp_path / "node"
    fake_node = node_prefix / "bin" / "node"
    fake_node.parent.mkdir(parents=True)
    fake_node.write_text("#!/bin/sh\necho v22.24.0\n", encoding="utf-8")
    fake_node.chmod(0o755)

    cfg = {"apps": {"clone": {
        "enabled": True,
        "rea_prefix": str(prefix),
        "node_prefix": str(node_prefix),
        "browsers_path": str(browsers),
    }}}
    report = check_rea_runtime(cfg, deploy_rea_dir=deploy_rea)
    assert report["ok"] is True
    assert report["checks"]["node"]["installed_version"] == "22.24.0"
    assert report["checks"]["rea"]["digest_ok"] is True
    assert report["checks"]["chromium"]["path"] == str(fake_chrome)
    assert report["checks"]["ps"]["ok"] is True

    fake_node.write_text("#!/bin/sh\necho v22.23.2\n", encoding="utf-8")
    stale_node = check_rea_runtime(cfg, deploy_rea_dir=deploy_rea)
    assert stale_node["ok"] is False
    assert any(p["kind"] == "node_version_mismatch" for p in stale_node["problems"])
    fake_node.unlink()
    no_node = check_rea_runtime(cfg, deploy_rea_dir=deploy_rea)
    assert any(p["kind"] == "node_missing" for p in no_node["problems"])
    fake_node.write_text("#!/bin/sh\necho v22.24.0\n", encoding="utf-8")
    fake_node.chmod(0o755)

    # Tampered digest must fail doctor
    (prefix / ".rea-lock-sha256").write_text("0" * 64 + "\n", encoding="utf-8")
    bad = check_rea_runtime(cfg, deploy_rea_dir=deploy_rea)
    assert bad["ok"] is False
    assert any(p["kind"] == "rea_digest_mismatch" for p in bad["problems"])


def test_audit_captured_redirects_rejects_cross_origin():
    bundle = {
        "records": [
            {
                "normalized_result": {
                    "steps": [
                        {"artifacts": {"url": "https://app.example.com/dashboard"}},
                        {"artifacts": {"url": "https://evil.example.net/steal"}},
                    ]
                }
            }
        ]
    }
    with pytest.raises(OriginNotAllowedError):
        _audit_captured_redirects(bundle, "https://app.example.com/", ["https://app.example.com"])


def test_agent_home_clone_api_endpoints(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    ev = EvidenceStore(root=tmp_path / "clones")
    rec_alice = store.create(
        requester="alice",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app",
    )
    rec_bob = store.create(
        requester="bob",
        source_urls=["https://other.example.com"],
        allowed_origins=["https://other.example.com"],
        permission_statement="I own this other app",
    )
    ev.write_raw(rec_alice.id, "secret.json", b'{"secret":"never-expose"}')

    app = FastAPI()
    app.include_router(clone_router)
    client = TestClient(app)

    fake_snap = {
        "resources": {
            "web-capture": {
                "running": [],
                "waiting": [{"id": "u1", "position": 2, "ref": {"clone_id": rec_alice.id}}],
            }
        }
    }

    with (
        patch("hermes_cli.app_clone_api._get_store", return_value=store),
        patch("hermes_cli.app_clone_api._get_evidence_store", return_value=ev),
        patch("hermes_cli.work_queue.snapshot", return_value=fake_snap),
    ):
        # Member sees only own clones, gets queue position, cannot approve
        member = SimpleNamespace(user_id="alice", role="member")
        with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=member)):
            r = client.get("/api/app-clones")
            assert r.status_code == 200
            clones = r.json()["clones"]
            assert [c["id"] for c in clones] == [rec_alice.id]
            assert clones[0]["queue_state"] == "waiting"
            assert clones[0]["queue_position"] == 2

            assert client.get(f"/api/app-clones/{rec_bob.id}").status_code == 404
            assert client.post(f"/api/app-clones/{rec_alice.id}/approve").status_code == 403
            assert client.post(f"/api/app-clones/{rec_alice.id}/decline").status_code == 403

        # Owner sees all clones and can approve / decline
        owner = SimpleNamespace(user_id="yan", role="owner")
        with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=owner)):
            r_all = client.get("/api/app-clones")
            assert r_all.status_code == 200
            assert {c["id"] for c in r_all.json()["clones"]} == {rec_alice.id, rec_bob.id}

            r_ok = client.post(f"/api/app-clones/{rec_alice.id}/approve")
            assert r_ok.status_code == 200
            assert r_ok.json()["status"] == "approved"
            assert r_ok.json()["confirmed_by"] == "yan"
            assert "never-expose" not in r_ok.text

            # Already approved -> 409
            assert client.post(f"/api/app-clones/{rec_alice.id}/approve").status_code == 409

            r_dec = client.post(
                f"/api/app-clones/{rec_bob.id}/decline", json={"reason": "No authorization"}
            )
            assert r_dec.status_code == 200
            assert r_dec.json()["status"] == "declined"


def test_agent_home_clone_api_start_retry_and_origins(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    ev = EvidenceStore(root=tmp_path / "clones")

    app = FastAPI()
    app.include_router(clone_router)
    client = TestClient(app)

    alice = SimpleNamespace(user_id="alice", role="member")
    bob = SimpleNamespace(user_id="bob", role="member")
    admin = SimpleNamespace(user_id="yan", role="admin")

    retried_ids: list[str] = []
    notif_mock = AsyncMock(return_value="notif_123")

    with (
        patch("hermes_cli.app_clone_api._get_store", return_value=store),
        patch("hermes_cli.app_clone_api._get_evidence_store", return_value=ev),
        patch("hermes_cli.app_clone_api._raise_clone_approval", new=notif_mock),
        patch("hermes_cli.app_clone_api._enqueue_capture_retry", side_effect=lambda cid, **_kw: retried_ids.append(cid)),
        patch("hermes_cli.app_clone_api.validate_target_url", side_effect=lambda u, **kw: (
            (_ for _ in ()).throw(CloneSafetyError("private")) if "127.0.0.1" in u or "10.0.0.1" in u else ["93.184.216.34"]
        )),
    ):
        # 1. Disabled feature flag -> 403 on POST /api/app-clones
        with (
            patch("hermes_cli.app_clone_api.get_clone_config", return_value={"enabled": False}),
            patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=alice)),
        ):
            r_dis = client.post(
                "/api/app-clones",
                json={
                    "source_urls": ["https://app.example.com"],
                    "target_hosting": "internal",
                    "permission_confirmed": True,
                    "permission_statement": "I own this app",
                },
            )
            assert r_dis.status_code == 403

        # Enable feature flag for remaining tests
        with patch("hermes_cli.app_clone_api.get_clone_config", return_value={"enabled": True}):
            with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=alice)):
                # Missing permission checkbox -> 400
                r_no_perm = client.post(
                    "/api/app-clones",
                    json={
                        "source_urls": ["https://app.example.com"],
                        "target_hosting": "internal",
                        "permission_confirmed": False,
                        "permission_statement": "I own this app",
                    },
                )
                assert r_no_perm.status_code == 400

                # Private URL rejected -> 400
                r_priv = client.post(
                    "/api/app-clones",
                    json={
                        "source_urls": ["http://127.0.0.1:8000"],
                        "target_hosting": "internal",
                        "permission_confirmed": True,
                        "permission_statement": "I own this app",
                    },
                )
                assert r_priv.status_code == 400

                # Valid start matching PR #1466 BFF payload -> 200, pending_approval, notification raised
                r_start = client.post(
                    "/api/app-clones",
                    json={
                        "source_urls": ["https://app.example.com/dashboard"],
                        "pages_or_flows": "Dashboard and settings",
                        "target_hosting": "internal",
                        "permission_confirmed": True,
                        "permission_statement": "I own this app or have permission to copy it",
                        "project": "proj-1",
                    },
                )
                assert r_start.status_code == 200
                created = r_start.json()
                cid = created["id"]
                assert created["status"] == "pending_approval"
                assert created["target_hosting"] == "local"
                assert created["allowed_origins"] == ["https://app.example.com"]
                assert created["metadata"]["pages_or_flows"] == "Dashboard and settings"
                assert created["notification_id"] == "notif_123"
                assert notif_mock.await_count == 1

                # Retry before failed -> 409
                assert client.post(f"/api/app-clones/{cid}/retry").status_code == 409

            # Approve then fail the clone so we can test retry
            store.approve(cid, confirmed_by="yan", role="admin")
            store.update_status(cid, "failed", error="timed out after 300s")

            # Other member (bob) cannot retry or edit origins -> 403
            with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=bob)):
                assert client.post(f"/api/app-clones/{cid}/retry").status_code == 403
                assert (
                    client.patch(
                        f"/api/app-clones/{cid}/origins",
                        json={"allowed_origins": ["https://app.example.com"]},
                    ).status_code
                    == 403
                )

            # Requester (alice) can retry from failed -> approved + re-queued
            with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=alice)):
                r_retry = client.post(f"/api/app-clones/{cid}/retry")
                assert r_retry.status_code == 200
                retried = r_retry.json()
                assert retried["status"] == "approved"
                assert retried["error"] is None
                assert retried["metadata"]["retry_count"] == 1
                assert retried_ids == [cid]

                # Editing allowed origins resets approval back to pending_approval
                r_priv_orig = client.patch(
                    f"/api/app-clones/{cid}/origins",
                    json={"allowed_origins": ["http://10.0.0.1"]},
                )
                assert r_priv_orig.status_code == 400

                r_orig = client.patch(
                    f"/api/app-clones/{cid}/origins",
                    json={"allowed_origins": ["https://app.example.com", "https://api.example.com"]},
                )
                assert r_orig.status_code == 200
                patched = r_orig.json()
                assert patched["status"] == "pending_approval"
                assert patched["confirmed_by"] is None
                assert patched["confirmed_at"] is None
                assert patched["allowed_origins"] == [
                    "https://api.example.com",
                    "https://app.example.com",
                ]
                assert notif_mock.await_count == 2

            # Admin can also retry from failed and edit origins
            store.approve(cid, confirmed_by="yan", role="admin")
            store.update_status(cid, "failed", error="network error")
            with patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=admin)):
                r_admin_retry = client.post(f"/api/app-clones/{cid}/retry")
                assert r_admin_retry.status_code == 200
                assert r_admin_retry.json()["status"] == "approved"
                assert retried_ids == [cid, cid]

                r_admin_orig = client.patch(
                    f"/api/app-clones/{cid}/origins",
                    json={"allowed_origins": ["https://app.example.com"]},
                )
                assert r_admin_orig.status_code == 200
                assert r_admin_orig.json()["status"] == "pending_approval"
                assert r_admin_orig.json()["confirmed_by"] is None


def test_fixture_spa_real_rea_integration(tmp_path: Path, monkeypatch):
    """End-to-end REA capture + analyze against tests/fixtures/clone-sample/ when REA & Chromium exist."""
    rea_prefix = None
    for candidate in (Path("/opt/aquarium/rea"), Path("/tmp/rea-test-prefix")):
        if (candidate / "node_modules" / ".bin" / "rea").is_file():
            rea_prefix = candidate
            break
    chromium = find_chromium_executable()
    if rea_prefix is None or chromium is None:
        pytest.skip("Real REA prefix or Chromium not installed in this environment")

    # Ensure node >= 22 is on PATH if installed via nvm
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    if not shutil.which("node") and nvm_dir.is_dir():
        for ver_dir in sorted(nvm_dir.iterdir(), reverse=True):
            bin_dir = ver_dir / "bin"
            if (bin_dir / "node").is_file():
                monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
                break
    if not shutil.which("node"):
        pytest.skip("Node runtime not found on PATH")

    fixture_dir = _REPO_ROOT / "tests" / "fixtures" / "clone-sample"
    sys.path.insert(0, str(fixture_dir))
    try:
        from server import start_fixture_server
    finally:
        sys.path.pop(0)

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    ev = EvidenceStore(root=tmp_path / "clones")
    cfg = {
        "apps": {
            "clone": {
                "enabled": True,
                "rea_prefix": str(rea_prefix),
                "capture_timeout_seconds": 120,
                "max_network_body_bytes": 524288,
            }
        }
    }

    srv, _thread, base_url = start_fixture_server()
    try:
        rec = store.create(
            requester="yan",
            source_urls=[base_url],
            allowed_origins=[base_url],
            permission_statement="Authorized local fixture SPA test",
        )
        store.approve(rec.id, confirmed_by="yan", role="owner")

        scenario_file = tmp_path / "scenario.json"
        scenario_file.write_text(
            json.dumps(
                {
                    "browser": {"mode": "launch", "headless": True, "executable_path": chromium},
                    "start_url": {"url": f"{base_url}/#/tasks"},
                    "actions": [
                        {
                            "step_id": "goto-tasks",
                            "action": "goto",
                            "destination": {"url": f"{base_url}/#/tasks"},
                            "wait_until": "load",
                        },
                        {
                            "step_id": "goto-analytics",
                            "action": "goto",
                            "destination": {"url": f"{base_url}/#/analytics"},
                            "wait_until": "load",
                        },
                    ],
                    "capture": {
                        "at_end": ["url", "dom", "screenshot"],
                        "events": ["network", "console"],
                        "network": {
                            "request_body": True,
                            "response_body": True,
                            "header_values": False,
                        },
                        "limits": {"max_network_body_bytes": 524288},
                    },
                }
            ),
            encoding="utf-8",
        )

        rc_cap = cmd_clone_capture(
            argparse.Namespace(
                clone_id=rec.id,
                scenario_file=str(scenario_file),
                json=True,
                as_user="yan",
            ),
            store=store,
            evidence_store=ev,
            config=cfg,
            allow_loopback=True,
        )
        assert rc_cap == 0
        raw_file = tmp_path / "clones" / rec.id / "raw" / "browser-scenario.evidence.json"
        assert raw_file.is_file()
        assert (raw_file.stat().st_mode & 0o777) == 0o600

        rc_an = cmd_clone_analyze(
            argparse.Namespace(clone_id=rec.id, cdp_url=None, json=True, as_user="yan"),
            store=store,
            evidence_store=ev,
            config=cfg,
        )
        assert rc_an == 0
        updated = store.get(rec.id)
        assert updated is not None
        assert updated.status == "analyzed"
        assert updated.rea_version == "7.2.0"
        assert "derived/js-app-struct.evidence.json" in updated.evidence_digests
        assert "derived/environment-manifest.json" in updated.evidence_digests
        assert "derived/analysis-summary.json" in updated.evidence_digests
        # Verify nothing was written under $HERMES_HOME/tools
        assert not (tmp_path / "tools").exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_queue_info_for_clones_reads_list_resources_snapshot(monkeypatch):
    """work_queue.snapshot()['resources'] is a list of resource dicts, not a dict."""
    from hermes_cli import work_queue
    from hermes_cli.app_clone_api import _queue_info_for_clones

    fake_snap = {
        "enabled": True,
        "resources": [
            {"name": "model", "running": [], "waiting": []},
            {
                "name": "web-capture",
                "capacity": 1,
                "running": [
                    {"id": "u_run", "ref": {"clone_id": "clone_1"}},
                ],
                "waiting": [
                    {"id": "u_wait", "position": 1, "ref": {"clone_id": "clone_2"}},
                ],
            },
        ],
    }
    monkeypatch.setattr(work_queue, "snapshot", lambda: fake_snap)
    info = _queue_info_for_clones()
    assert info["clone_1"] == {"state": "running", "position": 0, "unit_id": "u_run"}
    assert info["clone_2"] == {"state": "waiting", "position": 1, "unit_id": "u_wait"}


def test_enqueue_capture_retry_passes_namespace_to_cmd_clone_capture(monkeypatch):
    """_enqueue_capture_retry must pass an argparse.Namespace to cmd_clone_capture."""
    import threading
    from hermes_cli import app_clone_cmd
    from hermes_cli.app_clone_api import _enqueue_capture_retry

    seen = {}
    done = threading.Event()

    def _fake_capture(args, **_kwargs):
        seen["args"] = args
        done.set()
        return 0

    monkeypatch.setattr(app_clone_cmd, "cmd_clone_capture", _fake_capture)
    _enqueue_capture_retry("clone_retry_1", as_user="alice")
    assert done.wait(timeout=5.0)
    assert isinstance(seen["args"], argparse.Namespace)
    assert seen["args"].clone_id == "clone_retry_1"
    assert seen["args"].as_user == "alice"
    assert seen["args"].scenario_file is None
    assert seen["args"].json is False


def test_rea_runs_on_its_pinned_node_not_the_box_node(tmp_path: Path, monkeypatch):
    from hermes_cli.app_clone_cmd import _rea_env

    node_prefix = tmp_path / "node"
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert _rea_env({"node_prefix": str(node_prefix)})["PATH"] == "/usr/bin:/bin"
    (node_prefix / "bin").mkdir(parents=True)
    (node_prefix / "bin" / "node").write_text("", encoding="utf-8")
    assert _rea_env({"node_prefix": str(node_prefix)})["PATH"] == f"{node_prefix / 'bin'}:/usr/bin:/bin"

    mod = _load_capture_run()
    argv = mod.build_systemd_run_argv(
        ["/opt/aquarium/rea/node_modules/.bin/rea"],
        unit_name="aquarium-capture-test1",
        table_name="aq_cap_test1",
        allowed_ips=["93.184.216.34"],
        run_user="nobody",
        env={"PATH": "/tmp/evil"},
    )
    paths = [a for a in argv if a.startswith("--setenv=PATH=")]
    assert paths == ["--setenv=PATH=/opt/aquarium/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]


def test_shared_clone_approval_notification_helper_imports_and_works(tmp_path: Path, monkeypatch):
    """Both app_clone_api and app_clone_cmd share the working notification helper using real modules."""
    import asyncio
    from types import SimpleNamespace
    import hermes_cli.datastore as datastore_mod
    import hermes_cli.human_comms as human_comms_mod
    from hermes_cli.app_clone_api import _raise_clone_approval
    from hermes_cli.app_clone_cmd import _raise_approval_notification
    from hermes_cli.app_clone_store import AppCloneStore

    store = AppCloneStore(hermes_home=tmp_path)
    record = store.create(
        requester="alice",
        source_urls=["https://pulseboard.example.com/app"],
        allowed_origins=["https://pulseboard.example.com"],
        permission_statement="I own this app",
    )

    calls = []

    class _FakeNotificationStore:
        def __init__(self, prod_store):
            self.prod_store = prod_store

        async def initialize(self):
            return None

        async def create(self, **kwargs):
            calls.append(kwargs)
            return human_comms_mod.CreateResult(
                notification=SimpleNamespace(id=f"ntf_{len(calls)}"),
                created=True,
                auto_answered=False,
                deliver_now=True,
            )

    monkeypatch.setattr(datastore_mod, "get_store", lambda name, env: ("fake_store", name, env))
    monkeypatch.setattr(human_comms_mod, "NotificationStore", _FakeNotificationStore)

    api_notif_id = asyncio.run(_raise_clone_approval(record))
    cli_notif_id = _raise_approval_notification(record)

    assert api_notif_id == "ntf_1"
    assert cli_notif_id == "ntf_2"
    assert len(calls) == 2
    for call in calls:
        assert call["kind"] == "proactive_ask"
        assert call["target_user_id"] == "alice"
        assert call["title"] == "Approve copying pulseboard.example.com"
        assert call["dedupe_key"] == f"app-clone-approve:{record.id}"
        assert "visibility" not in call
        assert call["context"]["clone_id"] == record.id
        assert call["context"]["host"] == "pulseboard.example.com"


def test_cli_start_and_sibling_verbs_accept_as_flag(tmp_path: Path, monkeypatch):
    """`hermes app clone start --as <user>` and sibling verbs parse --as and preserve ticket enforcement."""
    from hermes_cli import principal_ticket
    from hermes_cli.app_clone_cmd import cmd_clone_start, register_app_subparser
    from hermes_cli.app_clone_store import AppCloneStore

    monkeypatch.delenv(principal_ticket.ENV_VAR, raising=False)
    monkeypatch.delenv("HERMES_TOOLS_CLI", raising=False)
    monkeypatch.setattr("hermes_cli.app_clone_cmd._raise_approval_notification", lambda _rec: None)

    parser = argparse.ArgumentParser(prog="hermes")
    register_app_subparser(parser.add_subparsers(dest="command"))

    # `start --as alice` records requester="alice" instead of $USER.
    args = parser.parse_args([
        "app", "clone", "start",
        "--as", "alice",
        "--url", "https://example.com",
        "--permission-statement", "I own it",
        "--json",
    ])
    assert args.as_user == "alice"
    store = AppCloneStore(hermes_home=tmp_path)
    assert cmd_clone_start(args, store=store) == 0
    records = store.list()
    assert len(records) == 1
    assert records[0].requester == "alice"

    # Parent-level `--as` is not clobbered by subparser defaults.
    parent_args = parser.parse_args([
        "app", "--as", "carol", "clone", "start",
        "--url", "https://example.com",
        "--permission-statement", "I own it",
    ])
    assert parent_args.as_user == "carol"

    # Sibling verbs all accept `--as`.
    verb_invocations = [
        ["app", "clone", "capture", "clone_1234567890ab", "--as", "bob"],
        ["app", "clone", "analyze", "clone_1234567890ab", "--as", "bob"],
        ["app", "clone", "status", "clone_1234567890ab", "--as", "bob"],
        ["app", "clone", "list", "--as", "bob"],
        ["app", "clone", "doctor", "--as", "bob"],
        ["app", "clone", "spec", "clone_1234567890ab", "--as", "bob"],
        ["app", "clone", "compare", "my-app", "--clone-id", "clone_1234567890ab", "--clone-capture", "cap.json", "--as", "bob"],
    ]
    for argv in verb_invocations:
        parsed = parser.parse_args(argv)
        assert parsed.as_user == "bob", f"failed for {argv}"

    # Agent-terminal path still enforces the principal ticket against mismatched --as.
    monkeypatch.setenv("HERMES_TOOLS_CLI", "1")
    monkeypatch.setenv(principal_ticket.ENV_VAR, "valid-ticket")
    monkeypatch.setattr(principal_ticket, "verify", lambda _t: "real-user")
    with pytest.raises(SystemExit, match="does not match the requester's principal ticket"):
        cmd_clone_start(args, store=store)


def test_set_notification_id_preserves_concurrent_approval(tmp_path: Path):
    """Recording notification_id after awaiting notification creation must not overwrite an admin decision."""
    from hermes_cli.app_clone_store import AppCloneStore

    store = AppCloneStore(hermes_home=tmp_path)
    record = store.create(
        requester="alice",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="I own this site",
    )
    approved = store.approve(record.id, confirmed_by="owner-1", role="owner")
    assert approved.status == "approved"

    after = store.set_notification_id(record.id, "ntf_late_1")
    assert after.status == "approved"
    assert after.confirmed_by == "owner-1"
    assert after.notification_id == "ntf_late_1"


def test_expire_clone_approval_notification_settles_pending_row(monkeypatch):
    """Approving or declining a clone expires its app-clone-approve:<id> notification."""
    import asyncio
    import hermes_cli.datastore as datastore_mod
    import hermes_cli.human_comms as human_comms_mod
    from hermes_cli.app_clone_api import _expire_clone_approval

    expired_batches = []

    class _FakeNotificationStore:
        def __init__(self, _store):
            pass

        async def initialize(self):
            return None

        async def expire_pending(self, dedupe_keys):
            keys = list(dedupe_keys)
            expired_batches.append(keys)
            return len(keys)

    monkeypatch.setattr(datastore_mod, "get_store", lambda name, env: ("fake_store", name, env))
    monkeypatch.setattr(human_comms_mod, "NotificationStore", _FakeNotificationStore)

    count = asyncio.run(_expire_clone_approval("clone_deadbeef1234"))
    assert count == 1
    assert expired_batches == [["app-clone-approve:clone_deadbeef1234"]]


def test_capture_run_clones_root_allowlist_and_refusals(tmp_path: Path):
    """aquarium-capture-run accepts roots derived from root-owned systemd units and refuses arbitrary/symlinked roots."""
    mod = _load_capture_run()

    systemd_dir = tmp_path / "systemd"
    systemd_dir.mkdir(mode=0o755)

    prod_home = tmp_path / "hermes-home"
    staging_home = tmp_path / "hermes-home-staging"
    envfile_home = tmp_path / "hermes-home-envfile"
    writable_home = tmp_path / "hermes-home-writable"
    sym_home_target = tmp_path / "sym-home-target"
    sym_home = tmp_path / "hermes-home-symlink"
    evil_dir = tmp_path / "evil"

    for d in (
        prod_home / "clones",
        prod_home / "profiles" / "coder" / "clones",
        staging_home / "clones",
        envfile_home / "clones",
        writable_home / "clones",
        sym_home_target / "clones",
        evil_dir,
    ):
        d.mkdir(parents=True)
    sym_home.symlink_to(sym_home_target)

    # 1. Standard Environment= unit
    unit_prod = systemd_dir / "hermes-gateway.service"
    unit_prod.write_text(f"[Service]\nEnvironment=HERMES_HOME={prod_home}\n", encoding="utf-8")
    unit_prod.chmod(0o644)

    # 2. Drop-in .service.d/*.conf with quoted Environment=
    dropin_dir = systemd_dir / "agent-home.service.d"
    dropin_dir.mkdir(mode=0o755)
    dropin_conf = dropin_dir / "override.conf"
    dropin_conf.write_text(
        f'[Service]\nEnvironment="FOO=1" "HERMES_HOME={staging_home}"\n',
        encoding="utf-8",
    )
    dropin_conf.chmod(0o644)

    # 3. Trusted EnvironmentFile=
    env_file = tmp_path / "hermes.env"
    env_file.write_text(f"HERMES_HOME={envfile_home}\n", encoding="utf-8")
    env_file.chmod(0o600)
    unit_envfile = systemd_dir / "hermes-dashboard.service"
    unit_envfile.write_text(f"[Service]\nEnvironmentFile=-{env_file}\n", encoding="utf-8")
    unit_envfile.chmod(0o644)

    # 4. World-writable unit must be ignored
    unit_bad_mode = systemd_dir / "hermes-bad.service"
    unit_bad_mode.write_text(f"[Service]\nEnvironment=HERMES_HOME={writable_home}\n", encoding="utf-8")
    unit_bad_mode.chmod(0o666)

    # 5. Symlinked HERMES_HOME must be refused
    unit_sym_home = systemd_dir / "hermes-sym.service"
    unit_sym_home.write_text(f"[Service]\nEnvironment=HERMES_HOME={sym_home}\n", encoding="utf-8")
    unit_sym_home.chmod(0o644)

    uids = {os.getuid()}

    # Allowed roots
    assert mod.resolve_allowed_clones_root(
        str(prod_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
    ) == (prod_home / "clones").resolve()
    assert mod.resolve_allowed_clones_root(
        str(staging_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
    ) == (staging_home / "clones").resolve()
    assert mod.resolve_allowed_clones_root(
        str(envfile_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
    ) == (envfile_home / "clones").resolve()
    assert mod.resolve_allowed_clones_root(
        str(prod_home / "profiles" / "coder" / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
    ) == (prod_home / "profiles" / "coder" / "clones").resolve()
    assert mod.resolve_allowed_clones_root(
        None, systemd_dir=systemd_dir, trusted_uids=uids
    ) == mod.DEFAULT_CLONES_ROOT.resolve()

    # Validate clone paths inside an allowed staging root
    clone_id = "clone_0123456789abcdef"
    work_dir = staging_home / "clones" / clone_id / "work-abc"
    work_dir.mkdir(parents=True)
    scen = work_dir / "scenario.json"
    scen.write_text("{}", encoding="utf-8")
    resolved_root = mod.resolve_allowed_clones_root(
        str(staging_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
    )
    clone_dir, scen_out, ev_out = mod.validate_clone_paths(
        clone_id, str(scen), str(work_dir / "evidence.json"), clones_root=resolved_root
    )
    assert clone_dir == (staging_home / "clones" / clone_id).resolve()
    assert scen_out == scen.resolve()
    assert ev_out == (work_dir / "evidence.json").resolve()

    # Refused arbitrary / untrusted roots
    for bad_root in (
        str(tmp_path / "arbitrary" / "clones"),
        "/tmp/evil/clones",
        str(writable_home / "clones"),
        str(prod_home / "tools" / "myapp" / "clones"),
        str(prod_home / "profiles" / ".." / "clones"),
        "relative/clones",
    ):
        with pytest.raises(ValueError):
            mod.resolve_allowed_clones_root(bad_root, systemd_dir=systemd_dir, trusted_uids=uids)

    # Refused symlinked roots (symlinked home, symlinked clones dir, symlinked profile dir, symlinked clone_id dir)
    with pytest.raises(ValueError):
        mod.resolve_allowed_clones_root(
            str(sym_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
        )

    sym_clones_home = tmp_path / "hermes-home-symclones"
    sym_clones_home.mkdir()
    (sym_clones_home / "clones").symlink_to(evil_dir)
    unit_sym_clones = systemd_dir / "hermes-symclones.service"
    unit_sym_clones.write_text(f"[Service]\nEnvironment=HERMES_HOME={sym_clones_home}\n", encoding="utf-8")
    unit_sym_clones.chmod(0o644)
    with pytest.raises(ValueError, match="symlink"):
        mod.resolve_allowed_clones_root(
            str(sym_clones_home / "clones"), systemd_dir=systemd_dir, trusted_uids=uids
        )

    sym_profile_target = evil_dir / "prof"
    (sym_profile_target / "clones").mkdir(parents=True)
    (prod_home / "profiles" / "evilprof").symlink_to(sym_profile_target)
    with pytest.raises(ValueError, match="symlink"):
        mod.resolve_allowed_clones_root(
            str(prod_home / "profiles" / "evilprof" / "clones"),
            systemd_dir=systemd_dir,
            trusted_uids=uids,
        )

    sym_clone_id = "clone_fedcba9876543210"
    (staging_home / "clones" / sym_clone_id).symlink_to(evil_dir)
    (evil_dir / "scenario.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="symlink"):
        mod.validate_clone_paths(
            sym_clone_id,
            str(staging_home / "clones" / sym_clone_id / "scenario.json"),
            str(staging_home / "clones" / sym_clone_id / "out.json"),
            clones_root=resolved_root,
        )


def test_doctor_flags_unaccepted_clones_root(tmp_path: Path, monkeypatch):
    """hermes app clone doctor flags when the active profile's clones root is rejected by aquarium-capture-run."""
    import hermes_cli.app_clone_doctor as doctor_mod

    monkeypatch.setattr(doctor_mod, "_USERNS_RESTRICT_SYSCTL", tmp_path / "no-such-sysctl")
    deploy_rea = tmp_path / "deploy_rea"
    deploy_rea.mkdir()
    (deploy_rea / "package.json").write_text(
        json.dumps({"dependencies": {"rea-agents": "7.2.0"}}), encoding="utf-8"
    )
    lock_bytes = b'{"name":"aquarium-rea-runtime","lockfileVersion":3}\n'
    (deploy_rea / "package-lock.json").write_bytes(lock_bytes)
    lock_sha = hashlib.sha256(lock_bytes).hexdigest()
    (deploy_rea / "node.json").write_text(json.dumps({"version": "22.24.0", "sha256": {}}), encoding="utf-8")

    prefix = tmp_path / "rea_prefix"
    rea_bin = prefix / "node_modules" / ".bin" / "rea"
    rea_bin.parent.mkdir(parents=True)
    rea_bin.write_text("#!/bin/sh\necho 7.2.0\n", encoding="utf-8")
    rea_bin.chmod(0o755)
    pkg_dir = prefix / "node_modules" / "rea-agents"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.json").write_text(json.dumps({"version": "7.2.0"}), encoding="utf-8")
    (prefix / ".rea-lock-sha256").write_text(lock_sha + "\n", encoding="utf-8")

    node_prefix = tmp_path / "node"
    fake_node = node_prefix / "bin" / "node"
    fake_node.parent.mkdir(parents=True)
    fake_node.write_text("#!/bin/sh\necho v22.24.0\n", encoding="utf-8")
    fake_node.chmod(0o755)

    browsers = tmp_path / "browsers"
    fake_chrome = browsers / "chromium-1234" / "chrome-linux" / "chrome"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_chrome.chmod(0o755)

    allowed_home = tmp_path / "hermes-home"
    (allowed_home / "clones").mkdir(parents=True)
    unconfigured_home = tmp_path / "hermes-home-unconfigured"
    (unconfigured_home / "clones").mkdir(parents=True)

    systemd_dir = tmp_path / "systemd"
    systemd_dir.mkdir(mode=0o755)
    unit = systemd_dir / "hermes-gateway.service"
    unit.write_text(f"[Service]\nEnvironment=HERMES_HOME={allowed_home}\n", encoding="utf-8")
    unit.chmod(0o644)

    cfg = {
        "apps": {
            "clone": {
                "enabled": True,
                "rea_prefix": str(prefix),
                "node_prefix": str(node_prefix),
                "browsers_path": str(browsers),
            }
        }
    }
    uids = {os.getuid()}

    # Configured HERMES_HOME passes
    monkeypatch.setenv("HERMES_HOME", str(allowed_home))
    ok_report = check_rea_runtime(
        cfg,
        deploy_rea_dir=deploy_rea,
        systemd_dir=systemd_dir,
        helper_path=_REPO_ROOT / "deploy" / "aquarium-capture-run",
        trusted_uids=uids,
    )
    assert ok_report["ok"] is True
    assert ok_report["checks"]["capture_sandbox"]["clones_root_allowed"] is True

    # Unconfigured HERMES_HOME is flagged by doctor
    monkeypatch.setenv("HERMES_HOME", str(unconfigured_home))
    bad_report = check_rea_runtime(
        cfg,
        deploy_rea_dir=deploy_rea,
        systemd_dir=systemd_dir,
        helper_path=_REPO_ROOT / "deploy" / "aquarium-capture-run",
        trusted_uids=uids,
    )
    assert bad_report["ok"] is False
    assert bad_report["checks"]["capture_sandbox"]["clones_root_allowed"] is False
    assert any(p["kind"] == "clones_root_not_allowed" for p in bad_report["problems"])

    # Stale helper (without allowlist support) is also flagged even for configured HERMES_HOME
    stale_helper = tmp_path / "aquarium-capture-run-stale"
    stale_helper.write_text(
        'from pathlib import Path\nDEFAULT_CLONES_ROOT = Path("/home/hermes/.hermes/clones")\n',
        encoding="utf-8",
    )
    stale_helper.chmod(0o755)
    monkeypatch.setenv("HERMES_HOME", str(allowed_home))
    stale_report = check_rea_runtime(
        cfg,
        deploy_rea_dir=deploy_rea,
        systemd_dir=systemd_dir,
        helper_path=stale_helper,
        trusted_uids=uids,
    )
    assert stale_report["ok"] is False
    assert stale_report["checks"]["capture_sandbox"]["clones_root_allowed"] is False
    assert any(p["kind"] == "clones_root_not_allowed" for p in stale_report["problems"])


def test_approve_clone_queues_capture_when_enabled_and_sandbox_present(tmp_path: Path, monkeypatch):
    """POST /api/app-clones/{id}/approve queues capture as requester when enabled+sandboxed, else records a hint."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    ev = EvidenceStore(root=tmp_path / "clones")

    app = FastAPI()
    app.include_router(clone_router)
    client = TestClient(app)

    owner = SimpleNamespace(user_id="yan", role="owner")
    queued_calls: list[tuple[str, str | None]] = []

    def _record_enqueue(cid: str, *, as_user: str | None = None, **_kw) -> None:
        queued_calls.append((cid, as_user))

    with (
        patch("hermes_cli.app_clone_api._get_store", return_value=store),
        patch("hermes_cli.app_clone_api._get_evidence_store", return_value=ev),
        patch("hermes_cli.app_clone_api._principal", new=AsyncMock(return_value=owner)),
        patch("hermes_cli.app_clone_api._expire_clone_approval", new=AsyncMock(return_value=1)),
        patch("hermes_cli.app_clone_api._enqueue_capture_retry", side_effect=_record_enqueue),
    ):
        # 1. Enabled + sandbox present -> queues capture as requester (alice)
        rec1 = store.create(
            requester="alice",
            source_urls=["https://app.example.com"],
            allowed_origins=["https://app.example.com"],
            permission_statement="I own this app",
        )
        with (
            patch("hermes_cli.app_clone_api.get_clone_config", return_value={"enabled": True}),
            patch("hermes_cli.app_clone_api._capture_sandbox_available", return_value=True),
        ):
            r1 = client.post(f"/api/app-clones/{rec1.id}/approve")
            assert r1.status_code == 200
            body1 = r1.json()
            assert body1["status"] == "approved"
            assert body1["error"] is None
            assert queued_calls == [(rec1.id, "alice")]

        # 2. Cloning disabled -> stays approved, does not queue, records clear hint
        rec2 = store.create(
            requester="alice",
            source_urls=["https://app.example.com"],
            allowed_origins=["https://app.example.com"],
            permission_statement="I own this app",
        )
        with (
            patch("hermes_cli.app_clone_api.get_clone_config", return_value={"enabled": False}),
            patch("hermes_cli.app_clone_api._capture_sandbox_available", return_value=True),
        ):
            r2 = client.post(f"/api/app-clones/{rec2.id}/approve")
            assert r2.status_code == 200
            body2 = r2.json()
            assert body2["status"] == "approved"
            assert body2["error"] and "apps.clone.enabled" in body2["error"]
            assert len(queued_calls) == 1

        # 3. Sandbox missing -> stays approved, does not queue, records clear hint
        rec3 = store.create(
            requester="alice",
            source_urls=["https://app.example.com"],
            allowed_origins=["https://app.example.com"],
            permission_statement="I own this app",
        )
        with (
            patch("hermes_cli.app_clone_api.get_clone_config", return_value={"enabled": True}),
            patch("hermes_cli.app_clone_api._capture_sandbox_available", return_value=False),
        ):
            r3 = client.post(f"/api/app-clones/{rec3.id}/approve")
            assert r3.status_code == 200
            body3 = r3.json()
            assert body3["status"] == "approved"
            assert body3["error"] and "aquarium-capture-run" in body3["error"]
            assert len(queued_calls) == 1


def test_capture_startup_failure_marks_approved_clone_failed_safely(tmp_path: Path, monkeypatch):
    """Startup errors (including SystemExit) mark the same approved clone failed without clobbering edits."""
    import threading
    from hermes_cli.app_clone_api import _enqueue_capture_retry

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")

    # 1. SystemExit (e.g. missing REA binary) marks still-approved clone as failed
    rec_sys = store.create(
        requester="alice",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app",
    )
    approved_sys = store.approve(rec_sys.id, confirmed_by="yan", role="owner")
    done1 = threading.Event()

    def _boom_sysexit(_args):
        try:
            raise SystemExit("REA binary not found at /opt/aquarium/rea/node_modules/.bin/rea")
        finally:
            done1.set()

    with (
        patch("hermes_cli.app_clone_api._get_store", return_value=store),
        patch("hermes_cli.app_clone_cmd.cmd_clone_capture", side_effect=_boom_sysexit),
    ):
        _enqueue_capture_retry(
            approved_sys.id,
            as_user="alice",
            expected_confirmed_at=approved_sys.confirmed_at,
        )
        assert done1.wait(timeout=5)
        # Allow the worker's except handler to flush SQLite write
        for _ in range(50):
            cur = store.get(approved_sys.id)
            if cur and cur.status == "failed":
                break
            import time as _t
            _t.sleep(0.02)
        cur = store.get(approved_sys.id)
        assert cur is not None
        assert cur.status == "failed"
        assert cur.error and "REA binary not found" in cur.error

    # 2. If origins were edited (status -> pending_approval) before startup fails, do NOT clobber
    rec_edit = store.create(
        requester="alice",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app",
    )
    approved_edit = store.approve(rec_edit.id, confirmed_by="yan", role="owner")
    store.update_allowed_origins(
        approved_edit.id,
        allowed_origins=["https://other.example.com"],
        updated_by="alice",
    )
    done2 = threading.Event()

    def _boom_safety(_args):
        try:
            raise CloneSafetyError("origin mismatch")
        finally:
            done2.set()

    with (
        patch("hermes_cli.app_clone_api._get_store", return_value=store),
        patch("hermes_cli.app_clone_cmd.cmd_clone_capture", side_effect=_boom_safety),
    ):
        _enqueue_capture_retry(
            approved_edit.id,
            as_user="alice",
            expected_confirmed_at=approved_edit.confirmed_at,
        )
        assert done2.wait(timeout=5)
        import time as _t
        _t.sleep(0.05)
        cur2 = store.get(approved_edit.id)
        assert cur2 is not None
        assert cur2.status == "pending_approval"
        assert cur2.error is None

    # 3. If a requester retries (requeue_failed preserves confirmed_at but updates updated_at),
    # an older worker's failure handler must NOT cancel the new retry attempt.
    rec_retry = store.create(
        requester="alice",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app",
    )
    approved_retry = store.approve(rec_retry.id, confirmed_by="yan", role="owner")
    store.update_status(approved_retry.id, "failed", error="first failure")
    requeued = store.requeue_failed(approved_retry.id, requested_by="alice")
    assert requeued.confirmed_at == approved_retry.confirmed_at
    assert requeued.updated_at != approved_retry.updated_at

    # Old worker tries to mark failed with old updated_at -> must NOT match
    assert (
        store.mark_failed_if_approved(
            approved_retry.id,
            error="stale worker error",
            expected_confirmed_at=approved_retry.confirmed_at,
            expected_updated_at=approved_retry.updated_at,
        )
        is False
    )
    cur3 = store.get(approved_retry.id)
    assert cur3 is not None
    assert cur3.status == "approved"
    assert cur3.error is None

    # New worker with requeued.updated_at DOES match
    assert (
        store.mark_failed_if_approved(
            approved_retry.id,
            error="new worker error",
            expected_confirmed_at=requeued.confirmed_at,
            expected_updated_at=requeued.updated_at,
        )
        is True
    )
    cur3_after = store.get(approved_retry.id)
    assert cur3_after is not None
    assert cur3_after.status == "failed"
    assert cur3_after.error == "new worker error"


def test_claim_approved_for_capture_is_atomic(tmp_path: Path):
    """claim_approved_for_capture transitions approved->capturing atomically and rejects revoked/active clones."""
    store = AppCloneStore(db_path=tmp_path / "app_clones.db")
    rec = store.create(
        requester="alice",
        source_urls=["https://app.example.com"],
        allowed_origins=["https://app.example.com"],
        permission_statement="I own this app",
    )
    # Pending clone cannot be claimed
    with pytest.raises(ValueError, match="no longer in 'approved' state"):
        store.claim_approved_for_capture(rec.id, queue_unit_id="u1")

    # Approve, then claim once -> succeeds; second claim fails; concurrent origin edit fails
    store.approve(rec.id, confirmed_by="yan", role="owner")
    claimed = store.claim_approved_for_capture(rec.id, queue_unit_id="u1")
    assert claimed.status == "capturing"
    assert claimed.queue_unit_id == "u1"

    with pytest.raises(ValueError, match="no longer in 'approved' state"):
        store.claim_approved_for_capture(rec.id, queue_unit_id="u2")

    with pytest.raises(ValueError, match="currently 'capturing'"):
        store.update_allowed_origins(
            rec.id,
            allowed_origins=["https://evil.example.com"],
            updated_by="alice",
        )


def test_doctor_inconclusive_on_unreadable_env_file(tmp_path: Path, monkeypatch):
    """Non-root doctor does not false-fail when a root-owned EnvironmentFile is unreadable."""
    if os.geteuid() == 0:
        pytest.skip("PermissionError test requires non-root user")

    import hermes_cli.app_clone_doctor as doctor_mod

    monkeypatch.setattr(doctor_mod, "_USERNS_RESTRICT_SYSCTL", tmp_path / "no-such-sysctl")
    deploy_rea = tmp_path / "deploy_rea"
    deploy_rea.mkdir()
    (deploy_rea / "package.json").write_text(
        json.dumps({"dependencies": {"rea-agents": "7.2.0"}}), encoding="utf-8"
    )
    lock_bytes = b'{"name":"aquarium-rea-runtime","lockfileVersion":3}\n'
    (deploy_rea / "package-lock.json").write_bytes(lock_bytes)
    lock_sha = hashlib.sha256(lock_bytes).hexdigest()
    (deploy_rea / "node.json").write_text(json.dumps({"version": "22.24.0", "sha256": {}}), encoding="utf-8")

    prefix = tmp_path / "rea_prefix"
    rea_bin = prefix / "node_modules" / ".bin" / "rea"
    rea_bin.parent.mkdir(parents=True)
    rea_bin.write_text("#!/bin/sh\necho 7.2.0\n", encoding="utf-8")
    rea_bin.chmod(0o755)
    pkg_dir = prefix / "node_modules" / "rea-agents"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.json").write_text(json.dumps({"version": "7.2.0"}), encoding="utf-8")
    (prefix / ".rea-lock-sha256").write_text(lock_sha + "\n", encoding="utf-8")

    node_prefix = tmp_path / "node"
    fake_node = node_prefix / "bin" / "node"
    fake_node.parent.mkdir(parents=True)
    fake_node.write_text("#!/bin/sh\necho v22.24.0\n", encoding="utf-8")
    fake_node.chmod(0o755)

    browsers = tmp_path / "browsers"
    fake_chrome = browsers / "chromium-1234" / "chrome-linux" / "chrome"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_chrome.chmod(0o755)

    priv_home = tmp_path / "private-home"
    (priv_home / "clones").mkdir(parents=True)
    secret_env = tmp_path / "secret.env"
    secret_env.write_text(f"HERMES_HOME={priv_home}\n", encoding="utf-8")
    secret_env.chmod(0o000)

    systemd_dir = tmp_path / "systemd"
    systemd_dir.mkdir(mode=0o755)
    unit = systemd_dir / "hermes-gateway.service"
    unit.write_text(f"[Service]\nEnvironmentFile=-{secret_env}\n", encoding="utf-8")
    unit.chmod(0o644)

    cfg = {
        "apps": {
            "clone": {
                "enabled": True,
                "rea_prefix": str(prefix),
                "node_prefix": str(node_prefix),
                "browsers_path": str(browsers),
            }
        }
    }
    uids = {os.getuid()}

    try:
        monkeypatch.setenv("HERMES_HOME", str(priv_home))
        report = check_rea_runtime(
            cfg,
            deploy_rea_dir=deploy_rea,
            systemd_dir=systemd_dir,
            helper_path=_REPO_ROOT / "deploy" / "aquarium-capture-run",
            trusted_uids=uids,
        )
        assert report["ok"] is True
        assert report["checks"]["capture_sandbox"]["clones_root_allowed"] is None
        assert "unreadable" in (report["checks"]["capture_sandbox"]["clones_root_error"] or "").lower()
        assert not any(p["kind"] == "clones_root_not_allowed" for p in report["problems"])

        # A symlinked HERMES_HOME must STILL be reported as a definite rejection, even with
        # an unrelated unreadable EnvironmentFile present.
        sym_home = tmp_path / "symlinked-home"
        sym_home.symlink_to(priv_home)
        monkeypatch.setenv("HERMES_HOME", str(sym_home))
        sym_report = check_rea_runtime(
            cfg,
            deploy_rea_dir=deploy_rea,
            systemd_dir=systemd_dir,
            helper_path=_REPO_ROOT / "deploy" / "aquarium-capture-run",
            trusted_uids=uids,
        )
        assert sym_report["ok"] is False
        assert sym_report["checks"]["capture_sandbox"]["clones_root_allowed"] is False
        assert any(p["kind"] == "clones_root_not_allowed" for p in sym_report["problems"])
    finally:
        secret_env.chmod(0o600)


def test_capture_staging_is_not_on_noexec_run(monkeypatch, tmp_path: Path):
    """The Chromium DNS wrapper is executed from the staging dir, so it must avoid noexec /run."""
    mod = _load_capture_run()
    assert not str(mod.RUNTIME_STAGING_BASE).startswith("/run")

    class _Vfs:
        def __init__(self, flag):
            self.f_flag = flag

    monkeypatch.setattr(mod.os, "statvfs", lambda _p: _Vfs(os.ST_NOEXEC))
    assert mod.staging_allows_exec(tmp_path) is False
    monkeypatch.setattr(mod.os, "statvfs", lambda _p: _Vfs(0))
    assert mod.staging_allows_exec(tmp_path) is True


def test_doctor_flags_chromium_sandbox_blocked_by_apparmor(tmp_path: Path, monkeypatch):
    import hermes_cli.app_clone_doctor as doctor_mod

    sysctl = tmp_path / "apparmor_restrict_unprivileged_userns"
    profile = tmp_path / "aquarium-chromium"
    monkeypatch.setattr(doctor_mod, "_USERNS_RESTRICT_SYSCTL", sysctl)
    monkeypatch.setattr(doctor_mod, "_CHROMIUM_APPARMOR_PROFILE", profile)

    sysctl.write_text("0\n", encoding="utf-8")
    assert doctor_mod.chromium_userns_blocked() is False
    sysctl.write_text("1\n", encoding="utf-8")
    assert doctor_mod.chromium_userns_blocked() is True
    profile.write_text("profile\n", encoding="utf-8")
    assert doctor_mod.chromium_userns_blocked() is False


def test_chromium_apparmor_profile_covers_shared_browsers():
    text = (_REPO_ROOT / "deploy" / "apparmor" / "aquarium-chromium").read_text(encoding="utf-8")
    assert "userns," in text
    assert "/opt/aquarium/browsers/{chromium-*/chrome-linux*/chrome," in text


def test_resolve_allowed_clones_root_skips_unreadable_trusted_home(tmp_path: Path):
    if os.geteuid() == 0:
        pytest.skip("PermissionError test requires non-root user")
    from hermes_cli.app_clone_doctor import _load_capture_helper_module

    mod = _load_capture_helper_module(_REPO_ROOT / "deploy" / "aquarium-capture-run")
    assert mod is not None

    locked_parent = tmp_path / "locked-user-home"
    locked_parent.mkdir(mode=0o755)
    unreadable_home = locked_parent / ".hermes"
    unreadable_home.mkdir(mode=0o755)
    valid_home = tmp_path / "valid-home"
    valid_clones = valid_home / "clones"
    valid_clones.mkdir(parents=True)
    untrusted_clones = tmp_path / "other" / "clones"
    untrusted_clones.mkdir(parents=True)

    locked_parent.chmod(0o000)
    try:
        resolved = mod.resolve_allowed_clones_root(
            str(valid_clones),
            systemd_dir=tmp_path / "empty-systemd",
            extra_trusted_homes=(unreadable_home, valid_home),
        )
        assert resolved == valid_clones.resolve()

        with pytest.raises(ValueError, match="untrusted clones_root"):
            mod.resolve_allowed_clones_root(
                str(untrusted_clones),
                systemd_dir=tmp_path / "empty-systemd",
                extra_trusted_homes=(unreadable_home,),
            )
    finally:
        locked_parent.chmod(0o755)
