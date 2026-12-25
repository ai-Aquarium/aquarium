"""Tests for item-level internal app links, external app links, app_kind, and the picker API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import projects_api, projects_db, projects_links_apps, tools_api, web_server
from hermes_cli.access import Principal
from hermes_cli.needs_you import notification_entries
from hermes_cli.tools_registry import Tool, app_kind_for


def _principal(user_id: str, role: str = "member") -> Principal:
    return Principal(
        user_id=user_id,
        role=role,  # type: ignore[arg-type]
        display=user_id,
    )


def _fake_tool(
    name: str,
    *,
    hosting: Optional[str] = "local",
    kind: str = "in_house",
    display_name: Optional[str] = None,
    owner_user_id: str = "alice",
    visibility: str = "shared",
    public_url: Optional[str] = None,
) -> Tool:
    return Tool(
        id=f"tool-{name}",
        name=name,
        kind=kind,  # type: ignore[arg-type]
        stack="nextjs-node",
        owner_user_id=owner_user_id,
        visibility=visibility,
        mode="dev",
        status="enabled",
        mcp_endpoint_ref=None,
        web_url=None,
        config_json={},
        hosting=hosting,  # type: ignore[arg-type]
        display_name=display_name or name.replace("-", " ").title(),
        public_url=public_url,
    )


# ---------------------------------------------------------------------------
# Unit tests: app_kind, item refs, return-URL validation
# ---------------------------------------------------------------------------


def test_app_kind_in_tool_as_dict():
    assert app_kind_for("local") == "internal"
    assert app_kind_for("external") == "external"
    assert app_kind_for(None) is None

    local_tool = _fake_tool("project-dashboard", hosting="local", kind="in_house")
    ext_tool = _fake_tool("hairkiss-store", hosting="external", kind="external", public_url="https://apps.apple.com/hk/app/hairkiss")
    helper = _fake_tool("canva", hosting=None, kind="remote")

    assert local_tool.as_dict()["app_kind"] == "internal"
    assert ext_tool.as_dict()["app_kind"] == "external"
    assert helper.as_dict()["app_kind"] is None


def test_return_url_validation_accepts_same_origin_app_paths():
    assert (
        projects_links_apps.validate_picker_return_url("/apps-dev/project-dashboard/", "project-dashboard")
        == "/apps-dev/project-dashboard/"
    )
    assert (
        projects_links_apps.validate_picker_return_url("/apps/project-dashboard/items?tab=all#top", "project-dashboard")
        == "/apps/project-dashboard/items?tab=all#top"
    )
    assert (
        projects_links_apps.validate_picker_return_url("/apps/project-dashboard", "project-dashboard")
        == "/apps/project-dashboard"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "https://evil.example/apps-dev/project-dashboard/",
        "http://localhost:3000/apps-dev/project-dashboard/",
        "//evil.example/apps-dev/project-dashboard/",
        "/\\evil.example/apps-dev/project-dashboard/",
        "javascript:alert(1)",
        "/apps-dev/other-app/",
        "/apps/project-dashboard-extra/",
        "/apps-dev/project-dashboard/../../settings",
        "/projects/p60",
        "/apps-dev/project-dashboard/\r\nSet-Cookie: a=b",
    ],
)
def test_return_url_validation_rejects_open_redirects(bad_url: str):
    with pytest.raises(ValueError):
        projects_links_apps.validate_picker_return_url(bad_url, "project-dashboard")


def test_build_picker_return_url_appends_project_params():
    built = projects_links_apps.build_picker_return_url(
        "/apps-dev/project-dashboard/?view=grid#row-cedd",
        app_slug="project-dashboard",
        project_id="proj_123",
        project_slug="cedd",
        project_name="CEDD",
        project_url="/projects/cedd",
        item_id="cedd-1",
    )
    parts = urlsplit(built)
    assert parts.path == "/apps-dev/project-dashboard/"
    assert parts.fragment == "row-cedd"
    qs = parse_qs(parts.query)
    assert qs["view"] == ["grid"]
    assert qs["linked"] == ["1"]
    assert qs["linked_project_id"] == ["proj_123"]
    assert qs["linked_project_slug"] == ["cedd"]
    assert qs["linked_project_name"] == ["CEDD"]
    assert qs["linked_project_url"] == ["/projects/cedd"]
    assert qs["linked_item"] == ["cedd-1"]


def test_needs_you_app_review_includes_app_kind():
    @dataclass
    class _Notif:
        id: str = "n1"
        dedupe_key: str = "app-review:project-dashboard"
        title: str = "Review Project Dashboard"
        body: str = "Preview is ready"
        kind: str = "info"
        status: str = "pending"
        visibility: str = "private:alice"
        owner_user_id: str = "alice"
        reversible: bool = False
        created_at: float = 1700000000.0
        context: dict = None  # type: ignore[assignment]

        def __post_init__(self):
            if self.context is None:
                self.context = {}

    entries = notification_entries([_Notif()], "alice")
    assert len(entries) == 1
    assert entries[0]["context"]["app_kind"] == "internal"


# ---------------------------------------------------------------------------
# API / integration tests: picker, item links, external apps, permissions
# ---------------------------------------------------------------------------


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    db_path = tmp_path / "projects.db"
    monkeypatch.setenv("HERMES_PROJECTS_DB", str(db_path))
    monkeypatch.setattr(web_server.app.state, "auth_required", False, raising=False)
    monkeypatch.setattr(web_server.app.state, "bound_host", None, raising=False)

    alice = _principal("alice", role="member")
    bob = _principal("bob", role="member")
    viewer = _principal("carol", role="viewer")
    admin = _principal("owner", role="owner")

    current_principal: dict[str, Principal] = {"p": alice}

    async def _fake_resolve(request, allow_as=True):
        return current_principal["p"]

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _fake_resolve)

    async def _fake_enrolled(user_id: str) -> set[str]:
        return {"default"}

    monkeypatch.setattr(projects_api, "_enrolled_profiles", _fake_enrolled)

    # Mock ToolRegistry visibility across dev/prod
    registry_tools: list[Tool] = [
        _fake_tool("project-dashboard", hosting="local", owner_user_id="alice", visibility="shared"),
        _fake_tool("alice-private-app", hosting="local", owner_user_id="alice", visibility="private:alice"),
        _fake_tool("ext-portal", hosting="external", kind="external", owner_user_id="alice", visibility="shared", public_url="https://portal.example.com"),
    ]

    class _FakeStore:
        def connect(self):  # pragma: no cover - presence marker for hasattr(store, "connect")
            return None

    class _FakeToolRegistry:
        def __init__(self, store):
            self.store = store
            self.mode = "dev"

        async def initialize(self):
            return None

        async def list_for_principal(self, principal: Principal):
            out = []
            for t in registry_tools:
                if principal.is_owner or principal.role in ("owner", "admin"):
                    out.append(t)
                elif t.visibility == "shared" or t.owner_user_id == principal.user_id:
                    out.append(t)
            return out

    async def _fake_runtime_rows(reg, ids):
        return {}

    import hermes_cli.datastore as ds_mod
    import hermes_cli.tools_api as tools_api_mod
    import hermes_cli.tools_registry as tr_mod

    monkeypatch.setattr(ds_mod, "get_store", lambda name, mode: _FakeStore())
    monkeypatch.setattr(tr_mod, "ToolRegistry", _FakeToolRegistry)
    monkeypatch.setattr(tools_api_mod, "_runtime_rows", _fake_runtime_rows)

    # Seed projects
    with projects_db.connect_closing() as conn:
        p_alice = projects_db.create_full_project(
            conn,
            goal="Maintain HairKiss",
            description="HairKiss project",
            name="HairKiss",
            slug="hairkiss",
            owner_user_id="alice",
        )
        projects_db.add_project_member(conn, project_id=p_alice, user_id="alice", role="lead")
        projects_db.add_project_profile(conn, project_id=p_alice, profile="default", role="host")

        p_bob = projects_db.create_full_project(
            conn,
            goal="Maintain Bob's project",
            description="Private to Bob",
            name="Bob Project",
            slug="bob-project",
            owner_user_id="bob",
        )
        projects_db.add_project_member(conn, project_id=p_bob, user_id="bob", role="lead")
        projects_db.add_project_profile(conn, project_id=p_bob, profile="default", role="host")

        p_archived = projects_db.create_full_project(
            conn,
            goal="Old archived project",
            description="Archived",
            name="Archived Proj",
            slug="archived-proj",
            owner_user_id="alice",
        )
        projects_db.add_project_member(conn, project_id=p_archived, user_id="alice", role="lead")
        projects_db.archive_project(conn, p_archived)

    app = FastAPI()
    app.include_router(projects_api.router)
    app.include_router(tools_api.router)
    client = TestClient(app)
    return {
        "client": client,
        "set_user": lambda p: current_principal.__setitem__("p", p),
        "alice": alice,
        "bob": bob,
        "viewer": viewer,
        "admin": admin,
        "p_alice": p_alice,
        "p_bob": p_bob,
    }


def test_picker_options_permissions_and_filtering(api_env):
    client = api_env["client"]
    set_user = api_env["set_user"]

    # Alice sees only her editable non-archived project (HairKiss), not Bob's and not archived
    set_user(api_env["alice"])
    resp = client.get(
        "/api/registry/projects/app-link/options",
        params={
            "app": "project-dashboard",
            "item": "cedd",
            "name": "CEDD",
            "return": "/apps-dev/project-dashboard/",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["app"]["name"] == "project-dashboard"
    assert data["app"]["app_kind"] == "internal"
    assert data["can_create"] is True
    slugs = [p["slug"] for p in data["projects"]]
    assert slugs == ["hairkiss"]

    # Bob cannot open Alice's private app -> 403
    set_user(api_env["bob"])
    resp = client.get(
        "/api/registry/projects/app-link/options",
        params={
            "app": "alice-private-app",
            "item": "cedd",
            "name": "CEDD",
            "return": "/apps-dev/alice-private-app/",
        },
    )
    assert resp.status_code == 403

    # Viewer cannot create or link any project
    set_user(api_env["viewer"])
    resp = client.get(
        "/api/registry/projects/app-link/options",
        params={
            "app": "project-dashboard",
            "item": "cedd",
            "name": "CEDD",
            "return": "/apps-dev/project-dashboard/",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["can_create"] is False
    assert resp.json()["projects"] == []

    # Invalid return URL -> 400
    set_user(api_env["alice"])
    resp = client.get(
        "/api/registry/projects/app-link/options",
        params={
            "app": "project-dashboard",
            "item": "cedd",
            "name": "CEDD",
            "return": "https://evil.example/steal",
        },
    )
    assert resp.status_code == 400


def test_picker_link_existing_create_and_link_and_unlink(api_env):
    client = api_env["client"]
    set_user = api_env["set_user"]
    set_user(api_env["alice"])

    # 1. Link existing project (HairKiss) to dashboard item "hairkiss-item"
    r1 = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "project-dashboard",
            "item_id": "hairkiss-item",
            "item_name": "Hair Kiss",
            "project_slug": "hairkiss",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["ok"] is True
    assert b1["created"] is False
    assert b1["project"]["slug"] == "hairkiss"
    assert b1["link"]["app_kind"] == "internal"
    assert "linked_project_slug=hairkiss" in b1["return_url"]
    assert "linked_project_url=%2Fprojects%2Fhairkiss" in b1["return_url"]

    # Link a SECOND item of the same app to the SAME project (one project -> several items)
    r1b = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "project-dashboard",
            "item_id": "hairkiss-v2",
            "item_name": "Hair Kiss v2",
            "project_slug": "hairkiss",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r1b.status_code == 200

    # Also add an existing kind='tool' link on HairKiss to verify coexistence
    with projects_db.connect_closing() as conn:
        projects_db.add_project_link(
            conn,
            project_id=api_env["p_alice"],
            kind="tool",
            profile="default",
            ref="ext-portal",
            label="Ext Portal",
            added_by="alice",
        )

    # 2. Create & link a brand-new Project for "CEDD"
    r2 = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "create_and_link",
            "app": "project-dashboard",
            "item_id": "cedd",
            "item_name": "CEDD",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["ok"] is True
    assert b2["created"] is True
    assert b2["project"]["name"] == "CEDD"
    assert b2["project"]["goal"] == "Maintain and support CEDD"
    assert b2["project"]["status"] == "planning"
    assert "linked_project_slug=" in b2["return_url"]

    # Confirm no run was auto-started
    with projects_db.connect_closing() as conn:
        runs = conn.execute(
            "SELECT COUNT(*) FROM project_runs WHERE project_id = ?",
            (b2["project"]["id"],),
        ).fetchone()[0]
    assert runs == 0

    # 3. Record an External app on HairKiss
    r3 = client.post(
        "/api/registry/projects/hairkiss/external-apps",
        json={"name": "HairKiss — iOS App Store", "url": "https://apps.apple.com/hk/app/hairkiss"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["app_kind"] == "external"

    # Reject non-https external app URL
    r3_bad = client.post(
        "/api/registry/projects/hairkiss/external-apps",
        json={"name": "Insecure", "url": "http://example.com"},
    )
    assert r3_bad.status_code == 422

    # 4. GET /api/registry/projects/hairkiss includes tool, tool_item (x2), and external_app all with app_kind
    detail = client.get("/api/registry/projects/hairkiss")
    assert detail.status_code == 200, detail.text
    linked = detail.json()["linked_apps"]
    assert len(linked) == 4
    by_kind = {}
    for entry in linked:
        assert entry["app_kind"] in ("internal", "external")
        by_kind.setdefault(entry["link_kind"], []).append(entry)
    assert len(by_kind["tool"]) == 1
    assert by_kind["tool"][0]["app_kind"] == "external"
    assert len(by_kind["tool_item"]) == 2
    assert {e["item_id"] for e in by_kind["tool_item"]} == {"hairkiss-item", "hairkiss-v2"}
    assert all(e["app_kind"] == "internal" for e in by_kind["tool_item"])
    assert len(by_kind["external_app"]) == 1
    assert by_kind["external_app"][0]["app_kind"] == "external"
    assert by_kind["external_app"][0]["url"] == "https://apps.apple.com/hk/app/hairkiss"

    # 5. Unlink one item and unlink external app
    r_un = client.request(
        "DELETE",
        "/api/registry/projects/app-link",
        json={"project_slug": "hairkiss", "app": "project-dashboard", "item_id": "hairkiss-v2"},
    )
    assert r_un.status_code == 200
    assert r_un.json()["unlinked"] is True

    r_un_ext = client.request(
        "DELETE",
        "/api/registry/projects/hairkiss/external-apps",
        json={"url": "https://apps.apple.com/hk/app/hairkiss"},
    )
    assert r_un_ext.status_code == 200
    assert r_un_ext.json()["unlinked"] is True

    detail2 = client.get("/api/registry/projects/hairkiss").json()["linked_apps"]
    assert len(detail2) == 2


def test_picker_post_permission_checks(api_env):
    client = api_env["client"]
    set_user = api_env["set_user"]

    # Non-member (Alice) cannot link to Bob's project -> 403
    set_user(api_env["alice"])
    r_other = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "project-dashboard",
            "item_id": "cedd",
            "item_name": "CEDD",
            "project_slug": "bob-project",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r_other.status_code == 403

    # Archived project -> 409
    r_arch = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "project-dashboard",
            "item_id": "cedd",
            "item_name": "CEDD",
            "project_slug": "archived-proj",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r_arch.status_code == 409

    # Bob cannot link to Alice's private app -> 403
    set_user(api_env["bob"])
    r_priv = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "alice-private-app",
            "item_id": "cedd",
            "item_name": "CEDD",
            "project_slug": "bob-project",
            "return_url": "/apps-dev/alice-private-app/",
        },
    )
    assert r_priv.status_code == 403

    # Viewer cannot link or create -> 403
    set_user(api_env["viewer"])
    r_viewer = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "create_and_link",
            "app": "project-dashboard",
            "item_id": "cedd",
            "item_name": "CEDD",
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r_viewer.status_code == 403

    # Open redirect rejected on POST -> 400
    set_user(api_env["alice"])
    r_redir = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "project-dashboard",
            "item_id": "cedd",
            "item_name": "CEDD",
            "project_slug": "hairkiss",
            "return_url": "//evil.example/apps-dev/project-dashboard/",
        },
    )
    assert r_redir.status_code == 400


def test_picker_review_regressions_atomic_long_name_and_private_links(api_env):
    client = api_env["client"]
    set_user = api_env["set_user"]
    set_user(api_env["alice"])

    # 1. Invalid external_app URL must fail BEFORE creating a project or saving any item link
    with projects_db.connect_closing() as conn:
        before_count = len(projects_db.list_projects(conn, include_archived=True))

    r_bad_ext = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "create_and_link",
            "app": "project-dashboard",
            "item_id": "atomic-item",
            "item_name": "Atomic Item",
            "return_url": "/apps-dev/project-dashboard/",
            "external_app": {"name": "Bad", "url": "http://insecure.example.com"},
        },
    )
    assert r_bad_ext.status_code == 400
    with projects_db.connect_closing() as conn:
        after_count = len(projects_db.list_projects(conn, include_archived=True))
    assert after_count == before_count

    # 2. Long item name (>60 chars) succeeds on create_and_link (project name capped at 60, full label kept)
    long_name = "CEDD Civil Engineering & Development Department — Phase 2 Maintenance Tracker"
    assert len(long_name) > 60
    r_long = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "create_and_link",
            "app": "project-dashboard",
            "item_id": "cedd-long",
            "item_name": long_name,
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r_long.status_code == 200, r_long.text
    assert len(r_long.json()["project"]["name"]) <= 60
    assert r_long.json()["project"]["goal"] == f"Maintain and support {long_name}"

    # 2b. Very long item name (140-200 chars) also caps goal at 160 chars cleanly
    very_long_name = "CEDD Infrastructure Programme " + ("Z" * 150)
    assert 160 < len(very_long_name) <= 200
    r_vlong = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "create_and_link",
            "app": "project-dashboard",
            "item_id": "vlong-item",
            "item_name": very_long_name,
            "return_url": "/apps-dev/project-dashboard/",
        },
    )
    assert r_vlong.status_code == 200, r_vlong.text
    assert len(r_vlong.json()["project"]["name"]) <= 60
    assert len(r_vlong.json()["project"]["goal"]) <= 160

    # 3. Private app item links are C2-scoped out of detail["links"]["tool_item"] for other members
    with projects_db.connect_closing() as conn:
        projects_db.add_project_member(conn, project_id=api_env["p_alice"], user_id="bob", role="viewer")
    r_priv_link = client.post(
        "/api/registry/projects/app-link",
        json={
            "action": "link",
            "app": "alice-private-app",
            "item_id": "secret-row",
            "item_name": "Secret Row",
            "project_slug": "hairkiss",
            "return_url": "/apps-dev/alice-private-app/",
        },
    )
    assert r_priv_link.status_code == 200, r_priv_link.text

    # Bob can read HairKiss project, but must NOT see alice-private-app in linked_apps OR links["tool_item"]
    set_user(api_env["bob"])
    r_detail = client.get("/api/registry/projects/hairkiss")
    assert r_detail.status_code == 200, r_detail.text
    body = r_detail.json()
    assert all(a["name"] != "alice-private-app" for a in body["linked_apps"])
    raw_items = body.get("links", {}).get("tool_item", [])
    assert all("alice-private-app" not in row.get("ref", "") for row in raw_items)

