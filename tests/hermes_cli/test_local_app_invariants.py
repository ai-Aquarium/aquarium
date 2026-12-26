"""Platform invariants for every local app (FG-33 / P60 follow-up).

Covers:
1. Universal listing: ``GET /api/tools`` returns every app visible to the caller
   in either ``dev`` or ``prod`` registry with derived paths and ``state``
   (``preview`` / ``live`` / ``asleep``), C2-scoped per mode, regardless of
   agent-home's datastore mode.
2. System-derived paths + loopback refusal everywhere a delivery or link is
   recorded.
3. Automatic origin link for project-made apps (``HERMES_KANBAN_TASK``) and
   chat-made apps (``origin_session_id``).
4. One deduped Needs You review item on first successful dev build, resolved
   on promotion.
5. Human-open gate: accepting a project output that delivers a dev preview is
   refused until a person opens the preview (``POST /api/tools/{name}/opened``).
6. ``hermes tool doctor`` detection of invariant violations (origin, loopback,
   unreachable address, missing review item).
7. Real temp ``HERMES_HOME`` + real Postgres end-to-end project-step flow.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import app_runtime as rt
from hermes_cli import kanban_db, needs_you, projects_api, projects_db, projects_outputs_api
from hermes_cli import projects_links_apps as app_links
from hermes_cli import tool_cmd, tools_api
from hermes_cli.app_store import AppStore
from hermes_cli.datastore import get_store
from hermes_cli.human_comms import NOTIFICATIONS_TABLE, NotificationStore
from hermes_cli.access import Principal
from hermes_cli.tools_registry import ToolRegistry, promote_tool
from tests.hermes_cli.test_fg33_local_e2e import (
    FakeBox,
    _config,
    _fake_scaffold,
    _reset,
    postgres_dsn,  # noqa: F401 - pytest fixture
)

_OWNER = Principal(user_id="root", display="Root", role="owner")
_ALICE = Principal(user_id="alice", display="Alice", role="member")
_BOB = Principal(user_id="bob", display="Bob", role="member")
_VIEWER = Principal(user_id="eve", display="Eve", role="viewer")


def _patch_store(monkeypatch, cfg: dict) -> None:
    real_get_store = get_store

    def _get(kind: str, mode: str, *, config=None, **_kw):
        return real_get_store(kind, mode, config=config or cfg)

    monkeypatch.setattr("hermes_cli.datastore.get_store", _get)


def _make_client(monkeypatch, principal_box: list[Principal]) -> TestClient:
    app = FastAPI()
    app.include_router(tools_api.router)
    app.include_router(projects_api.router)

    async def _who(_request):
        return principal_box[0]

    async def _human(_request, _act="this action"):
        return principal_box[0].user_id

    monkeypatch.setattr(tools_api, "_principal", _who)
    monkeypatch.setattr(projects_api, "_principal_read", _who)
    monkeypatch.setattr(projects_api, "_principal_write", _who)
    monkeypatch.setattr(projects_api, "_require_human", _human)
    return TestClient(app)


def _create_project(conn, *, name: str, owner_user_id: str) -> projects_db.Project:
    pid = projects_db.create_project(conn, name=name, owner_user_id=owner_user_id)
    proj = projects_db.get_project(conn, pid)
    assert proj is not None
    return proj


# -- 1. Loopback refusal everywhere -----------------------------------------


def test_loopback_refusal_everywhere(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    bad_refs = [
        "http://127.0.0.1:4500/apps-dev/project-dashboard",
        "http://localhost:3000/apps-dev/demo/",
        "http://[::1]:4500/",
        "http://0.0.0.0:8080/apps-dev/demo",
        "http://127.0.1.1:4321/",
    ]
    for ref in bad_refs:
        with pytest.raises(ValueError, match=r"/apps-dev/"):
            app_links.reject_loopback_ref(ref)

    with projects_db.connect_closing() as conn:
        proj = _create_project(conn, name="P60", owner_user_id="alice")
        oid = projects_db.add_project_output(
            conn, project_id=proj.id, title="running app v1", kind="code",
        )
        for ref in bad_refs:
            with pytest.raises(ValueError, match="Loopback URL"):
                projects_db.record_output_delivery(
                    conn, output_id=oid, link_kind="url", link_ref=ref,
                )
            with pytest.raises(ValueError, match="Loopback URL"):
                projects_db.add_project_link(
                    conn,
                    project_id=proj.id,
                    kind="url",
                    profile="default",
                    ref=ref,
                )
            with pytest.raises(ValueError, match="Loopback URL"):
                projects_outputs_api.retain_delivery(
                    proj, "url", ref,
                )

        # Real relative paths and public HTTPS URLs succeed.
        did = projects_db.record_output_delivery(
            conn, output_id=oid, link_kind="url", link_ref="/apps-dev/project-dashboard/",
        )
        assert did
        assert projects_db.add_project_link(
            conn,
            project_id=proj.id,
            kind="url",
            profile="default",
            ref="https://example.com/docs",
        )


# -- 2. Universal /api/tools listing + C2 scoping ---------------------------


@pytest.mark.asyncio
async def test_tools_api_lists_dev_previews_in_prod_mode_c2_scoped(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    prod = ToolRegistry(get_store("supabase-app", "prod", config=cfg))
    await dev.initialize()
    await prod.initialize()
    dev_app_store = AppStore(dev.store)
    prod_app_store = AppStore(prod.store)
    await dev_app_store.initialize()
    await prod_app_store.initialize()

    priv = await dev.create(
        _ALICE, "alice-priv", "in_house", visibility="private", hosting="local",
        web_url="/apps-dev/alice-priv/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_app_store.set_runtime(priv.id, runtime="local", runtime_state="running")

    shared = await dev.create(
        _ALICE, "team-dash", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/team-dash/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_app_store.set_runtime(shared.id, runtime="local", runtime_state="running")

    sleepy = await dev.create(
        _ALICE, "sleepy-app", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/sleepy-app/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_app_store.set_runtime(sleepy.id, runtime="local", runtime_state="idle_stopped")

    live_dev = await dev.create(
        _ALICE, "live-app", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/live-app/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_app_store.set_runtime(live_dev.id, runtime="local", runtime_state="idle_stopped")
    live_prod = await prod.create(
        _ALICE, "live-app", "in_house", visibility="shared", hosting="local",
        web_url="/apps/live-app/", build_state="ready", origin_session_id="ses_1",
    )
    await prod_app_store.set_runtime(live_prod.id, runtime="local", runtime_state="running")

    who_box = [_ALICE]
    client = _make_client(monkeypatch, who_box)

    # Prod-mode box still lists Alice's dev-only apps with preview_only + state.
    res = client.get("/api/tools?mode=prod")
    assert res.status_code == 200
    by_name = {t["name"]: t for t in res.json()["tools"]}
    assert set(by_name) == {"alice-priv", "team-dash", "sleepy-app", "live-app"}
    assert by_name["alice-priv"]["preview_only"] is True
    assert by_name["alice-priv"]["mode"] == "dev"
    assert by_name["alice-priv"]["preview_path"] == "/apps-dev/alice-priv/"
    assert by_name["alice-priv"]["live_path"] is None
    assert by_name["alice-priv"]["state"] == "preview"
    assert by_name["sleepy-app"]["state"] == "asleep"
    assert by_name["live-app"]["preview_only"] is False
    assert by_name["live-app"]["state"] == "live"
    assert by_name["live-app"]["live_path"] == "/apps/live-app/"

    # Bob and Viewer do NOT see Alice's private dev-only app (C2 enforced).
    for other in (_BOB, _VIEWER):
        who_box[0] = other
        res_other = client.get("/api/tools?mode=prod")
        assert res_other.status_code == 200
        names = {t["name"] for t in res_other.json()["tools"]}
        assert "alice-priv" not in names
        assert {"team-dash", "sleepy-app", "live-app"} <= names


# -- 3. Project detail linked_apps + C2 scoping -----------------------------


@pytest.mark.asyncio
async def test_project_detail_linked_apps_and_c2_scoping(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    await dev.initialize()
    dev_store = AppStore(dev.store)
    await dev_store.initialize()

    with projects_db.connect_closing() as conn:
        proj = _create_project(conn, name="App Project", owner_user_id="alice")
        projects_db.add_project_member(conn, project_id=proj.id, user_id="bob", role="member")

    priv = await dev.create(
        _ALICE, "secret-dash", "in_house", visibility="private", hosting="local",
        display_name="Secret Dash", web_url="/apps-dev/secret-dash/",
        project_slug=proj.slug, build_state="ready",
    )
    shared = await dev.create(
        _ALICE, "shared-dash", "in_house", visibility="shared", hosting="local",
        display_name="Shared Dash", web_url="/apps-dev/shared-dash/",
        project_slug=proj.slug, build_state="ready",
    )
    await dev_store.set_runtime(priv.id, runtime="local", runtime_state="running")
    await dev_store.set_runtime(shared.id, runtime="local", runtime_state="running")

    with projects_db.connect_closing() as conn:
        app_links.link_app(conn, proj.slug, priv, _ALICE)
        app_links.link_app(conn, proj.slug, shared, _ALICE)

    who_box = [_ALICE]
    client = _make_client(monkeypatch, who_box)

    alice_detail = client.get(f"/api/registry/projects/{proj.slug}")
    assert alice_detail.status_code == 200
    alice_apps = {a["name"]: a for a in alice_detail.json()["linked_apps"]}
    assert set(alice_apps) == {"secret-dash", "shared-dash"}
    assert alice_apps["secret-dash"]["preview_path"] == "/apps-dev/secret-dash/"
    assert alice_apps["secret-dash"]["live_path"] is None
    assert alice_apps["secret-dash"]["state"] == "preview"
    assert alice_apps["secret-dash"]["can_promote"] is True

    # Bob is a project member, so he can read the project, but C2 hides Alice's
    # private app and denies can_promote on Alice's shared app.
    who_box[0] = _BOB
    bob_detail = client.get(f"/api/registry/projects/{proj.slug}")
    assert bob_detail.status_code == 200
    bob_apps = {a["name"]: a for a in bob_detail.json()["linked_apps"]}
    assert set(bob_apps) == {"shared-dash"}
    assert bob_apps["shared-dash"]["can_promote"] is False


# -- 4. Doctor invariant detection ------------------------------------------


@pytest.mark.asyncio
async def test_doctor_detects_invariant_violations(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    prod = ToolRegistry(get_store("supabase-app", "prod", config=cfg))
    await dev.initialize()
    await prod.initialize()
    await NotificationStore(prod.store).initialize()
    dev_store = AppStore(dev.store)
    await dev_store.initialize()

    # App 1: missing origin + loopback web_url + built with no review item.
    bad = await dev.create(
        _ALICE, "bad-app", "in_house", visibility="shared", hosting="local",
        web_url="http://127.0.0.1:4501", build_state="ready", release_sha="deadbeef",
    )
    await dev_store.upsert_database(bad.id, "dev", "app_bad_app_dev", status="ready")

    # App 2: wrong path (unreachable_address).
    wrong = await dev.create(
        _ALICE, "wrong-path", "in_house", visibility="shared", hosting="local",
        web_url="/wrong/place", origin_session_id="ses_2",
    )
    await dev_store.upsert_database(wrong.id, "dev", "app_wrong_path_dev", status="ready")

    # Legacy loopback delivery injected directly into SQLite (bypassing new guard).
    with projects_db.connect_closing() as conn:
        proj = _create_project(conn, name="Legacy", owner_user_id="alice")
        oid = projects_db.add_project_output(conn, project_id=proj.id, title="app", kind="code")
        conn.execute(
            "INSERT INTO project_output_deliveries "
            "(id, output_id, link_kind, link_ref, delivered_at) "
            "VALUES ('d_legacy', ?, 'url', 'http://127.0.0.1:4500/apps-dev/bad-app', 1)",
            (oid,),
        )
        conn.commit()

    box = FakeBox(postgres_dsn)
    box.instances = [{"slug": "bad-app", "mode": "dev", "active": True}]
    runtime = rt.AppRuntime(rt.HelperClient(box), config=cfg, secrets_dir=tmp_path / "secrets")
    report = await runtime.doctor({"dev": dev, "prod": prod}, _OWNER)
    assert report["ok"] is False
    kinds = {(p["kind"], p.get("tool") or p.get("delivery_id")) for p in report["problems"]}
    assert ("missing_origin", "bad-app") in kinds
    assert ("loopback_web_url", "bad-app") in kinds
    assert ("missing_review_item", "bad-app") in kinds
    assert ("unreachable_address", "wrong-path") in kinds
    assert ("loopback_delivery", "d_legacy") in kinds


# -- 5. End-to-end project-step app flow ------------------------------------


@pytest.mark.asyncio
async def test_e2e_project_step_app_invariants(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    box = FakeBox(postgres_dsn)
    monkeypatch.setattr(rt, "_default_runner", box)
    import hermes_cli.tool_scaffold as tool_scaffold
    monkeypatch.setattr(tool_scaffold, "scaffold_in_house_tool", _fake_scaffold)

    # Set up a real project, required output, run, and kanban card.
    with projects_db.connect_closing() as pconn:
        project = _create_project(pconn, name="Project Dashboard", owner_user_id="alice")
        out_id = projects_db.add_project_output(
            pconn, project_id=project.id, title="running app v1", kind="code", required=True,
        )
        run = projects_db.open_project_run(
            pconn, project_id=project.id, profile="default", trigger="manual"
        )
        with kanban_db.connect_closing(board=project.board_slug or None) as bconn:
            task_id = kanban_db.create_task(
                bconn,
                title="Create the app",
                project_id=project.id,
            )
        pconn.execute(
            "INSERT INTO project_run_cards (run_id, task_id, step_key) VALUES (?, ?, 'create-app')",
            (run["id"], task_id),
        )
        pconn.commit()

    monkeypatch.setenv("HERMES_KANBAN_TASK", task_id)
    if project.board_slug:
        monkeypatch.setenv("HERMES_KANBAN_BOARD", project.board_slug)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    prod = ToolRegistry(get_store("supabase-app", "prod", config=cfg))
    prod_store = get_store("supabase-app", "prod", config=cfg)
    await dev.initialize()
    await prod.initialize()

    # Step 1: `hermes tool new` inside the project step card.
    args = SimpleNamespace(
        name="project-dashboard", template="nextjs-supabase", hosting="local",
        provider=None, shared=False, root=str(tmp_path / "tools"),
    )
    await tool_cmd._cmd_new_app(args, _ALICE, dev, prod_store, "dev")
    tool = await dev.get("project-dashboard")
    assert tool is not None
    assert tool.web_url == "/apps-dev/project-dashboard/"
    assert tool.project_slug == project.slug

    # Verify auto-link recorded in project_links.
    with projects_db.connect_closing() as pconn:
        links = projects_db.get_project_links(pconn, project.id, kind="tool")
        assert [lnk["ref"] for lnk in links] == ["project-dashboard"]

    # Step 2: `hermes tool build` + auto-delivery + deduped Needs You review item.
    runtime = rt.AppRuntime(
        rt.HelperClient(box), config=cfg, secrets_dir=home / "auth" / "mcp-secrets",
    )
    built = await runtime.build(dev, _ALICE, "project-dashboard")
    assert built["path"] == "/apps-dev/project-dashboard"
    assert built["review_notification_id"] is not None
    built_tool = await dev.get("project-dashboard")
    delivered = await app_links.auto_link_app(
        built_tool, _ALICE, dev, deliver=True, mode="dev",
    )
    assert delivered is not None
    assert delivered["output_id"] == out_id  # Reused required output, no duplicate!
    assert delivered["url"] == "/apps-dev/project-dashboard/"

    # Idempotent delivery + deduped review item on rebuild.
    delivered_again = await app_links.auto_link_app(
        built_tool, _ALICE, dev, deliver=True, mode="dev",
    )
    assert delivered_again["duplicate"] is True
    await runtime.build(dev, _ALICE, "project-dashboard")

    with projects_db.connect_closing() as pconn:
        outputs = projects_db.get_project_outputs(pconn, project.id)
        assert len(outputs) == 1
        deliveries = projects_db.get_output_deliveries(pconn, output_id=out_id)
        assert len(deliveries) == 1
        assert deliveries[0]["link_ref"] == "/apps-dev/project-dashboard/"

    # Exactly ONE Needs You review item, linking /tools/project-dashboard?mode=dev.
    notif_store = NotificationStore(prod_store)
    pending = await notif_store.list_pending(_ALICE)
    review_notifs = [n for n in pending if n.dedupe_key == "app-review:project-dashboard"]
    assert len(review_notifs) == 1
    assert review_notifs[0].title == "Review your new app project-dashboard"
    ny_items = needs_you.notification_entries(review_notifs, user_id=_ALICE.user_id)
    assert ny_items[0]["href"] == "/tools/project-dashboard?mode=dev"
    assert ny_items[0]["source"] == "app_review"

    # Step 3: Listed in prod-mode /api/tools + project detail linked_apps.
    who_box = [_ALICE]
    client = _make_client(monkeypatch, who_box)
    listed = client.get("/api/tools?mode=prod")
    assert listed.status_code == 200
    app_row = next(t for t in listed.json()["tools"] if t["name"] == "project-dashboard")
    assert app_row["preview_only"] is True
    assert app_row["state"] == "preview"
    assert app_row["preview_path"] == "/apps-dev/project-dashboard/"
    assert app_row["live_path"] is None

    proj_detail = client.get(f"/api/registry/projects/{project.slug}")
    assert proj_detail.status_code == 200
    assert proj_detail.json()["linked_apps"][0]["name"] == "project-dashboard"
    assert proj_detail.json()["linked_apps"][0]["can_promote"] is True

    # Step 4: Output acceptance is REFUSED until a human opens the preview.
    refused = client.post(f"/api/registry/projects/{project.slug}/outputs/{out_id}/accept")
    assert refused.status_code == 409
    assert "/apps-dev/project-dashboard/" in refused.json()["detail"]

    # Record first human open (what /api/apps/auth calls on browser navigation).
    opened = client.post("/api/tools/project-dashboard/opened", json={"mode": "dev"})
    assert opened.status_code == 200
    assert opened.json()["preview_opened_at"] is not None

    # Now acceptance succeeds!
    accepted = client.post(f"/api/registry/projects/{project.slug}/outputs/{out_id}/accept")
    assert accepted.status_code == 200
    assert accepted.json()["accepted"] == out_id

    # Step 5: Promote -> prod web_url is /apps/<slug>/, review notification resolved,
    # listed as live, and doctor reports zero problems.
    await promote_tool(prod_store, "project-dashboard", actor="alice", approved=True, runtime=runtime)
    prod_tool = await prod.get("project-dashboard")
    assert prod_tool is not None and prod_tool.web_url == "/apps/project-dashboard/"

    conn = await prod_store.connect()
    try:
        notif_status = await conn.fetchval(
            f"SELECT status FROM {NOTIFICATIONS_TABLE} WHERE dedupe_key = $1",
            "app-review:project-dashboard",
        )
    finally:
        await conn.close()
    assert notif_status == "answered"

    listed_after = client.get("/api/tools?mode=prod")
    live_row = next(t for t in listed_after.json()["tools"] if t["name"] == "project-dashboard")
    assert live_row["preview_only"] is False
    assert live_row["state"] == "live"
    assert live_row["live_path"] == "/apps/project-dashboard/"

    box.instances = [
        {"slug": "project-dashboard", "mode": "dev", "active": True},
        {"slug": "project-dashboard", "mode": "prod", "active": True},
    ]
    report = await runtime.doctor({"dev": dev, "prod": prod}, _OWNER)
    assert report["ok"] is True and report["problems"] == []


# -- 6. Purged & archived lifecycle handling --------------------------------


@pytest.mark.asyncio
async def test_purged_and_archived_apps_in_list_tools_and_project_links(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    prod = ToolRegistry(get_store("supabase-app", "prod", config=cfg))
    await dev.initialize()
    await prod.initialize()
    await NotificationStore(prod.store).initialize()
    dev_store = AppStore(dev.store)
    prod_store = AppStore(prod.store)
    await dev_store.initialize()
    await prod_store.initialize()

    with projects_db.connect_closing() as conn:
        proj = _create_project(conn, name="Lifecycle Proj", owner_user_id="alice")

    # Purged dev-only app (real prod shape: build_state=ready, status=disabled, lifecycle=purged).
    purged = await dev.create(
        _ALICE, "aq-probe-1223", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/aq-probe-1223/", build_state="ready",
        project_slug=proj.slug,
    )
    await dev.set_enabled(_ALICE, "aq-probe-1223", False)
    await dev_store.set_runtime(
        purged.id, runtime="local", lifecycle_state="purged", runtime_state="stopped",
    )

    # Archived dev-only app (reversible suspension).
    archived_dev = await dev.create(
        _ALICE, "archived-dev", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/archived-dev/", build_state="ready",
        project_slug=proj.slug,
    )
    await dev.set_enabled(_ALICE, "archived-dev", False)
    await dev_store.set_runtime(
        archived_dev.id, runtime="local", lifecycle_state="archived", runtime_state="stopped",
    )

    # Archived prod app.
    archived_prod_dev = await dev.create(
        _ALICE, "archived-prod", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/archived-prod/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_store.set_runtime(
        archived_prod_dev.id, runtime="local", lifecycle_state="active", runtime_state="idle_stopped",
    )
    archived_prod = await prod.create(
        _ALICE, "archived-prod", "in_house", visibility="shared", hosting="local",
        web_url="/apps/archived-prod/", build_state="ready", origin_session_id="ses_1",
    )
    await prod.set_enabled(_ALICE, "archived-prod", False)
    await prod_store.set_runtime(
        archived_prod.id, runtime="local", lifecycle_state="archived", runtime_state="stopped",
    )

    # Active dev preview for control.
    active = await dev.create(
        _ALICE, "active-preview", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/active-preview/", build_state="ready", origin_session_id="ses_1",
    )
    await dev_store.set_runtime(
        active.id, runtime="local", lifecycle_state="active", runtime_state="running",
    )

    who_box = [_ALICE]
    client = _make_client(monkeypatch, who_box)

    for mode in ("prod", "dev"):
        res = client.get(f"/api/tools?mode={mode}&include=health")
        assert res.status_code == 200
        by_name = {t["name"]: t for t in res.json()["tools"]}
        assert "aq-probe-1223" not in by_name
        assert set(by_name) == {"archived-dev", "archived-prod", "active-preview"}
        assert by_name["archived-dev"]["state"] == "archived"
        assert by_name["archived-dev"]["lifecycle_state"] == "archived"
        assert by_name["archived-dev"]["preview_only"] is False
        assert by_name["archived-dev"]["health"]["state"] == "off"
        assert by_name["archived-prod"]["state"] == "archived"
        assert by_name["archived-prod"]["lifecycle_state"] == "archived"
        assert by_name["archived-prod"]["preview_only"] is False
        assert by_name["active-preview"]["state"] == "preview"
        assert by_name["active-preview"]["preview_only"] is True

    # _maybe_raise_review_notification never creates a review item for a purged or archived app,
    # while still raising one for an active dev preview.
    runtime = rt.AppRuntime(
        rt.HelperClient(FakeBox(postgres_dsn)), config=cfg, secrets_dir=tmp_path / "secrets",
    )
    assert await runtime._maybe_raise_review_notification(purged) is None
    assert await runtime._maybe_raise_review_notification(archived_dev) is None
    assert await runtime._maybe_raise_review_notification(active) is not None
    pending = await NotificationStore(prod.store).list_pending(_ALICE)
    assert all(n.dedupe_key != "app-review:aq-probe-1223" for n in pending)
    assert all(n.dedupe_key != "app-review:archived-dev" for n in pending)
    assert any(n.dedupe_key == "app-review:active-preview" for n in pending)

    # projects_links_apps never acts on purged apps.
    assert await app_links.auto_link_app(purged, _ALICE, dev, deliver=True, mode="dev") is None
    assert await app_links.mirror_project_slug(dev, _ALICE, "aq-probe-1223", proj.slug) is False
    with projects_db.connect_closing() as conn:
        with pytest.raises(app_links.LinkRefused, match="purged"):
            app_links.link_app(
                conn,
                proj.slug,
                {**purged.as_dict(), "lifecycle_state": "purged"},
                _ALICE,
            )
        with pytest.raises(app_links.LinkRefused, match="purged"):
            app_links.deliver_app(
                conn,
                proj.slug,
                {**purged.as_dict(), "lifecycle_state": "purged"},
                _ALICE,
                mode="dev",
            )
        # Even if a legacy link row exists, GET /api/registry/projects/{slug} excludes purged apps.
        projects_db.add_project_link(
            conn, project_id=proj.id, kind="tool", profile="default",
            ref="aq-probe-1223", label="Purged", added_by="alice",
        )
        app_links.link_app(conn, proj.slug, archived_dev, _ALICE)

    detail = client.get(f"/api/registry/projects/{proj.slug}")
    assert detail.status_code == 200
    linked_by_name = {a["name"]: a for a in detail.json()["linked_apps"]}
    assert "aq-probe-1223" not in linked_by_name
    assert linked_by_name["archived-dev"]["state"] == "archived"
    assert linked_by_name["archived-dev"]["can_promote"] is False


@pytest.mark.asyncio
async def test_doctor_excludes_purged_and_archived_apps_from_invariants(
    postgres_dsn: str, tmp_path: Path, monkeypatch,
) -> None:
    await _reset(postgres_dsn)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    cfg = _config(postgres_dsn)
    _patch_store(monkeypatch, cfg)

    dev = ToolRegistry(get_store("supabase-app", "dev", config=cfg))
    prod = ToolRegistry(get_store("supabase-app", "prod", config=cfg))
    await dev.initialize()
    await prod.initialize()
    await NotificationStore(prod.store).initialize()
    dev_store = AppStore(dev.store)
    await dev_store.initialize()

    # Purged app with every violation shape (no origin, loopback web_url, no db, no review item).
    purged = await dev.create(
        _ALICE, "aq-probe-1223", "in_house", visibility="shared", hosting="local",
        web_url="http://127.0.0.1:4500/apps-dev/aq-probe-1223",
        build_state="ready", release_sha="deadbeef",
    )
    await dev.set_enabled(_ALICE, "aq-probe-1223", False)
    await dev_store.set_runtime(
        purged.id, runtime="local", lifecycle_state="purged", runtime_state="stopped",
    )

    # Legacy loopback delivery & link pointing to the purged app.
    with projects_db.connect_closing() as conn:
        proj = _create_project(conn, name="Purged Legacy", owner_user_id="alice")
        oid = projects_db.add_project_output(conn, project_id=proj.id, title="app", kind="code")
        conn.execute(
            "INSERT INTO project_output_deliveries "
            "(id, output_id, link_kind, link_ref, delivered_at) "
            "VALUES ('d_purged', ?, 'url', 'http://127.0.0.1:4500/apps-dev/aq-probe-1223/', 1)",
            (oid,),
        )
        conn.execute(
            "INSERT INTO project_links (project_id, kind, profile, ref, label, added_by, added_at) "
            "VALUES (?, 'url', 'default', 'http://127.0.0.1:4500/apps-dev/aq-probe-1223', 'old', 'alice', 1)",
            (proj.id,),
        )
        conn.commit()

    # Archived dev-only app with valid origin/db/url, no live instance and no review item.
    archived = await dev.create(
        _ALICE, "archived-app", "in_house", visibility="shared", hosting="local",
        web_url="/apps-dev/archived-app/", build_state="ready", release_sha="cafebabe",
        origin_session_id="ses_1",
    )
    await dev.set_enabled(_ALICE, "archived-app", False)
    await dev_store.upsert_database(archived.id, "dev", "app_archived_app_dev", status="suspended")
    await dev_store.set_runtime(
        archived.id, runtime="local", lifecycle_state="archived", runtime_state="stopped",
    )

    box = FakeBox(postgres_dsn)
    box.instances = []
    runtime = rt.AppRuntime(rt.HelperClient(box), config=cfg, secrets_dir=tmp_path / "secrets")
    report = await runtime.doctor({"dev": dev, "prod": prod}, _OWNER)
    assert report["ok"] is True and report["problems"] == []
