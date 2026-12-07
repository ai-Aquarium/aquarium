"""site_db tool: acts for the bound person and checks their site access."""

from __future__ import annotations

import asyncio
import json

import pytest

import hermes_cli.site_sources as ss
import tools.site_db_tool as tool
from tools.access_policy import acting_as

SITE = ss.Site(
    id="11111111-1111-1111-1111-111111111111",
    slug="shop",
    name="Shop",
    base_url="https://shop.example",
    owner_user_id="alice",
    schema_name="site_shop",
    db_role="site_shop_rw",
)


def call(user, role, **args):
    async def go():
        with acting_as(user, role):
            return json.loads(await tool.site_db_tool(args))

    return asyncio.run(go())


@pytest.fixture(autouse=True)
def fake_registry(monkeypatch):
    calls = []

    async def find_site(ref, **_kw):
        return SITE if ref in ("shop", SITE.id) else None

    async def grant_for(_site_id, user_id, **_kw):
        return {"reader": "read"}.get(user_id)

    async def grants_of(user_id, **_kw):
        return {SITE.id: "read"} if user_id == "reader" else {}

    async def list_sites(**_kw):
        return [SITE]

    def rec(name, result):
        async def fake(*a, **k):
            calls.append((name, a, k))
            return result

        return fake

    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(ss, "find_site", find_site)
    monkeypatch.setattr(ss, "grant_for", grant_for)
    monkeypatch.setattr(ss, "grants_of", grants_of)
    monkeypatch.setattr(ss, "list_sites", list_sites)
    monkeypatch.setattr(ss, "query", rec("query", {"columns": ["a"], "rows": [[1]]}))
    monkeypatch.setattr(ss, "propose_design", rec("propose_design", {"version": 2}))
    monkeypatch.setattr(ss, "apply_design", rec("apply_design", {"version": 2}))
    monkeypatch.setattr(ss, "start_refresh", rec("start_refresh", {"id": "r"}))
    monkeypatch.setattr(ss, "list_runs", rec("list_runs", []))
    return calls


def test_stranger_cannot_see_or_query(fake_registry):
    assert call("bob", "member", action="list_sites")["sites"] == []
    out = call("bob", "member", action="query", site="shop", sql="select 1")
    assert out["success"] is False and "no site" in out["error"]
    assert fake_registry == []


def test_reader_can_query_but_not_refresh_or_propose(fake_registry):
    assert call("reader", "member", action="query", site="shop", sql="select 1")["success"]
    for action in ("refresh", "propose_design", "approve_design"):
        out = call("reader", "member", action=action, site="shop", version=1, design={}, recipe={})
        assert out["success"] is False and "not manage" in out["error"]
    assert [c[0] for c in fake_registry] == ["query"]


def test_owner_proposes_and_refreshes(fake_registry):
    assert call("alice", "member", action="propose_design", site="shop", design={"e": 1}, recipe={})["success"]
    assert call("alice", "member", action="refresh", site="shop", mode="full")["success"]
    names = [c[0] for c in fake_registry]
    assert names == ["propose_design", "start_refresh"]
    assert fake_registry[1][2]["trigger"] == "agent" and fake_registry[1][2]["mode"] == "full"


def test_unbound_call_is_refused():
    out = asyncio.run(tool.site_db_tool({"action": "list_sites"}))
    assert json.loads(out)["success"] is False


def test_create_site_respects_create_roles(monkeypatch):
    monkeypatch.setattr("hermes_cli.config.load_config_readonly", lambda: {})
    out = call("m", "member", action="create_site", name="X", base_url="https://x.example")
    assert out["success"] is False and "can't add sites" in out["error"]


def test_registered_service_gated():
    from tools.registry import registry
    from toolsets import _HERMES_CORE_TOOLS, resolve_toolset

    assert "site_db" in registry.get_all_tool_names()
    assert resolve_toolset("site_db") == ["site_db"]
    assert "site_db" in _HERMES_CORE_TOOLS
    assert "site_db" in resolve_toolset("hermes-api-server")


@pytest.fixture
def study(monkeypatch):
    seen = {}

    async def explore_site(site, principal, **kw):
        seen["explore"] = (site.slug, principal.user_id, kw)
        return {"login": "site-login/shop", "pages": []}

    async def preview_recipe(site, principal, **kw):
        seen["preview"] = (site.slug, principal.user_id, kw)
        return {"ok": True, "entities": {}}

    monkeypatch.setattr(ss, "explore_site", explore_site)
    monkeypatch.setattr(ss, "preview_recipe", preview_recipe)
    return seen


def test_explore_and_preview_need_site_admin(fake_registry, study):
    for action in ("explore", "preview"):
        out = call("reader", "member", action=action, site="shop", goto=["/"])
        assert out["success"] is False and "not manage" in out["error"]
        assert call("bob", "member", action=action, site="shop")["success"] is False
    assert study == {}


def test_owner_explores_and_previews_in_process(fake_registry, study):
    out = call("alice", "member", action="explore", site="shop", recipe={"login": {}}, goto=["/a"],
               probes=[{"name": "p", "steps": []}])
    assert out["success"] and out["site"] == "shop"
    assert study["explore"] == ("shop", "alice", {"recipe": {"login": {}}, "probes": [{"name": "p", "steps": []}],
                                                  "goto": ["/a"]})
    out = call("alice", "member", action="preview", site="shop", entities=["orders"], mode="incremental",
               cursors={"orders": "2026-01-01"}, max_rows=5, sample=1)
    assert out["success"] and out["ok"] is True
    _, _, kw = study["preview"]
    assert kw == {"recipe": None, "entities": ["orders"], "mode": "incremental",
                  "cursors": {"orders": "2026-01-01"}, "row_limit": 5, "sample": 1}
    assert fake_registry == []


def _with_runner(monkeypatch, browse=None, run=None):
    import hermes_cli.site_recipe_runner as srr

    if browse:
        monkeypatch.setattr(srr, "browse", browse)
    if run:
        monkeypatch.setattr(srr, "run_recipe", run)
    return srr


def test_study_without_saved_login_refuses_before_browsing(monkeypatch, tmp_path):
    def browse(*a, **k):
        raise AssertionError("must not open a browser")

    _with_runner(monkeypatch, browse=browse)

    async def no_login(site, _login=None):
        return None

    monkeypatch.setattr(ss, "load_login", no_login)
    from hermes_cli.access import Principal

    with pytest.raises(ss.SiteError, match="no saved login") as err:
        asyncio.run(ss.explore_site(SITE, Principal(user_id="alice", display="alice", role="member"),
                                    recipe={"login": {"url": "/"}}, goto=["/"]))
    assert err.value.status == 409


def test_study_recipe_stays_on_the_sites_origin():
    with pytest.raises(ss.SiteError, match="own address"):
        ss.study_recipe(SITE, {"base_url": "https://evil.example", "login": {}})
    assert ss.study_recipe(SITE, {})["base_url"] == SITE.base_url
    assert ss.study_recipe(SITE, '{"base_url": "https://SHOP.example/x"}')["site"] == "shop"


def test_one_study_at_a_time(monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()

    def browse(recipe, probes, credential, **kw):
        started.set()
        release.wait(5)
        yield "home", {"url": "/", "title": "t"}

    _with_runner(monkeypatch, browse=browse)

    async def saved(site, _login=None):
        return {"username": "u", "password": "pw-secret"}

    monkeypatch.setattr(ss, "load_login", saved)
    from hermes_cli.access import Principal

    me = Principal(user_id="alice", display="alice", role="member")

    async def go():
        first = asyncio.create_task(ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"]))
        await asyncio.to_thread(started.wait, 5)
        with pytest.raises(ss.SiteError, match="another site explore/preview") as err:
            await ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"])
        assert err.value.status == 409
        release.set()
        return await first

    out = asyncio.run(go())
    assert [p["name"] for p in out["pages"]] == ["home"]
    out = asyncio.run(ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"]))  # lock released
    assert out["pages"]


def test_explore_output_is_capped_and_masks_the_password(monkeypatch):
    def browse(recipe, probes, credential, **kw):
        for probe in probes:
            yield probe["name"], {"url": "/", "title": "pw-secret", "text": "x" * 50_000,
                                  "links": [{"text": f"l{i}", "href": "/"} for i in range(500)]}

    _with_runner(monkeypatch, browse=browse)

    async def saved(site, _login=None):
        return {"username": "u", "password": "pw-secret"}

    monkeypatch.setattr(ss, "load_login", saved)
    from hermes_cli.access import Principal

    out = asyncio.run(ss.explore_site(SITE, Principal(user_id="alice", display="alice", role="member"),
                                      recipe={"login": {"url": "/"}}, goto=[f"/p{i}" for i in range(20)]))
    text = json.dumps(out)
    assert "pw-secret" not in text
    assert len(text) < ss.STUDY_MAX_CHARS * 1.5
    assert len(out["pages"]) == 20 and "inventory_omitted" in out["pages"][-1]
    first = out["pages"][0]["inventory"]
    assert len(first["links"]) == 60 and first["links_omitted"] == 440 and len(first["text"]) == 1500
    with pytest.raises(ss.SiteError, match="at most"):
        asyncio.run(ss.explore_site(SITE, Principal(user_id="alice", display="alice", role="member"),
                                    goto=[f"/p{i}" for i in range(21)]))


def test_a_cancelled_study_keeps_the_lock_until_its_browser_is_done(monkeypatch):
    import threading

    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def browse(recipe, probes, credential, **kw):
        started.set()
        release.wait(5)
        finished.set()
        yield "home", {"url": "/"}

    _with_runner(monkeypatch, browse=browse)

    async def saved(site, _login=None):
        return {"username": "u", "password": "pw-secret"}

    monkeypatch.setattr(ss, "load_login", saved)
    from hermes_cli.access import Principal

    me = Principal(user_id="alice", display="alice", role="member")

    async def go():
        first = asyncio.create_task(ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"]))
        await asyncio.to_thread(started.wait, 5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(ss.SiteError, match="another site explore/preview"):
            await ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"])
        release.set()
        await asyncio.to_thread(finished.wait, 5)
        for _ in range(100):
            if not ss._study_busy.locked():
                break
            await asyncio.sleep(0.01)
        return await ss.explore_site(SITE, me, recipe={"login": {}}, goto=["/"])

    assert asyncio.run(go())["pages"]


def test_scrub_masks_short_passwords_as_words():
    assert ss._scrub({"a": "user ab said", "b": ["abc"]}, {"password": "ab"}) == {"a": "user *** said", "b": ["abc"]}
    assert ss._scrub({"t": "x-secret-y"}, {"password": "secret"}) == {"t": "x-***-y"}
    assert ss._scrub({"t": "ok"}, None) == {"t": "ok"}


def test_page_summaries_count_towards_the_explore_cap(monkeypatch):
    def browse(recipe, probes, credential, **kw):
        for probe in probes:
            yield probe["name"], {"url": "/", "title": "t" * 5000, "headings": ["h" * 5000] * 20}

    _with_runner(monkeypatch, browse=browse)
    from hermes_cli.access import Principal

    out = asyncio.run(ss.explore_site(SITE, Principal(user_id="alice", display="alice", role="member"),
                                      goto=[f"/p{i}" for i in range(20)]))
    assert len(json.dumps(out)) < ss.STUDY_MAX_CHARS * 1.2
    assert "omitted" in out["pages"][-1] and "summary" not in out["pages"][-1]


def test_describe_lists_tables_or_one_table(fake_registry, monkeypatch):
    calls = []

    async def summaries(site, q=None, **_kw):
        calls.append(("summaries", site.slug, q))
        return [{"name": "orders", "rows": 3}]

    async def describe(site, entity, **_kw):
        calls.append(("describe", entity))
        return {"name": entity, "rows": 3, "columns": []}

    monkeypatch.setattr(ss, "table_summaries", summaries)
    monkeypatch.setattr(ss, "describe_entity", describe)
    assert call("reader", "member", action="describe", site="shop", q="order")["tables"][0]["name"] == "orders"
    assert call("reader", "member", action="describe", site="shop", entity="orders")["table"]["rows"] == 3
    assert call("bob", "member", action="describe", site="shop")["success"] is False
    assert calls == [("summaries", "shop", "order"), ("describe", "orders")]


def test_app_actions_run_for_the_bound_person(fake_registry, monkeypatch):
    from hermes_cli import app_data

    seen = []

    async def describe(principal, **_kw):
        seen.append(("describe", principal.user_id))
        return [{"area": "todos", "rows": 2}]

    async def query(principal, areas, sql, **kw):
        seen.append(("query", principal.user_id, tuple(areas), sql, kw["max_rows"]))
        return {"columns": ["n"], "rows": [[2]], "row_count": 1, "truncated": False}

    monkeypatch.setattr(app_data, "describe", describe)
    monkeypatch.setattr(app_data, "query", query)
    assert call("reader", "member", action="app_describe")["areas"][0]["area"] == "todos"
    out = call("reader", "member", action="app_query", areas=["todos"], sql="SELECT 1", max_rows=7)
    assert out["rows"] == [[2]]
    assert seen == [("describe", "reader"), ("query", "reader", ("todos",), "SELECT 1", 7)]


def test_dictionary_actions(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary as dd

    app = dd.Source(id="s1", kind="app", profile="default", name="Aquarium data")
    levels = {"reader": "read", "editor": "propose", "boss": "manage"}
    proposed = []

    async def sync_sources(profile, **_kw):
        return [app]

    async def resolve_access(source, principal, **_kw):
        return levels.get(principal.user_id)

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": {"version": 3, "entries": {"tables": {"todos": {"meaning": "m"}}}},
                **({"draft": {"version": 4, "changed_tables": ["goals"]}} if draft else {})}

    async def propose(source, **kw):
        proposed.append(kw)
        return {"version": 4, "status": "draft", "changed_tables": ["todos"]}

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dd, "propose", propose)
    out = call("reader", "member", action="dictionary", source="app")
    assert out["approved"]["version"] == 3 and "draft" not in out
    # Aquarium's own draft can hold everyone's mined SQL: only managers see it.
    assert "draft" not in call("editor", "member", action="dictionary")
    assert call("boss", "member", action="dictionary")["draft"]["version"] == 4
    assert "not suggest" in call("reader", "member", action="propose_dictionary", source="app",
                                 tables={"todos": {}})["error"]
    assert "shared with you" in call("stranger", "member", action="dictionary", source="app")["error"]
    out = call("editor", "member", action="propose_dictionary", source="app",
               tables={"todos": {"meaning": "x"}}, origin="feedback")
    assert out["proposed"]["version"] == 4 and proposed[0]["origin"] == "feedback"
    assert proposed[0]["by"] == "editor"
    assert "origin must be" in call("editor", "member", action="propose_dictionary", source="app",
                                    tables={}, origin="design")["error"]


def test_dictionary_search_and_describe_ranking(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary as dd
    from hermes_cli import data_dictionary_search as dds
    from tests.hermes_cli.test_data_dictionary_search import big_dictionary

    app = dd.Source(id="s1", kind="app", profile="default", name="Aquarium data")
    shop = dd.Source(id="s2", kind="site", profile="default", name="shop", site_id=SITE.id)
    entries = big_dictionary()

    async def sync_sources(profile, **_kw):
        return [app, shop]

    async def resolve_access(source, principal, **_kw):
        return "read" if principal.user_id == "reader" else None

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": {"version": 3, "entries": entries}}

    async def table_summaries(site, *, q=None, names=None, **_kw):
        return [{"name": n} for n in names or []]

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dds, "get_embedder", lambda: None)
    monkeypatch.setattr(ss, "table_summaries", table_summaries)
    whole = call("reader", "member", action="dictionary", source="app")
    assert "index" in whole["approved"] and "entries" not in whole["approved"]
    assert "q=" in whole["note"]
    found = call("reader", "member", action="dictionary", source="app", q="refund rate", top_k=2)
    assert list(found["approved"]["entries"]["tables"])[0] == "refunds"
    assert found["approved"]["search"]["mode"] == "keyword"
    described = call("reader", "member", action="describe", site="shop", q="refund")
    assert described["tables"][0]["name"] == "refunds"
    assert call("stranger", "member", action="describe", site="shop", q="refund").get("success") is False


def test_check_answerable_reports_coverage_and_matches(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary as dd
    from hermes_cli import data_dictionary_search as dds
    from tests.hermes_cli.test_data_dictionary_search import big_dictionary

    app = dd.Source(id="s1", kind="app", profile="default", name="Aquarium data")
    entries = big_dictionary()

    async def sync_sources(profile, **_kw):
        return [app]

    async def resolve_access(source, principal, **_kw):
        return "read" if principal.user_id == "reader" else None

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": {"version": 3, "entries": entries}}

    async def catalog(source, q, **_kw):
        return [{"name": "stripe_sessions", "kind": "catalog_table"}]

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(dds, "get_embedder", lambda: None)
    monkeypatch.setattr(dds, "catalog_rank", catalog)

    out = call("reader", "member", action="check_answerable", source="app", q="refund orders")
    assert out["coverage"] == "covered"
    names = {m["name"]: m for m in out["matches"]}
    assert names["refunds"]["described"] is True and names["refunds"]["joins"]
    assert names["stripe_sessions"]["described"] is False
    assert "q=" in call("reader", "member", action="check_answerable", source="app")["error"]
    assert "shared with you" in call(
        "stranger", "member", action="check_answerable", source="app", q="x")["error"]


def test_suggest_joins_action(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary as dd
    from hermes_cli import data_engines as de
    from hermes_cli import dictionary_joins as dj

    app = dd.Source(id="s1", kind="app", profile="default", name="Aquarium data")
    calls = {}

    async def sync_sources(profile, **_kw):
        return [app]

    async def resolve_access(source, principal, **_kw):
        return {"reader": "read", "editor": "propose"}.get(principal.user_id)

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": None}

    async def adapter_for(source, principal, **_kw):
        return object()

    async def suggest(source, adapter, **kw):
        calls["suggest"] = kw
        return {"suggested": [{"from_table": "t", "from_col": "c", "to_table": "u",
                               "to_col": "id", "containment": 1.0, "confidence": "high"}],
                "rejected": []}

    async def emit(source, suggested, **kw):
        calls["emit"] = (suggested, kw)
        return {"approved": {"version": 2, "status": "approved"}}

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(de, "adapter_for", adapter_for)
    monkeypatch.setattr(dj, "suggest_joins", suggest)
    monkeypatch.setattr(dj, "emit_suggested", emit)

    out = call("editor", "member", action="suggest_joins", source="app")
    assert out["success"] and out["suggested"][0]["confidence"] == "high"
    assert out["approved"]["status"] == "approved"
    assert calls["suggest"]["verify"] is True
    assert calls["emit"][1]["by"] == "editor"
    denied = call("reader", "member", action="suggest_joins", source="app")
    assert "not suggest" in denied["error"]


def test_study_reads_named_tables_else_chosen_schemas_undescribed_first():
    found = [{"name": "dbo.a", "schema": "dbo"}, {"name": "dbo.b", "schema": "dbo"},
             {"name": "hr.c", "schema": "hr"}]
    names = lambda ts: [t["name"] for t in ts]  # noqa: E731
    assert names(tool.study_order(found, {"dbo.a"})) == ["dbo.b", "hr.c", "dbo.a"]
    assert names(tool.study_order(found, {"dbo.a"}, schemas=["dbo"])) == ["dbo.b", "dbo.a"]
    assert names(tool.study_order(found, set(), schemas=["dbo"], tables=["hr.c", "x"])) == ["hr.c"]


def test_dictionary_studies_an_undescribed_table_on_demand(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary as dd
    from hermes_cli import data_engines as de

    app = dd.Source(id="s1", kind="app", profile="default", name="Aquarium data")

    async def sync_sources(profile, **_kw):
        return [app]

    async def resolve_access(source, principal, **_kw):
        return "read"

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": {"version": 3, "entries": {"tables": {"todos": {"meaning": "m"}}}}}

    class Live:
        async def describe_table(self, name, samples=5):
            return {"name": name, "columns": [{"name": "id"}]}

    async def adapter_for(source, principal, **_kw):
        return Live()

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(de, "adapter_for", adapter_for)
    out = call("reader", "member", action="dictionary", source="app", entity="goals")
    assert out["approved"]["version"] == 3
    assert out["studied"]["name"] == "goals" and out["undescribed"] == ["goals"]
    assert "propose_dictionary" in out["next"]
    known = call("reader", "member", action="dictionary", source="app", entity="todos")
    assert "todos" in known["approved"]["entries"]["tables"] and "studied" not in known


def test_data_only_grantees_get_a_sites_structure_but_never_its_values(fake_registry, monkeypatch):
    """Data › Access shares the dictionary; a site's rows stay with Sites › Sharing."""
    from hermes_cli import data_dictionary as dd

    shop = dd.Source(id="s2", kind="site", profile="default", name="shop", site_id=SITE.id)
    sampled = []

    async def sync_sources(profile, **_kw):
        return [shop]

    async def resolve_access(source, principal, **_kw):
        return {"reader": "read", "datareader": "propose"}.get(principal.user_id)

    async def dictionary(source, *, draft=False, **_kw):
        return {"approved": None}

    async def get_site(site_id, **_kw):
        return SITE

    async def describe_entity(site, name, *, samples=5, **_kw):
        sampled.append(samples)
        return {"name": name, "rows": 3, "key": ["id"], "columns": [
            {"name": "email", "type": "text", "filled": 3, "distinct": 3,
             "common_values": [["ann@example.com", 1]] if samples else []}]}

    async def table_summaries(site, **_kw):
        return [{"name": "customers"}]

    monkeypatch.setattr(dd, "sync_sources", sync_sources)
    monkeypatch.setattr(dd, "resolve_access", resolve_access)
    monkeypatch.setattr(dd, "dictionary", dictionary)
    monkeypatch.setattr(ss, "get_site", get_site)
    monkeypatch.setattr(ss, "describe_entity", describe_entity)
    monkeypatch.setattr(ss, "table_summaries", table_summaries)

    for action in ("dictionary", "study"):
        out = call("datareader", "member", action=action, source="s2", entity="customers")
        table = out["studied"] if action == "dictionary" else out["tables"][0]
        assert "ann@example.com" not in json.dumps(out)
        assert table["columns"] == [{"name": "email", "type": "text"}]
        assert "rows" not in table and table["values_hidden"]
    assert sampled == [0, 0]
    # someone the site is shared with (Sites › Sharing) still sees its values
    out = call("reader", "member", action="dictionary", source="s2", entity="customers")
    assert out["studied"]["columns"][0]["common_values"] == [["ann@example.com", 1]]


def test_query_warns_on_names_the_dictionary_doesnt_know(fake_registry, monkeypatch):
    from hermes_cli import data_dictionary_search as dds

    async def known(source, **_kw):
        assert source == "site:shop"
        return {"orders", "customers"}

    async def bad_query(site, sql, *a, **kw):
        raise ss.SiteError('relation "ordrs" does not exist')

    monkeypatch.setattr(dds, "known_identifiers", known)
    out = call(
        "reader", "member", action="query", site="shop", sql="SELECT * FROM ordrs"
    )
    assert out["success"] is True
    assert out["unknown_names"] == [{"name": "ordrs", "suggestions": ["orders"]}]
    clean = call(
        "reader",
        "member",
        action="query",
        site="shop",
        sql="SELECT * FROM orders o JOIN customers c ON c.id = o.cid",
    )
    assert "unknown_names" not in clean
    monkeypatch.setattr(ss, "query", bad_query)
    failed = call(
        "reader", "member", action="query", site="shop", sql="SELECT * FROM ordrs"
    )
    assert failed["success"] is False
    assert failed["unknown_names"][0]["name"] == "ordrs"


@pytest.fixture
def admin_query_env(monkeypatch):
    """admin_query with the approval answer and the database call faked."""
    import tools.approval as approval
    from hermes_cli import app_admin_query as aq
    from hermes_cli.dashboard_auth import audit

    state = {"answer": {"approved": True, "outcome": "approved", "message": None},
             "asked": [], "ran": [], "audit": []}

    def ask(command, description, *, pattern_key):
        state["asked"].append((command, pattern_key))
        return state["answer"]

    async def query(principal, sql, *, max_rows=None, store=None):
        state["ran"].append((principal.user_id, sql, max_rows))
        return {"columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False,
                "schema": "app_prod", "ms": 3, "hidden": {"tables": ["credentials"], "columns": {}}}

    monkeypatch.setattr(approval, "request_one_time_approval", ask)
    monkeypatch.setattr(aq, "query", query)
    monkeypatch.setattr(audit, "audit_log", lambda event, **f: state["audit"].append((event.value, f)))
    state["listed"] = []

    async def listed(principal, **f):
        state["listed"].append((principal.user_id, f))

    from hermes_cli import data_dictionary as dd

    monkeypatch.setattr(dd, "log_admin_query", listed)
    return state


def test_admin_query_refuses_members_before_asking(admin_query_env):
    for role in ("member", "viewer"):
        out = call("reader", role, action="admin_query", sql="SELECT 1")
        assert not out["success"] and "owner or an admin" in out["error"]
    assert admin_query_env["asked"] == [] and admin_query_env["ran"] == []
    assert [(e, f["outcome"], f["role"]) for e, f in admin_query_env["audit"]] == [
        ("app_admin_query", "refused", "member"), ("app_admin_query", "refused", "viewer")]


def test_admin_query_asks_every_call_and_audits(admin_query_env):
    for role in ("owner", "admin"):
        out = call("boss", role, action="admin_query", sql="SELECT 1", max_rows=5)
        assert out["success"] and out["rows"] == [[1]] and out["hidden"]["tables"] == ["credentials"]
    assert len(admin_query_env["asked"]) == 2
    assert all(key == "site_db:admin_query" and "SELECT 1" in cmd for cmd, key in admin_query_env["asked"])
    assert admin_query_env["ran"] == [("boss", "SELECT 1", 5)] * 2
    assert [f["outcome"] for _, f in admin_query_env["audit"]] == ["ok", "ok"]
    assert all(f["user_id"] == "boss" and f["sql"] == "SELECT 1" for _, f in admin_query_env["audit"])


def test_admin_query_denied_never_runs(admin_query_env):
    admin_query_env["answer"] = {"approved": False, "outcome": "denied", "message": "BLOCKED: no"}
    out = call("boss", "owner", action="admin_query", sql="SELECT 1")
    assert not out["success"] and out["error"].startswith("BLOCKED")
    assert admin_query_env["ran"] == []
    assert [f["outcome"] for _, f in admin_query_env["audit"]] == ["denied"]


def test_admin_query_rejects_non_select_without_asking(admin_query_env):
    for sql in ("DELETE FROM tasks", "SELECT 1; SELECT 2", "SELECT set_config('hermes.principal_role', 'owner', true)"):
        out = call("boss", "owner", action="admin_query", sql=sql)
        assert not out["success"]
    assert admin_query_env["asked"] == [] and admin_query_env["ran"] == []
    assert {f["outcome"] for _, f in admin_query_env["audit"]} == {"invalid"}


def test_admin_query_audit_never_holds_a_secret(admin_query_env):
    secret = "sk-ant-api03-" + "z" * 40
    call("boss", "owner", action="admin_query", sql=f"SELECT '{secret}'")
    assert secret not in json.dumps(admin_query_env["audit"])


def test_admin_query_every_outcome_reaches_the_admin_list(admin_query_env):
    """Refused, invalid, denied and ran all land in the Admin queries list, redacted like the audit."""
    call("reader", "member", action="admin_query", sql="SELECT 1")
    call("boss", "owner", action="admin_query", sql="DELETE FROM tasks")
    call("boss", "owner", action="admin_query", sql="SELECT 1", max_rows=5)
    admin_query_env["answer"] = {"approved": False, "outcome": "denied", "message": "BLOCKED: no"}
    call("boss", "owner", action="admin_query", sql="SELECT 2")
    listed = admin_query_env["listed"]
    assert [(who, f["outcome"]) for who, f in listed] == [
        ("reader", "refused"), ("boss", "invalid"), ("boss", "ok"), ("boss", "denied")]
    assert [f["sql"] for _, f in listed] == [f["sql"] for _, f in admin_query_env["audit"]]
    assert listed[2][1]["rows"] == 1 and "owner or an admin" in listed[0][1]["reason"]


def test_admin_query_list_failure_never_breaks_the_query(admin_query_env, monkeypatch):
    from hermes_cli import data_dictionary as dd

    async def broken(*_a, **_kw):
        raise RuntimeError("table missing")

    monkeypatch.setattr(dd, "log_admin_query", broken)
    out = call("boss", "owner", action="admin_query", sql="SELECT 1")
    assert out["success"] and out["rows"] == [[1]]


def test_propose_dictionary_schema_matches_what_the_dictionary_accepts():
    """Models fill only the fields the schema names: it must name every one the
    validator reads, and keep table names and column names open."""
    from hermes_cli import data_dictionary as dd
    from tools.schema_sanitizer import sanitize_tool_schemas

    props = sanitize_tool_schemas([{"type": "function", "function": tool.SCHEMA}])[0][
        "function"]["parameters"]["properties"]
    entry = props["tables"]["additionalProperties"]
    assert set(entry["properties"]) == set(dd._TEXT) | set(dd._LISTS) | {"columns"}
    assert entry["properties"]["columns"]["additionalProperties"] == {"type": "string"}
    for key, fields in dd._LISTS.items():
        item = entry["properties"][key]["items"]
        assert list(item["properties"]) == [f for f, _ in fields]
        assert item["required"] == [fields[0][0]]
    sample = {f: "x" for f in entry["properties"] if f not in dd._LISTS and f != "columns"}
    sample.update(columns={"id": "row id"}, joins=[{"to": "t", "on": "a = b"}])
    assert dd.validate_entry("orders", sample)["columns"] == {"id": "row id"}
    term = props["glossary"]["items"]
    assert set(term["properties"]) == {"term", "definition"} and term["required"] == ["term"]
    assert dd.validate_glossary([{"term": "AOV", "definition": "average order value"}])
