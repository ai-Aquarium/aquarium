"""Tests for ``hermes_cli.activity_finished`` and ``/api/activity/finished*`` routes."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from hermes_cli import activity_finished as af
from hermes_cli import projects_db
from tests.hermes_cli.test_projects_api import (  # noqa: F401 — fixture
    _activate,
    _create,
    env,
)


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    import hermes_constants

    monkeypatch.setattr(hermes_constants, "get_default_hermes_root", lambda: tmp_path)
    return tmp_path


def test_record_list_replace_and_user_isolation(isolated_root):
    now = 1_700_000_000.0
    af.record(
        "leo",
        kind="chat",
        item_id="s1",
        name="Draft reply",
        href="/chat?session=s1",
        outcome="done",
        finished_at=now - 120,
    )
    af.record(
        "leo",
        kind="project_run",
        item_id="r1",
        name="Website relaunch · run 4",
        href="/projects/website-relaunch/runs/4",
        profile="default",
        outcome="failed",
        finished_at=now - 60,
    )
    af.record(
        "ada",
        kind="chat",
        item_id="s2",
        name="Ada's chat",
        href="/chat?session=s2",
        outcome="done",
        finished_at=now - 30,
    )

    # Newest first, isolated per user.
    leo_items = af.list_items("leo", now=now)
    assert [(i["kind"], i["id"], i["outcome"]) for i in leo_items] == [
        ("project_run", "r1", "failed"),
        ("chat", "s1", "done"),
    ]
    ada_items = af.list_items("ada", now=now)
    assert [(i["kind"], i["id"]) for i in ada_items] == [("chat", "s2")]

    # Later finish of the same thing replaces the entry with newer finished_at.
    af.record(
        "leo",
        kind="chat",
        item_id="s1",
        name="Draft reply (updated)",
        href="/chat?session=s1",
        outcome="error",
        finished_at=now - 10,
    )
    leo_items = af.list_items("leo", now=now)
    assert [(i["kind"], i["id"], i["name"], i["outcome"]) for i in leo_items] == [
        ("chat", "s1", "Draft reply (updated)", "error"),
        ("project_run", "r1", "Website relaunch · run 4", "failed"),
    ]


def test_seen_dismiss_clear_and_expiry(isolated_root):
    now = 1_700_000_000.0
    # Older than 24 h -> pruned on read.
    af.record(
        "leo",
        kind="chat",
        item_id="stale",
        name="Old chat",
        href="/chat?session=stale",
        outcome="done",
        finished_at=now - af.TTL_SECONDS - 1,
    )
    af.record(
        "leo",
        kind="chat",
        item_id="fresh-1",
        name="Fresh 1",
        href="/chat?session=fresh-1",
        outcome="done",
        finished_at=now - 100,
    )
    af.record(
        "leo",
        kind="project_chat",
        item_id="p1",
        name="Market research",
        href="/projects/market-research?chat=open",
        outcome="done",
        finished_at=now - 50,
    )

    items = af.list_items("leo", now=now)
    assert [i["id"] for i in items] == ["p1", "fresh-1"]

    # Idempotent remove.
    assert af.remove("leo", "chat", "fresh-1") is True
    assert af.remove("leo", "chat", "fresh-1") is False
    # Cannot remove another user's entry.
    assert af.remove("ada", "project_chat", "p1") is False
    assert [i["id"] for i in af.list_items("leo", now=now)] == ["p1"]

    # Clear removes all of the caller's.
    assert af.clear("leo") == 1
    assert af.list_items("leo", now=now) == []


def test_max_items_capped_at_50(isolated_root):
    now = 1_700_000_000.0
    for idx in range(60):
        af.record(
            "leo",
            kind="chat",
            item_id=f"s-{idx}",
            name=f"Chat {idx}",
            href=f"/chat?session=s-{idx}",
            outcome="done",
            finished_at=now - 100 + idx,
        )
    items = af.list_items("leo", now=now)
    assert len(items) == af.MAX_ITEMS == 50
    assert items[0]["id"] == "s-59"


def test_close_project_run_records_finished_entry(env, isolated_root):
    project = _create(env)
    _activate(env, project)
    with projects_db.connect_closing() as conn:
        run_human = projects_db.open_project_run(
            conn,
            project_id=project["id"],
            trigger="manual",
            triggered_by="ada",
            profile="default",
        )
        projects_db.close_project_run(conn, run_human["id"], status="done", outcome="all good")

        run_cron = projects_db.open_project_run(
            conn,
            project_id=project["id"],
            trigger="schedule",
            triggered_by="cron:job-1",
            profile="default",
        )
        projects_db.close_project_run(conn, run_cron["id"], status="failed", outcome="boom")

    # Human-triggered run belongs to ada.
    ada_items = af.list_items("ada")
    assert len(ada_items) == 1
    assert ada_items[0]["kind"] == "project_run"
    assert ada_items[0]["id"] == run_human["id"]
    assert ada_items[0]["href"] == f"/projects/{project['slug']}/runs/1"
    assert ada_items[0]["outcome"] == "done"

    # Cron-triggered run falls back to project owner (leo).
    leo_items = af.list_items("leo")
    assert len(leo_items) == 1
    assert leo_items[0]["kind"] == "project_run"
    assert leo_items[0]["id"] == run_cron["id"]
    assert leo_items[0]["href"] == f"/projects/{project['slug']}/runs/2"
    assert leo_items[0]["outcome"] == "failed"


def test_record_chat_finished_distinguishes_project_chat(env, isolated_root):
    project = _create(env)
    with projects_db.connect_closing() as conn:
        projects_db.add_project_link(
            conn,
            project_id=project["id"],
            kind="conversation",
            profile="default",
            ref="s-proj",
            label="project group chat",
        )

    class _FakeDB:
        def session_owner_user_id(self, sid):
            return "leo"

        def get_session_title(self, sid):
            return "Normal chat" if sid == "s-plain" else "Raw title"

        def get_session(self, sid):
            if sid == "s-tip":
                return {"parent_session_id": "s-proj"}
            if sid == "s-proj":
                return {"end_reason": "compression"}
            return {}

        def close(self):
            pass

    af.record_chat_finished("s-plain", profile=None, outcome="done", open_db=lambda _p: _FakeDB())
    af.record_chat_finished("s-tip", profile="default", outcome="error", open_db=lambda _p: _FakeDB())

    items = {i["kind"]: i for i in af.list_items("leo")}
    assert items["chat"]["id"] == "s-plain"
    assert items["chat"]["href"] == "/chat?session=s-plain"
    assert items["chat"]["outcome"] == "done"

    assert items["project_chat"]["id"] == project["id"]
    assert items["project_chat"]["name"] == project["name"]
    assert items["project_chat"]["href"] == f"/projects/{project['slug']}?chat=open"
    assert items["project_chat"]["outcome"] == "error"


def test_http_routes_scope_to_caller_and_ignore_owners(isolated_root, monkeypatch):
    from starlette.testclient import TestClient
    from hermes_cli import web_server
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    state = {"actor": SimpleNamespace(user_id="leo", role="owner", is_owner=True)}

    async def _principal(request, *, allow_as=False):
        return state["actor"]

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _principal)
    client = TestClient(app)
    client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN

    # Unauthenticated fails closed.
    assert TestClient(app).get("/api/activity/finished").status_code == 401

    now = time.time()
    af.record("leo", kind="chat", item_id="s-leo", name="Leo chat", href="/chat?session=s-leo", finished_at=now)
    af.record("ada", kind="chat", item_id="s-ada", name="Ada chat", href="/chat?session=s-ada", finished_at=now)

    # Strictly caller's own, ignoring owners=.
    res = client.get("/api/activity/finished?owners=leo,ada")
    assert res.status_code == 200
    assert [i["id"] for i in res.json()["items"]] == ["s-leo"]

    # Invalid kind -> 400.
    assert client.post("/api/activity/finished/seen", json={"kind": "bogus", "id": "s-leo"}).status_code == 400

    # Seen removes caller's item (idempotent).
    res = client.post("/api/activity/finished/seen", json={"kind": "chat", "id": "s-leo"})
    assert res.status_code == 200 and res.json() == {"ok": True, "removed": True}
    res = client.post("/api/activity/finished/seen", json={"kind": "chat", "id": "s-leo"})
    assert res.status_code == 200 and res.json() == {"ok": True, "removed": False}

    # Dismiss + clear only affect the caller, never ada.
    af.record("leo", kind="chat", item_id="s-1", name="One", href="/chat?session=s-1", finished_at=now)
    af.record("leo", kind="chat", item_id="s-2", name="Two", href="/chat?session=s-2", finished_at=now)
    assert client.post("/api/activity/finished/dismiss", json={"kind": "chat", "id": "s-1"}).json()["removed"] is True
    assert client.post("/api/activity/finished/clear").json() == {"ok": True, "removed": 1}
    assert client.get("/api/activity/finished").json() == {"items": []}

    # Ada's item is untouched.
    state["actor"] = SimpleNamespace(user_id="ada", role="member", is_owner=False)
    assert [i["id"] for i in client.get("/api/activity/finished").json()["items"]] == ["s-ada"]
