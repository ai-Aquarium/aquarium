""""Improve dictionary": who may run it, one run per source, review first, stop."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import hermes_cli.data_dictionary as dd
import hermes_cli.data_dictionary_api as api
import hermes_cli.dictionary_eval as dev
import hermes_cli.dictionary_improve as di
import hermes_cli.dictionary_joins as dj
import hermes_cli.site_sources as ss

SID = "33333333-3333-3333-3333-333333333333"
SOURCE = dd.Source(id=SID, kind="connection", profile="default", name="WMSDB", owner_user_id="alice",
                   engine="mssql", connection_name="wms")
# user -> (access, role)
PEOPLE = {
    "alice": ("manage", "member"),      # the source's owner
    "admin": ("read", "admin"),         # admins only read a Settings connection
    "boxowner": ("read", "owner"),
    "proposer": ("propose", "member"),
    "reader": ("read", "member"),
}


@pytest.fixture(autouse=True)
def _clean():
    di._reset_for_tests()
    yield
    di._reset_for_tests()


@pytest.fixture
def client(monkeypatch):
    async def caller(request):
        user = request.headers["x-test-user"]
        role = PEOPLE.get(user, (None, "member"))[1]
        return SimpleNamespace(user_id=user, role=role, is_owner=role == "owner")

    async def get_source(source_id, **_kw):
        return SOURCE if source_id == SID else None

    async def resolve_access(source, principal, **_kw):
        return PEOPLE.get(principal.user_id, (None, ""))[0]

    async def availability(source, **_kw):
        return {"joins": {"available": True}, "mine": {"available": False, "queries": 0},
                "eval": {"available": True, "questions": 1}}

    monkeypatch.setattr(api, "_caller", caller)
    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(dd, "get_source", get_source)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(di, "availability", availability)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def h(user):
    return {"x-test-user": user}


def test_can_improve_is_owner_admin_or_box_owner():
    member = SimpleNamespace(user_id="m", role="member", is_owner=False)
    admin = SimpleNamespace(user_id="a", role="admin", is_owner=False)
    owner = SimpleNamespace(user_id="o", role="member", is_owner=True)
    assert di.can_improve("manage", member)
    assert not di.can_improve("propose", member) and not di.can_improve("read", member)
    assert di.can_improve("read", admin) and di.can_improve("read", owner)
    assert not di.can_improve(None, admin)  # can't see it at all → still no


def test_aquarium_data_is_box_owner_or_admin_only():
    member = SimpleNamespace(user_id="m", role="member", is_owner=False)
    admin = SimpleNamespace(user_id="a", role="admin", is_owner=False)
    owner = SimpleNamespace(user_id="o", role="member", is_owner=True)
    assert not di.can_improve("manage", member, "app")
    assert di.can_improve("read", admin, "app") and di.can_improve("read", owner, "app")
    assert di.can_improve("manage", member, "connection")


@pytest.mark.parametrize("path,method", [
    ("/improve", "GET"), ("/improve", "POST"), ("/improve", "DELETE"),
    ("/eval-questions", "GET"), ("/eval-questions", "POST"),
])
def test_only_improvers_reach_the_routes(client, monkeypatch, path, method):
    async def slow(*_a, **_kw):
        await asyncio.sleep(0)
        return {}

    monkeypatch.setattr(dev, "eval_questions", lambda *a, **k: slow())
    monkeypatch.setattr(dev, "add_eval_question", lambda *a, **k: slow())
    monkeypatch.setattr(di, "_drive", lambda *a, **k: slow())
    url = f"/api/data/sources/{SID}{path}"
    body = {"tools": ["joins"]} if path == "/improve" else {"question": "q", "expected": "1"}
    assert client.request(method, url, json=body, headers=h("stranger")).status_code == 404
    for user in ("proposer", "reader"):
        r = client.request(method, url, json=body, headers=h(user))
        assert r.status_code == 403, user
        assert r.json()["detail"] == di.NOT_ALLOWED
    for user in ("alice", "admin", "boxowner"):
        di._reset_for_tests()
        assert client.request(method, url, json=body, headers=h(user)).status_code < 300, user


def test_aquarium_data_refuses_its_manage_grant_holder(client, monkeypatch):
    app_source = dd.Source(id=SID, kind="app", profile="default", name="Aquarium data", owner_user_id="alice")

    async def get_source(source_id, **_kw):
        return app_source

    monkeypatch.setattr(dd, "get_source", get_source)
    r = client.post(f"/api/data/sources/{SID}/improve", json={"tools": ["joins"]}, headers=h("alice"))
    assert r.status_code == 403 and r.json()["detail"] == di.NOT_ALLOWED_APP
    for user in ("admin", "boxowner"):
        di._reset_for_tests()
        assert client.get(f"/api/data/sources/{SID}/improve", headers=h(user)).status_code == 200, user


def test_list_and_detail_carry_can_improve(client, monkeypatch):
    async def list_sources(principal, profile, **_kw):
        return [{"id": SID, "access": PEOPLE[principal.user_id][0]}]

    async def dictionary(*_a, **_kw):
        return {"approved": None}

    monkeypatch.setattr(dd, "list_sources", list_sources)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    assert client.get("/api/data/sources", headers=h("admin")).json()["sources"][0]["can_improve"] is True
    assert client.get("/api/data/sources", headers=h("proposer")).json()["sources"][0]["can_improve"] is False
    got = client.get(f"/api/data/sources/{SID}", headers=h("alice")).json()["source"]
    assert got["can_improve"] is True and got["improving"] is False


def test_one_run_per_source_and_unavailable_tools_refused():
    async def scenario():
        gate = asyncio.Event()

        async def joins(run, source, principal, **_kw):
            await gate.wait()
            return {"confirmed": 1}

        di_steps = di._joins
        di._joins = joins
        try:
            alice = SimpleNamespace(user_id="alice")
            run = di.start(SOURCE, alice, ["joins"])
            assert di.is_running(SID)
            with pytest.raises(ss.SiteError) as busy:
                di.start(SOURCE, alice, ["joins"])
            assert busy.value.status == 409
            gate.set()
            await asyncio.sleep(0.01)
            assert run.status == "done" and run.results["joins"] == {"confirmed": 1}
            with pytest.raises(ss.SiteError) as off:
                di.start(SOURCE, alice, ["mine"], available={"mine": {"available": False}})
            assert off.value.status == 409
            with pytest.raises(ss.SiteError):
                di.start(SOURCE, alice, [])
            with pytest.raises(ss.SiteError):
                di.start(SOURCE, alice, ["nope"])
        finally:
            di._joins = di_steps

    asyncio.run(scenario())


def test_stop_cancels_and_a_new_run_can_start():
    async def scenario():
        async def forever(run, source, principal, **_kw):
            await asyncio.sleep(60)

        saved = di._joins
        di._joins = forever
        try:
            alice = SimpleNamespace(user_id="alice")
            first = di.start(SOURCE, alice, ["joins"])
            await asyncio.sleep(0)
            assert di.stop(SID).status == "stopped"
            assert not di.is_running(SID)
            second = di.start(SOURCE, alice, ["joins"])
            await asyncio.sleep(0.01)
            assert first.status == "stopped" and second.status == "running"
            assert di._tasks[SID] is not None  # the first run's cleanup left the second's task alone
            di.stop(SID)
        finally:
            di._joins = saved

    asyncio.run(scenario())


def test_a_failing_tool_does_not_stop_the_next():
    async def scenario():
        async def boom(*_a, **_kw):
            raise RuntimeError("engine down")

        async def ok(*_a, **_kw):
            return {"questions": 1}

        saved = di._joins, di._eval
        di._joins, di._eval = boom, ok
        try:
            run = di.start(SOURCE, SimpleNamespace(user_id="alice"), ["eval", "joins"])
            assert run.tools == ["joins", "eval"]  # always in tool order
            await asyncio.sleep(0.01)
            assert run.results["joins"] == {"error": "engine down"}
            assert run.results["eval"] == {"questions": 1}
            assert run.status == "done"
        finally:
            di._joins, di._eval = saved

    asyncio.run(scenario())


def test_joins_from_the_button_always_go_to_review(monkeypatch):
    """Even joins the values confirm (``high``) land in the draft, never auto-approved."""
    proposed, approved = [], []

    async def suggest(source, adapter, **kw):
        kw["on_progress"](1, 2)
        return {
            "suggested": [
                {"from_table": "dbo.Inbound", "from_col": "DeviceId", "to_table": "dbo.Device",
                 "to_col": "Id", "containment": 1.0, "confidence": "high"},
                {"from_table": "dbo.Inbound", "from_col": "SiteId", "to_table": "dbo.Site",
                 "to_col": "Id", "containment": None, "confidence": "low"},
            ],
            "rejected": [{"from_table": "a", "from_col": "b_id", "to_table": "b", "to_col": "id",
                          "containment": 0.2, "confidence": "failed"}],
        }

    async def adapter_for(*_a, **_kw):
        return object()

    async def dictionary(*_a, **_kw):
        return {"approved": None, "draft": None}

    async def propose(source, **kw):
        proposed.append(kw)
        return {"version": 4, "status": "draft"}

    async def auto_approve(*_a, **kw):
        approved.append(kw)

    import hermes_cli.data_engines as de

    monkeypatch.setattr(dj, "suggest_joins", suggest)
    monkeypatch.setattr(de, "adapter_for", adapter_for)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dd, "propose", propose)
    monkeypatch.setattr(dd, "auto_approve", auto_approve)
    run = di.Run(id="r", source_id=SID, tools=["joins"], started_by="alice")
    out = asyncio.run(di._joins(run, SOURCE, SimpleNamespace(user_id="alice")))
    assert approved == []
    assert len(proposed) == 1 and proposed[0]["by"] == "alice" and proposed[0]["origin"] == "study"
    assert set(proposed[0]["tables"]) == {"dbo.Inbound"}
    assert len(proposed[0]["tables"]["dbo.Inbound"]["joins"]) == 2
    assert out["confirmed"] == 1 and out["likely"] == 1 and out["left_out_count"] == 1
    assert out["draft_version"] == 4
    assert run.progress == {"done": 1, "total": 2}


def test_eval_question_validation():
    with pytest.raises(ss.SiteError):
        dev._question_pair("", "1")
    with pytest.raises(ss.SiteError):
        dev._question_pair("q", "  ")
    with pytest.raises(ss.SiteError):
        dev._question_pair("q" * (dev.QUESTION_CHARS + 1), "1")
    assert dev._question_pair(" How many? ", " 42 ") == ("How many?", "42")


def test_eval_flags_test_questions_whose_expected_sql_fails(monkeypatch):
    async def run_eval(source, **_kw):
        item = {"id": "q1", "question": "How many?", "with": {"passed": False}, "without": {"passed": False},
                "expected_error": "no such table"}
        return {"questions": 1, "with": {"accuracy": 0.0}, "without": {"accuracy": 0.0}, "lift": 0.0, "items": [item]}

    monkeypatch.setattr(dev, "run_eval", run_eval)
    run = di.Run(id="r", source_id=SID, tools=["eval"], started_by="alice")
    out = asyncio.run(di._eval(run, SOURCE, SimpleNamespace(user_id="alice")))
    assert out["broken"] == 1 and out["items"][0]["broken"] is True
    assert "no such table" not in repr(out)  # the database's message can quote row values


def test_removed_in_draft_lists_only_tables_still_removed():
    found = {"draft": {"entries": {"tables": {"b": {}}}, "changes": [{"table": "-a"}, {"table": "-b"}, {"table": "c"}]}}
    assert dd.removed_in_draft(found) == {"a"}
    assert dd.removed_in_draft({"draft": None}) == set()
