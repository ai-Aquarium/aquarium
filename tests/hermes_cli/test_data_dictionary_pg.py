"""Data dictionary against a real Postgres: versions, approval, grants, site seeding.

Needs ``HERMES_TEST_SITE_PG_DSN`` (a disposable superuser address); skipped otherwise.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

import hermes_cli.data_dictionary as dd
import hermes_cli.data_dictionary_search as dds
import hermes_cli.data_engines as de
import hermes_cli.site_sources as ss
from hermes_cli.access import Principal

DSN = os.environ.get("HERMES_TEST_SITE_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")

ALICE = Principal(user_id="alice", display="Alice", role="member")
BOB = Principal(user_id="bob", display="Bob", role="member")
BOSS = Principal(user_id="boss", display="Boss", role="admin")
DESIGN = {
    "entities": [
        {
            "name": "orders",
            "kind": "variable",
            "reason": "Each order placed in the shop",
            "columns": [{"name": "order_no", "type": "text"}, {"name": "amount", "type": "number"}],
            "key": ["order_no"],
        }
    ]
}
ORDERS = {"meaning": "Orders placed in the shop", "row": "One order", "grain": "order",
          "columns": {"amount": "Total in HKD, refunds excluded"},
          "metrics": [{"name": "revenue", "definition": "sum(amount)"}]}
DESIGN_V2 = {
    "entities": [
        {
            "name": "orders",
            "kind": "variable",
            "reason": "Each order placed in the shop",
            "columns": [{"name": "order_no", "type": "text"}, {"name": "amount", "type": "number"},
                        {"name": "coupon", "type": "text"}],
            "key": ["order_no"],
        },
        {
            "name": "customers",
            "kind": "variable",
            "reason": "Each customer",
            "columns": [{"name": "id", "type": "number"}],
            "key": ["id"],
        },
    ]
}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "_role_secrets_path", lambda: tmp_path / "roles.json")
    monkeypatch.setattr(ss, "_registry_ready", set())
    monkeypatch.setattr(dd, "_ready", set())
    profile = f"p{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(ss, "current_profile", lambda: profile)
    ss.set_database(ss.SiteDatabase(DSN))
    site = run(ss.create_site(ALICE, {"name": f"t{uuid.uuid4().hex[:8]}", "base_url": "https://shop.example"}))
    yield profile, site
    ss.set_database(None)

    async def drop():
        import asyncpg

        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{site.schema_name}" CASCADE')
            for role in (site.writer_role, site.reader_role):
                await conn.execute(f"DROP OWNED BY {role}")
                await conn.execute(f"DROP ROLE IF EXISTS {role}")
            await conn.execute("DELETE FROM public.site_sources WHERE id = $1::uuid", site.id)
            await conn.execute("DELETE FROM public.data_sources WHERE profile = $1", profile)
        finally:
            await conn.close()

    run(drop())


def sources(principal, profile):
    return {s["kind"]: s for s in run(dd.list_sources(principal, profile))}


def test_site_source_seeds_from_approved_design(env):
    profile, site = env

    async def go():
        proposed = await ss.propose_design(site, DESIGN, None, by="alice")
        await ss.apply_design(site, proposed["version"], approved_by="alice")

    run(go())
    mine = sources(ALICE, profile)
    assert set(mine) == {"site"}  # the app source needs a grant
    assert mine["site"]["access"] == "manage" and mine["site"]["status"] == "approved"
    source = run(dd.get_source(mine["site"]["id"]))
    approved = run(dd.dictionary(source))["approved"]
    assert approved["entries"]["tables"]["orders"]["meaning"] == "Each order placed in the shop"
    assert approved["changes"][0]["origin"] == "design"
    assert sources(BOB, profile) == {}
    assert set(sources(BOSS, profile)) == {"app", "site"}


def test_schema_check_flags_drift_and_approve_rechecks(env):
    """A new approved design marks the dictionary stale; updating it clears the drift."""
    profile, site = env

    async def go():
        proposed = await ss.propose_design(site, DESIGN, None, by="alice")
        await ss.apply_design(site, proposed["version"], approved_by="alice")

    run(go())
    mine = sources(ALICE, profile)
    assert mine["site"]["schema_drift"] == []

    async def evolve():
        v2 = await ss.propose_design(site, DESIGN_V2, None, by="alice")
        await ss.apply_design(site, v2["version"], approved_by="alice")

    run(evolve())
    drift = {d["table"]: d for d in sources(ALICE, profile)["site"]["schema_drift"]}
    assert drift["orders"]["change"] == "columns"
    assert drift["orders"]["detail"]["added"] == ["coupon"]
    assert drift["customers"]["change"] == "added"

    # Served entries flag the stale table; undescribed new ones are in drift.
    source = run(dd.get_source(mine["site"]["id"]))
    found = run(dd.dictionary(source))
    assert {d["table"] for d in found["schema_drift"]} == {"orders", "customers"}
    assert found["approved"]["entries"]["tables"]["orders"]["stale"] is True

    # Proposing + approving updated entries re-checks and clears the drift.
    run(dd.propose(
        source,
        tables={
            "orders": {**ORDERS, "columns": {**ORDERS["columns"], "order_no": "Order number",
                                              "coupon": "Coupon code"}},
            "customers": {"meaning": "Each customer", "columns": {"id": "Customer id"}},
        },
        by="alice",
    ))
    run(dd.approve(source, 2, by="alice"))
    assert sources(ALICE, profile)["site"]["schema_drift"] == []
    assert run(dd.dictionary(run(dd.get_source(mine["site"]["id"]))))["approved"]["entries"]["tables"]["orders"].get("stale") is None


def test_draft_review_approve_and_restore(env):
    profile, _site = env
    app = run(dd.get_source(sources(BOSS, profile)["app"]["id"]))
    first = run(dd.propose(app, tables={"tasks": ORDERS}, by="boss"))
    assert first == {"version": 1, "status": "draft", "changed_tables": ["tasks"]}
    second = run(dd.propose(app, tables={"goals": {"meaning": "Goals"}}, origin="chat", by="bob"))
    assert second["version"] == 1 and second["changed_tables"] == ["goals", "tasks"]
    with pytest.raises(ss.SiteError, match="not the open draft"):
        run(dd.approve(app, 2, by="boss"))
    opened = run(dd.dictionary(app, draft=True))["draft"]["revision"]
    run(dd.propose(app, tables={"notes": {"meaning": "Notes"}}, origin="query_history", by="bob"))
    with pytest.raises(ss.SiteError, match="changed since you opened it") as changed:
        run(dd.approve(app, 1, reject=["goals"], by="boss", revision=opened))
    assert changed.value.status == 409
    seen = run(dd.dictionary(app, draft=True))["draft"]
    assert seen["revision"] != opened and "notes" in seen["changed_tables"]
    done = run(dd.approve(app, 1, reject=["goals", "notes"], by="boss", revision=seen["revision"]))
    assert done["changed_tables"] == ["tasks"]
    approved = run(dd.dictionary(app, draft=True))
    assert set(approved["approved"]["entries"]["tables"]) == {"tasks"} and approved["draft"] is None
    run(dd.propose(app, remove=["tasks"], by="boss"))
    run(dd.approve(app, 2, by="boss"))
    assert run(dd.dictionary(app))["approved"]["entries"]["tables"] == {}
    with pytest.raises(ss.SiteError, match="never approved"):
        run(dd.restore(app, 9, by="boss"))
    restored = run(dd.restore(app, 1, by="boss"))
    assert restored == {"version": 3, "status": "approved", "restored_from": 1}
    assert set(run(dd.dictionary(app))["approved"]["entries"]["tables"]) == {"tasks"}
    assert [v["status"] for v in run(dd.list_versions(app))] == ["approved", "superseded", "superseded"]


def test_rejecting_every_change_leaves_approved_alone(env):
    profile, _site = env
    app = run(dd.get_source(sources(BOSS, profile)["app"]["id"]))
    run(dd.propose(app, tables={"tasks": ORDERS}, by="boss"))
    assert run(dd.approve(app, 1, reject=["tasks"], by="boss"))["status"] == "rejected"
    assert run(dd.dictionary(app))["approved"] is None
    run(dd.propose(app, tables={"tasks": ORDERS}, by="boss"))
    assert run(dd.discard(app, by="boss")) is True
    assert run(dd.discard(app, by="boss")) is False


def test_grants_and_validation(env):
    profile, _site = env
    app_id = sources(BOSS, profile)["app"]["id"]
    run(dd.put_grant(app_id, "bob", "propose", by="boss"))
    app = run(dd.get_source(app_id))
    assert run(dd.resolve_access(app, BOB)) == "propose"
    assert sources(BOB, profile)["app"]["access"] == "propose"
    run(dd.put_grant(app_id, "bob", "read", by="boss"))
    assert run(dd.resolve_access(app, BOB)) == "read"
    assert run(dd.revoke_grant(app_id, "bob")) is True
    assert run(dd.resolve_access(app, BOB)) is None
    with pytest.raises(ss.SiteError, match="read or propose"):
        run(dd.put_grant(app_id, "bob", "admin", by="boss"))
    for bad in ({"Bad Name": {}}, {"tasks": {"meaning": "x" * 3000}}, {"tasks": {"metrics": [{}]}}):
        with pytest.raises(ss.SiteError):
            run(dd.propose(app, tables=bad, by="boss"))
    with pytest.raises(ss.SiteError, match="nothing to propose"):
        run(dd.propose(app, by="boss"))


def test_draft_of_aquariums_own_data_is_for_managers_only(env):
    profile, _site = env
    app_id = sources(BOSS, profile)["app"]["id"]
    run(dd.put_grant(app_id, "bob", "propose", by="boss"))
    app = run(dd.get_source(app_id))
    first = run(dd.propose(app, tables={"tasks": {"meaning": "Tasks", "grain": "task"}}, by="boss"))
    run(dd.approve(app, first["version"], by="boss"))
    mined = {"question": "Chan Tai Man's tasks", "sql": "select * from tasks where title = 'Chan Tai Man'"}
    run(dd.propose(app, tables={"tasks": {"meaning": "Tasks", "grain": "task", "examples": [mined]},
                                "goals": {"meaning": "Goals"}}, origin="query_history", by="boss"))
    assert sources(BOB, profile)["app"]["draft_version"] is None
    assert sources(BOSS, profile)["app"]["draft_version"] is not None
    assert not dd.sees_draft(app, run(dd.resolve_access(app, BOB)))
    assert dd.sees_draft(app, run(dd.resolve_access(app, BOSS)))
    # Bob edits the approved entry he sees; the pending examples survive and
    # he only hears about his own table.
    out = run(dd.propose(app, tables={"tasks": {"meaning": "Tasks people work on", "grain": "task"}},
                         by="bob", blind=True))
    assert out["changed_tables"] == ["tasks"]
    tasks = run(dd.dictionary(app, draft=True))["draft"]["entries"]["tables"]["tasks"]
    assert tasks["meaning"] == "Tasks people work on" and tasks["examples"] == [mined]
    # A confirmed answer lands as given, even when it restores the approved list.
    run(dd.approve(app, run(dd.dictionary(app, draft=True))["draft"]["version"], by="boss"))
    other = {"question": mined["question"], "sql": "select * from tasks"}
    run(dd.propose(app, tables={"tasks": {**tasks, "examples": [other]}}, by="boss"))
    out = run(dd.add_example(app, table="tasks", question=mined["question"], sql=mined["sql"],
                             by="bob", blind=True))
    assert out["changed_tables"] == []
    assert run(dd.dictionary(app, draft=True))["draft"]["entries"]["tables"]["tasks"]["examples"] == [mined]


def test_confirmed_answer_becomes_a_feedback_example(env):
    profile, _site = env
    app = run(dd.get_source(sources(BOSS, profile)["app"]["id"]))
    run(dd.propose(app, tables={"tasks": ORDERS}, by="boss"))
    run(dd.approve(app, 1, by="boss"))
    q, sql = "How many tasks are open?", "SELECT count(*) FROM tasks WHERE status = 'open'"
    out = run(dd.add_example(app, table="tasks", question=q, sql=sql, by="bob"))
    assert out["changed_tables"] == ["tasks"]
    run(dd.add_example(app, table="tasks", question=q, sql=sql, by="bob"))
    draft = run(dd.dictionary(app, draft=True))["draft"]
    entry = draft["entries"]["tables"]["tasks"]
    assert [e["question"] for e in entry["examples"]].count(q) == 1
    assert entry["meaning"] == ORDERS["meaning"]
    assert {c["origin"] for c in draft["changes"]} == {"feedback"}
    with pytest.raises(ss.SiteError):
        run(dd.add_example(app, table="tasks", question="", sql=sql, by="bob"))


def test_settings_connections_become_private_sources_with_drift(env, monkeypatch):
    """A Settings connection is its owner's source; grants share the dictionary, drift is checked."""
    import hermes_cli.data_engines as de

    profile, _site = env

    async def refs(principal):
        if principal.user_id != "alice":
            return []
        return [{"engine": "mssql", "name": "erp", "label": "ERP"}]

    live = {"dbo.orders": {"order_no", "amount"}}

    async def schema(source, db=None):
        assert source.owner_user_id == "alice" and source.connection_name == "erp"
        return {t: set(c) for t, c in live.items()}

    monkeypatch.setattr(de, "connection_refs", refs)
    monkeypatch.setattr(de, "source_schema", schema)
    mine = sources(ALICE, profile)
    erp = mine["connection"]
    assert (erp["engine"], erp["connection"], erp["ref"], erp["access"]) == (
        "mssql", "erp", "mssql:erp", "manage")
    assert sources(BOSS, profile)["connection"]["access"] == "read"
    assert "connection" not in sources(BOB, profile)
    # Listing again keeps one source per connection.
    assert sources(ALICE, profile)["connection"]["id"] == erp["id"]

    source = run(dd.get_source(erp["id"]))
    run(dd.propose(source, tables={"dbo.orders": {"meaning": "Orders",
                                                   "columns": {"order_no": "Order number",
                                                               "amount": "HKD"}}}, by="alice"))
    draft = run(dd.dictionary(source, draft=True))["draft"]
    run(dd.approve(source, draft["version"], by="alice"))
    assert run(dd.check_source(source)) == []
    checked = run(dd.get_source(erp["id"]))
    assert checked.schema_fingerprint == de.schema_fingerprint(live)

    live["dbo.orders"].add("coupon")
    live["dbo.customers"] = {"id"}
    drift = {d["table"]: d for d in run(dd.check_source(source))}
    assert drift["dbo.orders"]["detail"]["added"] == ["coupon"]
    assert drift["dbo.customers"]["change"] == "added"
    assert run(dd.get_source(erp["id"])).schema_fingerprint != checked.schema_fingerprint

    run(dd.put_grant(erp["id"], "bob", "read", by="alice"))
    assert sources(BOB, profile)["connection"]["access"] == "read"
    assert run(dd.resolve_access(source, BOSS)) == "read"

    # The schema check is the health check: a failure is recorded, then cleared.
    async def unreachable(source, db=None):
        raise de.EngineError("could not connect: timeout", 502)

    monkeypatch.setattr(de, "source_schema", unreachable)
    with pytest.raises(de.EngineError):
        run(dd.check_source(source))
    sick = run(dd.get_source(erp["id"])).view("manage")["health"]
    assert (sick["status"], sick["error"]) == ("failed", "could not connect: timeout")
    assert run(dd.schema_check_tick()) == 0  # checked under an hour ago: not again
    monkeypatch.setattr(de, "source_schema", schema)
    run(dd.check_source(source))
    assert run(dd.get_source(erp["id"])).view("manage")["health"]["status"] == "ok"
    assert run(dd.set_study_schemas(source, ["dbo", "dbo", " "])) == ["dbo"]
    assert run(dd.get_source(erp["id"])).study_schemas == ["dbo"]

    assert run(dd.delete_connection_source(profile, "mssql", "alice", "erp")) is True
    assert run(dd.get_source(erp["id"])) is None


def _logged(source_id):
    async def go():
        import asyncpg

        conn = await asyncpg.connect(DSN)
        try:
            return await conn.fetch(
                "SELECT principal, sql, ok, rows, dictionary_version FROM "
                "public.data_source_queries WHERE source_id = $1::uuid "
                "ORDER BY created_at, id",
                source_id,
            )
        finally:
            await conn.close()

    return [dict(r) for r in run(go())]


def test_every_query_is_logged(env, monkeypatch, tmp_path):
    """run_query records Sources and the "app"/"site:<slug>" labels alike."""
    import sqlite3

    from hermes_cli import db_connections

    profile, site = env
    db_file = tmp_path / "q.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE t (n int)")
    conn.close()
    monkeypatch.setattr(db_connections, "sqlite_roots", lambda: [tmp_path.resolve()])
    adapter = de.SqliteAdapter({"path": str(db_file)})

    src = run(dd.get_source(sources(ALICE, profile)["site"]["id"]))
    app_id = sources(BOSS, profile)["app"]["id"]
    run(
        de.run_query(
            src, adapter, ALICE, "SELECT COUNT(*) AS n FROM t", dictionary_version=3
        )
    )
    run(de.run_query(f"site:{site.slug}", adapter, ALICE, "SELECT 2 AS m"))
    run(de.run_query("app", adapter, BOSS, "SELECT 3 AS k"))
    with pytest.raises(de.EngineError):
        run(de.run_query(src, adapter, ALICE, "DELETE FROM t"))

    site_rows = _logged(src.id)
    assert [(r["ok"], r["sql"], r["principal"]) for r in site_rows] == [
        (True, "SELECT COUNT(*) AS n FROM t", "alice"),
        (True, "SELECT 2 AS m", "alice"),
        (False, None, "alice"),
    ]
    assert site_rows[0]["rows"] == 1 and site_rows[0]["dictionary_version"] == 3
    assert [r["sql"] for r in _logged(app_id)] == ["SELECT 3 AS k"]


def test_known_identifiers_come_from_the_index(env):
    profile, site = env
    source = run(dd.get_source(sources(ALICE, profile)["site"]["id"]))
    assert run(dds.known_identifiers(source)) == set()  # nothing indexed: stay silent
    run(dd.propose(source, tables={"orders": ORDERS}, by="alice"))
    run(dd.approve(source, 1, by="alice"))
    names = run(dds.known_identifiers(source))
    assert "orders" in names
    assert run(dds.known_identifiers(f"site:{site.slug}")) == names
    out = de.validate_identifiers("SELECT * FROM ordrs o JOIN orders x ON true", names)
    assert out == [{"name": "ordrs", "suggestions": ["orders"]}]


def test_admin_queries_listed_newest_first_filtered_and_kept_apart(env):
    """Admin queries go to their own table: listed per profile, by outcome, never to the mining log."""
    profile, _site = env

    async def go():
        async def logged():
            async with dd._Conn() as conn:
                return await conn.fetchval("SELECT count(*) FROM public.data_source_queries")

        before = await logged()
        for outcome, sql in (("refused", "SELECT 1"), ("ok", "SELECT 2"), ("denied", "SELECT 3"), ("timeout", "SELECT 4")):
            await dd.log_admin_query(BOSS, profile=profile, outcome=outcome, sql=sql, session_id="s1", rows=2)
        await dd.log_admin_query(BOSS, profile="other" + profile, outcome="ok", sql="SELECT 9")
        everything = await dd.admin_queries(profile)
        denied = await dd.admin_queries(profile, outcome="denied")
        older = await dd.admin_queries(profile, offset=3, limit=2)
        after = await logged()
        return everything, denied, older, before, after

    everything, denied, older, before, after = run(go())
    assert [q["sql"] for q in everything["queries"]] == ["SELECT 4", "SELECT 3", "SELECT 2", "SELECT 1"]
    assert everything["total"] == 4 and everything["queries"][0]["user_id"] == "boss"
    assert {q["outcome"] for q in denied["queries"]} == {"denied", "timeout"} and denied["total"] == 2
    assert [q["sql"] for q in older["queries"]] == ["SELECT 1"]
    assert before == after
    with pytest.raises(ss.SiteError):
        run(dd.admin_queries(profile, outcome="bogus"))
