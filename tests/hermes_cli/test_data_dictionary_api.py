"""/api/data/*: access is checked server-side on every route (store faked)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import hermes_cli.data_dictionary as dd
import hermes_cli.data_dictionary_api as api
import hermes_cli.site_sources as ss

SID = "22222222-2222-2222-2222-222222222222"
SOURCE = dd.Source(id=SID, kind="app", profile="default", name="Aquarium data", owner_user_id="alice")
ACCESS = {"alice": "manage", "proposer": "propose", "reader": "read"}

# (method, path, level needed)
ROUTES = [
    ("GET", f"/api/data/sources/{SID}", "read"),
    ("GET", f"/api/data/sources/{SID}/versions", "read"),
    ("GET", f"/api/data/sources/{SID}/versions/1", "read"),
    ("POST", f"/api/data/sources/{SID}/draft", "propose"),
    ("POST", f"/api/data/sources/{SID}/feedback", "propose"),
    ("POST", f"/api/data/sources/{SID}/draft/approve", "manage"),
    ("DELETE", f"/api/data/sources/{SID}/draft", "manage"),
    ("POST", f"/api/data/sources/{SID}/versions/1/restore", "manage"),
    ("GET", f"/api/data/sources/{SID}/grants", "manage"),
    ("POST", f"/api/data/sources/{SID}/grants", "manage"),
    ("DELETE", f"/api/data/sources/{SID}/grants?user_id=reader", "manage"),
]
BODIES = {
    "/draft": {"tables": {"tasks": {"meaning": "x"}}},
    "/draft/approve": {"version": 2},
    "/feedback": {"table": "tasks", "question": "q", "sql": "select 1"},
    "/grants": {"user_id": "newbie", "grant": "read"},
}


@pytest.fixture
def client(monkeypatch):
    calls = []

    async def caller(request):
        return SimpleNamespace(user_id=request.headers["x-test-user"], role="member", is_owner=False)

    async def get_source(source_id, **_kw):
        return SOURCE if source_id == SID else None

    async def resolve_access(source, principal, **_kw):
        return ACCESS.get(principal.user_id)

    def record(name, result):
        async def fake(*args, **kwargs):
            calls.append(name)
            return result

        return fake

    monkeypatch.setattr(api, "_caller", caller)
    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(dd, "get_source", get_source)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", record("dictionary", {"approved": None}))
    monkeypatch.setattr(dd, "list_versions", record("list_versions", []))
    monkeypatch.setattr(dd, "get_version", record("get_version", {"version": 1, "status": "approved"}))
    for name in ("propose", "add_example", "approve", "discard", "restore", "list_grants", "put_grant", "revoke_grant"):
        monkeypatch.setattr(dd, name, record(name, {}))
    app = FastAPI()
    app.include_router(api.router)
    tc = TestClient(app)
    tc.calls = calls
    return tc


def call(client, method, path, user):
    body = next((b for k, b in BODIES.items() if method == "POST" and path.endswith(k)), None)
    return client.request(method, path, json=body, headers={"x-test-user": user})


@pytest.mark.parametrize("method,path,need", ROUTES)
def test_access_levels(client, method, path, need):
    assert call(client, method, path, "stranger").status_code == 404
    for user, level in ACCESS.items():
        allowed = dd.allows(level, need)
        assert call(client, method, path, user).status_code == (200 if allowed else 403), (user, path)
    assert client.calls  # something ran for the allowed callers


def test_unknown_source_and_other_profile_are_404(client, monkeypatch):
    assert call(client, "GET", "/api/data/sources/nope", "alice").status_code == 404
    monkeypatch.setattr(ss, "current_profile", lambda: "other")
    assert call(client, "GET", f"/api/data/sources/{SID}", "alice").status_code == 404


def test_readers_do_not_see_drafts(client, monkeypatch):
    seen = []

    async def dictionary(source, *, draft=False, **_kw):
        seen.append(draft)
        return {"approved": None}

    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(api.dd, "get_source", _source_of_kind("site"))
    call(client, "GET", f"/api/data/sources/{SID}", "reader")
    call(client, "GET", f"/api/data/sources/{SID}", "proposer")
    assert seen == [False, True]


def _source_of_kind(kind):
    async def get_source(source_id, **_kw):
        return dd.Source(id=SID, kind=kind, profile="default", name="Shop", owner_user_id="alice") if source_id == SID else None

    return get_source


def test_only_managers_see_the_draft_of_aquariums_own_data(client, monkeypatch):
    # It can hold every user's mined SQL, values included.
    seen = []

    async def dictionary(source, *, draft=False, **_kw):
        seen.append(draft)
        return {"approved": None}

    versions = [{"version": 3, "status": "draft"}, {"version": 2, "status": "rejected"},
                {"version": 1, "status": "approved"}]
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dd, "list_versions", lambda *_a, **_k: asyncio.sleep(0, versions))
    monkeypatch.setattr(dd, "get_version", lambda _s, v, **_k: asyncio.sleep(0, versions[3 - v]))
    for user in ("proposer", "alice"):
        call(client, "GET", f"/api/data/sources/{SID}", user)
    assert seen == [False, True]
    listed = call(client, "GET", f"/api/data/sources/{SID}/versions", "proposer").json()["versions"]
    assert [v["version"] for v in listed] == [1]
    assert call(client, "GET", f"/api/data/sources/{SID}/versions/3", "proposer").status_code == 404
    assert call(client, "GET", f"/api/data/sources/{SID}/versions/3", "alice").status_code == 200
    assert len(call(client, "GET", f"/api/data/sources/{SID}/versions", "alice").json()["versions"]) == 3
    # Members still suggest changes to it.
    assert call(client, "POST", f"/api/data/sources/{SID}/draft", "proposer").status_code == 200


def test_guards(client):
    assert call(client, "POST", f"/api/data/sources/{SID}/grants", "alice").status_code == 200
    # Aquarium data's stored owner is only its Needs you assignee, so it can still be granted access.
    r = client.post(f"/api/data/sources/{SID}/grants", json={"user_id": "alice"}, headers={"x-test-user": "alice"})
    assert r.status_code == 200
    SOURCE.kind = "site"
    try:
        r = client.post(f"/api/data/sources/{SID}/grants", json={"user_id": "alice"}, headers={"x-test-user": "alice"})
    finally:
        SOURCE.kind = "app"
    assert r.status_code == 400
    r = client.post(f"/api/data/sources/{SID}/draft", json={"origin": "restore"}, headers={"x-test-user": "alice"})
    assert r.status_code == 400
    r = client.post(f"/api/data/sources/{SID}/draft/approve", json={}, headers={"x-test-user": "alice"})
    assert r.status_code == 400


def test_access_level_rules():
    site_src = dd.Source(id=SID, kind="site", profile="default", name="Shop", owner_user_id="alice", site_id="s")
    member = SimpleNamespace(user_id="bob", role="member", is_owner=False)
    assert dd.access_level(site_src, member, None) is None
    assert dd.access_level(site_src, member, None, "read") == "read"
    assert dd.access_level(site_src, member, "propose", "read") == "propose"
    assert dd.access_level(site_src, member, None, "admin") == "manage"
    assert dd.access_level(SOURCE, member, None, "admin") is None  # site access only counts for site sources
    assert dd.access_level(SOURCE, SimpleNamespace(user_id="x", role="admin", is_owner=False), None) == "manage"
    assert dd.access_level(SOURCE, None, "read") is None


def test_only_an_owner_or_admin_assigns_and_only_to_an_owner_or_admin(client, monkeypatch):
    roles = {"alice": "admin", "proposer": "member"}
    assigned = []

    async def caller(request):
        user = request.headers["x-test-user"]
        return SimpleNamespace(user_id=user, role=roles.get(user, "member"), is_owner=False)

    async def assign(source, user_id, **_kw):
        assigned.append(user_id)
        return user_id

    async def is_admin(user_id):
        return user_id in {"alice", "leo"}

    monkeypatch.setattr(api, "_caller", caller)
    monkeypatch.setattr(api, "_is_admin", is_admin)
    monkeypatch.setattr(dd, "assign", assign)
    path = f"/api/data/sources/{SID}/assignee"

    def put(user, body):
        return client.put(path, json=body, headers={"x-test-user": user})

    assert put("stranger", {"user_id": "leo"}).status_code == 404
    assert put("proposer", {"user_id": "leo"}).status_code == 403
    assert put("alice", {"user_id": "member"}).status_code == 400
    assert put("alice", {"user_id": "leo"}).json() == {"owner_user_id": "leo"}
    assert put("alice", {"user_id": ""}).json() == {"owner_user_id": ""}
    assert assigned == ["leo", ""]


def test_assign_refuses_sites_and_connections():
    for kind in ("site", "connection"):
        with pytest.raises(ss.SiteError):
            asyncio.run(dd.assign(dd.Source(id=SID, kind=kind, profile="default", name="x"), "leo", db=object()))


def test_being_assigned_aquarium_data_grants_no_access_of_its_own(monkeypatch):
    app = dd.Source(id=SID, kind="app", profile="default", name="Aquarium data", owner_user_id="ken")
    ken = SimpleNamespace(user_id="ken", role="member", is_owner=False)

    async def no_grant(*_a, **_kw):
        return None

    monkeypatch.setattr(dd, "grant_for", no_grant)
    assert asyncio.run(dd.resolve_access(app, ken, db=object())) is None


# -- admin queries: owner/admin only, Aquarium data only ---------------------------------


@pytest.fixture
def admin_client(client, monkeypatch):
    asked = []

    async def admin_queries(profile, **kw):
        asked.append((profile, kw))
        return {"queries": [{"id": "q1", "user_id": "alice", "role": "owner", "session_id": "s1", "outcome": "ok",
                             "sql": "SELECT 1", "reason": "", "ms": 3, "rows": 1, "truncated": False,
                             "created_at": None}], "total": 1, "keep_days": 365}

    monkeypatch.setattr(dd, "admin_queries", admin_queries)
    monkeypatch.setattr(api, "_chats", lambda queries, principal, profile: {"s1": ("s1b", "Inbox this week")})
    monkeypatch.setattr(ss, "_is_profile_admin", lambda p: p.user_id == "alice")
    client.asked = asked
    return client


def test_admin_queries_only_for_owner_or_admin(admin_client):
    path = f"/api/data/sources/{SID}/admin-queries"
    for user in ("proposer", "reader"):
        assert admin_client.get(path, headers={"x-test-user": user}).status_code == 403
    assert admin_client.get(path, headers={"x-test-user": "stranger"}).status_code == 404
    assert admin_client.asked == []
    res = admin_client.get(path + "?outcome=ran&offset=20", headers={"x-test-user": "alice"})
    assert res.status_code == 200
    assert res.json()["queries"][0]["chat_title"] == "Inbox this week"
    assert res.json()["queries"][0]["chat_id"] == "s1b"
    assert admin_client.asked == [("default", {"outcome": "ran", "offset": 20, "limit": 20})]


def test_admin_queries_not_on_other_sources(admin_client, monkeypatch):
    site = dd.Source(id=SID, kind="site", profile="default", name="Shop", owner_user_id="alice")

    async def get_source(source_id, **_kw):
        return site

    monkeypatch.setattr(dd, "get_source", get_source)
    res = admin_client.get(f"/api/data/sources/{SID}/admin-queries", headers={"x-test-user": "alice"})
    assert res.status_code == 404 and admin_client.asked == []


def test_source_says_who_sees_admin_queries(admin_client):
    def sees(user):
        return admin_client.get(f"/api/data/sources/{SID}", headers={"x-test-user": user}).json()["source"]["sees_admin_queries"]

    assert sees("alice") is True
    assert sees("reader") is False


def test_admin_queries_link_only_chats_the_viewer_may_open(monkeypatch):
    """An admin gets links to their own chats only; archived chats get none; compressed ones open the newest part."""
    import hermes_cli.web_server as ws

    sessions = {
        "mine": {"user_id": "ann", "title": "Mine"},
        "mine2": {"user_id": "ann", "title": "Mine, continued"},
        "old": {"user_id": "ann", "title": "Old", "archived": 1},
        "bobs": {"user_id": "bob", "title": "Bob's private chat"},
        "legacy": {"user_id": None, "parent_session_id": "mine", "title": "Legacy continuation"},
    }

    class FakeDB:
        def get_compression_tip(self, sid):
            return "mine2" if sid == "mine" else sid

        def get_session(self, sid):
            return sessions.get(sid)

        def get_session_title(self, sid):
            return sessions.get(sid, {}).get("title")

        def session_owner_user_id(self, sid):
            row = sessions.get(sid) or {}
            return row.get("user_id") or (self.session_owner_user_id(row["parent_session_id"]) if row.get("parent_session_id") else None)

        def close(self):
            pass

    monkeypatch.setattr(ws, "_open_session_db_for_profile", lambda profile: FakeDB())
    queries = [{"session_id": s, "user_id": sessions[s]["user_id"]} for s in ("mine", "old", "bobs")]
    queries.append({"session_id": "mine", "user_id": "owner"})  # the owner asked in ann's chat

    class Who:
        def __init__(self, user_id, is_owner):
            self.user_id, self.is_owner = user_id, is_owner

    assert api._chats(queries, Who("ann", False), ss.current_profile()) == {"mine": ("mine2", "Mine, continued")}
    assert api._chats(queries[-1:], Who("ann", False), ss.current_profile()) == {"mine": ("mine2", "Mine, continued")}
    assert api._chats([{"session_id": "bobs", "user_id": "ann"}], Who("ann", False), ss.current_profile()) == {}
    assert set(api._chats(queries, Who("owner", True), ss.current_profile())) == {"mine", "bobs"}
    # A continuation written before owners were inherited belongs to its parent's owner.
    assert api._chats([{"session_id": "legacy", "user_id": "owner"}], Who("ann", False), ss.current_profile()) == {
        "legacy": ("legacy", "Legacy continuation")
    }
    assert api._chats([{"session_id": "legacy", "user_id": "owner"}], Who("bob", False), ss.current_profile()) == {}
