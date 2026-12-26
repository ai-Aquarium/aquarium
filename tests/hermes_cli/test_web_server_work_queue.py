"""Tests for the 4 box-wide work queue REST routes in hermes_cli.web_server."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from hermes_cli import web_server as ws
from hermes_cli import work_queue as wq

OWNER = SimpleNamespace(user_id="root", display="Leo Lau", role="owner", is_owner=True)
ADMIN = SimpleNamespace(user_id="ann", display="Ann Admin", role="admin", is_owner=False)
MEMBER = SimpleNamespace(user_id="mia", display="Mia Member", role="member", is_owner=False)
VIEWER = SimpleNamespace(user_id="tom", display="Tom Viewer", role="viewer", is_owner=False)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(ws.app.state, "auth_required", False, raising=False)
    monkeypatch.setattr(ws.app.state, "bound_host", None, raising=False)
    with wq._CONFIG_CACHE_LOCK:
        wq._CONFIG_CACHE.clear()
    with wq._INITIALIZED_DBS_LOCK:
        wq._INITIALIZED_DBS.clear()
    tc = TestClient(ws.app)
    tc.headers[ws._SESSION_HEADER_NAME] = ws._SESSION_TOKEN
    return tc, tmp_path


def _as_principal(monkeypatch: pytest.MonkeyPatch, principal):
    monkeypatch.setattr(ws, "_comms_session_subject", lambda _req: principal.user_id)

    async def _resolve(_req):
        return principal

    monkeypatch.setattr(ws, "_comms_resolve_principal", _resolve)


def _seed_running_and_waiting(tmp_path: Path) -> tuple[str, str]:
    with wq.acquire(
        wq.WorkSpec(
            kind="chat",
            profile="default",
            title="init",
            ref={"type": "chat", "session_id": "s0"},
        )
    ):
        pass
    db = wq.queue_db_path()
    now = time.time()
    pid = os.getpid()
    pid_start = wq._process_start_time(pid)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO work_units "
        "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
        " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
        " resume_boost, cancelled_by) VALUES "
        "('run-1', 'running', 'chat', 1, 'default', 'root', 'owner', 1, NULL, 'Owner chat', '{\"type\":\"chat\",\"session_id\":\"s1\"}', ?, ?, NULL, ?, ?, ?, 0, NULL), "
        "('wait-1', 'waiting', 'card', 0, 'sales', 'mia', 'member', 3, NULL, 'Sales card', '{\"type\":\"card\",\"project_id\":\"p1\",\"card_id\":\"c1\"}', ?, NULL, NULL, ?, ?, ?, 0, NULL), "
        "('wait-sys', 'waiting', 'system', 0, 'default', NULL, NULL, 5, NULL, 'Curator run', '{\"type\":\"system\",\"name\":\"curator\"}', ?, NULL, NULL, ?, ?, ?, 0, NULL)",
        (now - 60, now - 55, pid, pid_start, now, now - 420, pid, pid_start, now, now - 10, pid, pid_start, now),
    )
    conn.commit()
    conn.close()
    return "run-1", "wait-1"


def _read_audit_events(tmp_path: Path) -> list[dict]:
    path = tmp_path / "logs" / "dashboard-auth.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("principal", [MEMBER, VIEWER])
def test_work_queue_routes_forbid_non_admins(client, monkeypatch: pytest.MonkeyPatch, principal) -> None:
    tc, _ = client
    _as_principal(monkeypatch, principal)

    read_resp = tc.get("/api/work-queue")
    assert read_resp.status_code == 200
    assert read_resp.json()["read_only"] is True
    assert tc.post("/api/work-queue/wait-1/priority", json={"priority": 2}).status_code == 403
    assert tc.post("/api/work-queue/wait-1/cancel").status_code == 403
    assert tc.put("/api/work-queue/settings", json={"max_running": 6}).status_code == 403


def test_get_work_queue_resolves_user_display_names(client, monkeypatch: pytest.MonkeyPatch) -> None:
    tc, tmp_path = client
    _as_principal(monkeypatch, ADMIN)
    _seed_running_and_waiting(tmp_path)

    async def _fake_names(_units):
        return {"root": "Leo Lau", "mia": "Mia Member"}

    monkeypatch.setattr(ws, "_work_queue_user_names", _fake_names)

    resp = tc.get("/api/work-queue")
    assert resp.status_code == 200
    body = resp.json()
    assert body["enabled"] is True
    assert body["capacity"] == 4
    assert body["aging_minutes"] == 5
    assert body["role_priority"] == {"owner": 1, "admin": 2, "member": 3, "viewer": 4}
    assert body["system_priority"] == 5
    assert body["counts"]["running"] == 1
    assert body["counts"]["waiting"] == 2
    assert body["counts"]["longest_wait_s"] >= 419
    assert body["running"][0]["user"] == {"id": "root", "name": "Leo Lau"}
    assert body["running"][0]["ref"] == {"type": "chat", "session_id": "s1"}

    waiting = {u["id"]: u for u in body["waiting"]}
    assert waiting["wait-1"]["user"] == {"id": "mia", "name": "Mia Member"}
    assert waiting["wait-1"]["effective_priority"] == 2  # priority 3 aged 1 level after 7 min
    assert waiting["wait-1"]["aged_levels"] == 1
    assert waiting["wait-sys"]["user"] is None
    assert waiting["wait-sys"]["role"] is None


def test_priority_and_cancel_routes_status_codes_and_audit(client, monkeypatch: pytest.MonkeyPatch) -> None:
    tc, tmp_path = client
    _as_principal(monkeypatch, OWNER)
    run_id, wait_id = _seed_running_and_waiting(tmp_path)

    # 422 on bad priority values
    for bad in ({}, {"priority": 0}, {"priority": 6}, {"priority": True}, {"priority": "high"}):
        assert tc.post(f"/api/work-queue/{wait_id}/priority", json=bad).status_code == 422

    # 404 on unknown id
    assert tc.post("/api/work-queue/nope/priority", json={"priority": 1}).status_code == 404
    assert tc.post("/api/work-queue/nope/cancel").status_code == 404

    # 409 {"error": "not_waiting"} on running unit
    r_run = tc.post(f"/api/work-queue/{run_id}/priority", json={"priority": 2})
    assert r_run.status_code == 409
    assert r_run.json() == {"error": "not_waiting"}

    c_run = tc.post(f"/api/work-queue/{run_id}/cancel")
    assert c_run.status_code == 409
    assert c_run.json() == {"error": "not_waiting"}

    # 200 on waiting unit priority change
    r_ok = tc.post(f"/api/work-queue/{wait_id}/priority", json={"priority": 1})
    assert r_ok.status_code == 200
    assert r_ok.json()["unit"]["priority"] == 1
    assert r_ok.json()["unit"]["priority_set_by"] == "root"

    # 200 on waiting unit cancel
    c_ok = tc.post(f"/api/work-queue/{wait_id}/cancel")
    assert c_ok.status_code == 200
    assert c_ok.json()["unit"]["state"] == "cancelled"
    assert c_ok.json()["unit"]["cancelled_by"] == "root"

    # Second cancel -> 409 not_waiting
    c_again = tc.post(f"/api/work-queue/{wait_id}/cancel")
    assert c_again.status_code == 409
    assert c_again.json() == {"error": "not_waiting"}

    events = _read_audit_events(tmp_path)
    event_names = [e["event"] for e in events]
    assert "work_queue_priority_changed" in event_names
    assert "work_queue_cancelled" in event_names


def test_settings_route_validation_persistence_and_audit(client, monkeypatch: pytest.MonkeyPatch) -> None:
    tc, tmp_path = client
    _as_principal(monkeypatch, ADMIN)

    # Bad values -> 422
    for bad in (
        {"max_running": 0},
        {"max_running": 21},
        {"max_running": True},
        {"aging_minutes": 0},
        {"aging_minutes": 61},
        {"system_priority": 6},
        {"role_priority": {"boss": 1}},
        {"role_priority": {"owner": 9}},
        {"unknown_key": 1},
    ):
        assert tc.put("/api/work-queue/settings", json=bad).status_code == 422

    # Valid partial update -> 200 + persisted + audited
    resp = tc.put(
        "/api/work-queue/settings",
        json={
            "max_running": 6,
            "aging_minutes": 10,
            "role_priority": {"member": 2},
            "system_priority": 4,
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {
        "enabled": True,
        "capacity": 6,
        "aging_minutes": 10,
        "role_priority": {"owner": 1, "admin": 2, "member": 2, "viewer": 4},
        "system_priority": 4,
        "resources": {
            "model": {"max_running": 6},
            "app-build": {"max_running": 1},
            "web-capture": {"max_running": 1},
        },
    }

    raw = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert raw["work_queue"]["max_running"] == 6
    assert raw["work_queue"]["aging_minutes"] == 10
    assert raw["work_queue"]["system_priority"] == 4

    events = _read_audit_events(tmp_path)
    settings_events = [e for e in events if e["event"] == "work_queue_settings_updated"]
    assert len(settings_events) == 1
    assert settings_events[0]["actor"] == "ann"
    assert settings_events[0]["max_running"] == 6
