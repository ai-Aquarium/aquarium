"""Tests for automatic clone-a-web-app project creation & linking on clone approval."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import app_clone_api, needs_you, project_templates, projects_db
from hermes_cli.app_clone_store import AppCloneStore, EvidenceStore


def _make_clone_app(monkeypatch, tmp_path: Path, *, approver_id: str = "leo_owner", approver_role: str = "owner"):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    store = AppCloneStore(db_path=tmp_path / "clones.db")
    ev = EvidenceStore(root=tmp_path / "clones") if "root" in EvidenceStore.__init__.__code__.co_varnames else EvidenceStore()
    monkeypatch.setattr(app_clone_api, "_get_store", lambda: store)
    monkeypatch.setattr(app_clone_api, "_get_evidence_store", lambda: ev)
    monkeypatch.setattr(app_clone_api, "_queue_info_for_clones", lambda: {})
    monkeypatch.setattr(app_clone_api, "_capture_sandbox_available", lambda: True)
    monkeypatch.setattr(
        app_clone_api,
        "get_clone_config",
        lambda: {"enabled": True, "allow_external_hosting": True},
    )

    async def _fake_principal(_req):
        return SimpleNamespace(user_id=approver_id, role=approver_role, is_owner=(approver_role == "owner"))

    async def _noop_expire(_cid: str):
        return None

    enqueued = []
    monkeypatch.setattr(app_clone_api, "_principal", _fake_principal)
    monkeypatch.setattr(app_clone_api, "_expire_clone_approval", _noop_expire)
    monkeypatch.setattr(
        app_clone_api,
        "_enqueue_capture_retry",
        lambda cid, **kw: enqueued.append((cid, kw)),
    )

    app = FastAPI()
    app.include_router(app_clone_api.router)
    return TestClient(app), store, enqueued


def _patch_requester_lookup(monkeypatch, *, principal=None, configured: bool = False, enrolled: set[str] | None = None):
    async def _fake_lookup(_uid: str):
        return principal, configured

    async def _fake_enrolled(_uid: str):
        return set(enrolled) if enrolled is not None else set()

    monkeypatch.setattr(app_clone_api, "_lookup_requester_principal", _fake_lookup)
    from hermes_cli import projects_api

    monkeypatch.setattr(projects_api, "_enrolled_profiles", _fake_enrolled)


def test_approve_clone_creates_linked_project_from_template(tmp_path: Path, monkeypatch):
    client, store, enqueued = _make_clone_app(monkeypatch, tmp_path, approver_id="leo_owner", approver_role="owner")
    member_principal = SimpleNamespace(user_id="may_member", role="member", is_owner=False, active=True)
    _patch_requester_lookup(monkeypatch, principal=member_principal, configured=True, enrolled={"default"})

    rec = store.create(
        requester="may_member",
        source_urls=["https://example.com/app"],
        allowed_origins=["https://example.com"],
        permission_statement="Internal migration of our example.com app.",
        target_hosting="local",
        metadata={"requester_role": "member", "pages_or_flows": "/dashboard, /settings"},
    )
    assert rec.project is None

    resp = client.post(f"/api/app-clones/{rec.id}/approve")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved"
    assert body["confirmed_by"] == "leo_owner"
    assert body["project"]
    assert len(enqueued) == 1

    # Exactly one project created, owned by requester (may_member), in planning, no runs started
    with projects_db.connect_closing() as conn:
        projects = projects_db.list_projects(conn)
        assert len(projects) == 1
        proj = projects[0]
        assert proj.slug == body["project"]
        assert proj.name == "Clone example.com"
        assert proj.owner_user_id == "may_member"
        assert proj.status == "planning"
        assert "https://example.com/app" in proj.goal
        assert "local" in proj.goal
        assert "example-com-clone" in (proj.description or "")

        runs = projects_db.list_project_runs(conn, proj.id)
        assert runs == []

        # Playbook steps updated with reuse / skip-done wording
        playbook = projects_db.get_playbook(conn, proj.id)
        assert playbook is not None
        by_key = {s["key"]: s for s in playbook["steps"]}
        assert "confirm-source" in by_key
        assert "clone_id" in by_key["confirm-source"]["body"]
        assert "reuse it" in by_key["confirm-source"]["body"].lower()
        assert "capture-and-analyze" in by_key
        assert "skip" in by_key["capture-and-analyze"]["body"].lower()
        assert "captured" in by_key["capture-and-analyze"]["body"]
        assert "analyzed" in by_key["capture-and-analyze"]["body"]

        # Directive guidance tells the project its clone_id
        directives = projects_db.list_project_directives(conn, proj.id)
        assert any(rec.id in d["body"] for d in directives)
        assert any("/dashboard, /settings" in d["body"] for d in directives)

    # Stored clone record is linked
    reloaded = store.get(rec.id)
    assert reloaded is not None
    assert reloaded.project == body["project"]


@pytest.mark.asyncio
async def test_approve_clone_idempotent_second_call_and_retry_no_duplicate(tmp_path: Path, monkeypatch):
    client, store, _enqueued = _make_clone_app(monkeypatch, tmp_path)
    _patch_requester_lookup(monkeypatch, principal=None, configured=False)

    rec = store.create(
        requester="may_member",
        source_urls=["https://pulseboard.example.com"],
        allowed_origins=["https://pulseboard.example.com"],
        permission_statement="Authorized copy.",
    )

    first = client.post(f"/api/app-clones/{rec.id}/approve")
    assert first.status_code == 200
    slug = first.json()["project"]
    assert slug

    # Second HTTP approve returns 409 and does not create a second project
    second = client.post(f"/api/app-clones/{rec.id}/approve")
    assert second.status_code == 409

    # Calling the helper directly again (retry) does not create a second project
    reloaded = store.get(rec.id)
    assert reloaded is not None
    after_retry = await app_clone_api._ensure_project_for_approved_clone(store, reloaded)
    assert after_retry.project == slug

    # set_project(..., only_if_unset=True) does not overwrite an existing project
    kept = store.set_project(rec.id, "other-slug", only_if_unset=True)
    assert kept.project == slug

    with projects_db.connect_closing() as conn:
        assert len(projects_db.list_projects(conn)) == 1


def test_approve_clone_with_existing_project_untouched(tmp_path: Path, monkeypatch):
    client, store, _enqueued = _make_clone_app(monkeypatch, tmp_path)
    _patch_requester_lookup(monkeypatch, principal=None, configured=False)

    rec = store.create(
        requester="may_member",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="Authorized copy inside existing project.",
        project="existing-project-slug",
    )

    resp = client.post(f"/api/app-clones/{rec.id}/approve")
    assert resp.status_code == 200
    assert resp.json()["project"] == "existing-project-slug"

    with projects_db.connect_closing() as conn:
        assert projects_db.list_projects(conn) == []


def test_approve_clone_project_creation_failure_keeps_approval(tmp_path: Path, monkeypatch):
    client, store, enqueued = _make_clone_app(monkeypatch, tmp_path)
    _patch_requester_lookup(monkeypatch, principal=None, configured=False)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated template failure")

    monkeypatch.setattr(project_templates, "use_template", _boom)

    rec = store.create(
        requester="may_member",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="Authorized copy.",
    )

    resp = client.post(f"/api/app-clones/{rec.id}/approve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["confirmed_by"] == "leo_owner"
    assert body["project"] is None
    assert "simulated template failure" in (body["error"] or "")
    assert "simulated template failure" in (body["metadata"].get("project_creation_error") or "")
    assert len(enqueued) == 1


def test_approve_clone_viewer_requester_blocked_by_permission_gate(tmp_path: Path, monkeypatch):
    client, store, _enqueued = _make_clone_app(monkeypatch, tmp_path)
    viewer_principal = SimpleNamespace(user_id="vic_viewer", role="viewer", is_owner=False, active=True)
    _patch_requester_lookup(monkeypatch, principal=viewer_principal, configured=True, enrolled={"default"})

    rec = store.create(
        requester="vic_viewer",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="Authorized copy requested by viewer.",
        metadata={"requester_role": "viewer"},
    )

    resp = client.post(f"/api/app-clones/{rec.id}/approve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["project"] is None
    assert "viewer" in (body["error"] or "").lower()
    assert "viewer" in (body["metadata"].get("project_creation_error") or "").lower()

    with projects_db.connect_closing() as conn:
        assert projects_db.list_projects(conn) == []


def test_needs_you_clone_approval_exposes_project_slug(tmp_path: Path):
    store = AppCloneStore(db_path=tmp_path / "clones.db")
    linked = store.create(
        requester="may",
        source_urls=["https://example.com"],
        allowed_origins=["https://example.com"],
        permission_statement="Permitted.",
        project="clone-example-com",
    )
    unlinked = store.create(
        requester="may",
        source_urls=["https://other.example.com"],
        allowed_origins=["https://other.example.com"],
        permission_statement="Permitted.",
    )
    owner = SimpleNamespace(user_id="leo", role="owner", is_owner=True)
    items = needs_you.pending_clone_approvals(owner, store=store, config={})
    by_id = {item["context"]["clone_id"]: item for item in items}
    assert by_id[linked.id]["context"]["project_slug"] == "clone-example-com"
    assert by_id[unlinked.id]["context"].get("project_slug") is None
