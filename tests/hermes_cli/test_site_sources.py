"""site_sources: design validation, DDL generation, writer decisions, access (no DB)."""

from __future__ import annotations

import sys
import types
from datetime import datetime, timedelta, timezone
import asyncio
import json
from types import SimpleNamespace

import pytest

import hermes_cli.site_sources as ss

DESIGN = {
    "entities": [
        {
            "name": "about",
            "kind": "fixed",
            "columns": [{"name": "title", "type": "text"}, {"name": "body", "type": "text"}],
            "key": ["title"],
            "refresh": {"mode": "full"},
            "reason": "rarely changes",
        },
        {
            "name": "orders",
            "kind": "variable",
            "columns": [
                {"name": "order_no", "type": "text"},
                {"name": "amount", "type": "number"},
                {"name": "placed_at", "type": "timestamp"},
            ],
            "key": ["order_no"],
            "refresh": {"mode": "incremental", "cursor": "placed_at", "full_every": "P7D"},
        },
    ]
}


def site(**kw):
    base = dict(
        id="11111111-1111-1111-1111-111111111111",
        slug="shop",
        name="Shop",
        base_url="https://shop.example",
        owner_user_id="alice",
        profile="default",
        schema_name="site_shop",
        db_role="site_shop_rw",
    )
    base.update(kw)
    return ss.Site(**base)


# -- names --------------------------------------------------------------------


@pytest.mark.parametrize("raw,slug", [("My Shop!", "my_shop"), ("ACME-2", "acme_2"), ("9lives", "s_9lives")])
def test_normalize_slug(raw, slug):
    assert ss.normalize_slug(raw) == slug
    assert ss.schema_name(slug) == f"site_{slug}"
    assert ss.writer_role(slug) == f"site_{slug}_rw"
    assert ss.reader_role(slug) == f"site_{slug}_ro"


@pytest.mark.parametrize("bad", ["", "___", None])
def test_normalize_slug_refuses_empty(bad):
    with pytest.raises(ss.SiteError):
        ss.normalize_slug(bad)


# -- design validation --------------------------------------------------------


def test_validate_design_normalises():
    out = ss.validate_design(DESIGN)
    orders = out["entities"][1]
    assert orders["refresh"]["mode"] == "incremental"
    assert orders["key"] == ["order_no"]


@pytest.mark.parametrize(
    "entity,needle",
    [
        ({"name": "_runs", "kind": "variable", "columns": [{"name": "a"}], "key": ["a"]}, "entity name"),
        ({"name": "x", "kind": "maybe", "columns": [{"name": "a"}], "key": ["a"]}, "kind"),
        ({"name": "x", "kind": "variable", "columns": [{"name": "a"}], "key": []}, "needs a key"),
        ({"name": "x", "kind": "variable", "columns": [{"name": "a", "type": "money"}], "key": ["a"]}, "type"),
        ({"name": "x", "kind": "variable", "columns": [{"name": "a; drop"}], "key": ["a"]}, "column name"),
        ({"name": "x", "kind": "fixed", "columns": [{"name": "a"}], "refresh": {"mode": "incremental"}}, "fixed"),
        ({"name": "x", "kind": "variable", "columns": [{"name": "a"}], "key": ["a"], "refresh": {"cursor": "z"}}, "cursor"),
    ],
)
def test_validate_design_refuses(entity, needle):
    with pytest.raises(ss.SiteError, match=needle):
        ss.validate_design({"entities": [entity]})


# -- DDL ------------------------------------------------------------------------


def test_meta_ddl_creates_every_meta_table():
    sql = "\n".join(ss.meta_ddl("site_shop"))
    assert 'CREATE SCHEMA IF NOT EXISTS "site_shop"' in sql
    for table in ss.META_TABLES:
        assert f'"site_shop".{table}' in sql
    assert "'insert', 'update', 'remove', 'restore', 'version'" in sql


def test_design_ddl_new_schema_creates_variable_tables_only():
    stmts = ss.design_ddl("site_shop", DESIGN, {})
    creates = [s for s in stmts if s.startswith("CREATE TABLE")]
    assert len(creates) == 1 and '"site_shop"."orders"' in creates[0]
    for std, _ in ss.STANDARD_COLUMNS:
        assert f'"{std}"' in creates[0]
    assert '"amount" numeric' in creates[0] and '"placed_at" timestamptz' in creates[0]
    assert not any("about" in s for s in stmts)


def _existing():
    cols = {n: t.split()[0] for n, t in ss.STANDARD_COLUMNS}
    cols.update(order_no="text", amount="numeric", placed_at="timestamptz", legacy="text")
    return {"orders": cols}


def test_design_ddl_is_additive():
    design = {"entities": [dict(DESIGN["entities"][1])]}
    design["entities"][0]["columns"] = DESIGN["entities"][1]["columns"] + [{"name": "status", "type": "text"}]
    stmts = ss.design_ddl("site_shop", design, _existing())
    assert stmts == ['ALTER TABLE "site_shop"."orders" ADD COLUMN "status" text']
    assert not any("DROP" in s.upper() for s in stmts)


def test_design_ddl_unchanged_is_a_no_op():
    assert ss.design_ddl("site_shop", DESIGN, _existing()) == []


def test_design_ddl_never_retypes():
    design = {"entities": [dict(DESIGN["entities"][1])]}
    design["entities"][0]["columns"] = [
        {"name": "order_no", "type": "text"},
        {"name": "amount", "type": "text"},
        {"name": "placed_at", "type": "timestamp"},
    ]
    with pytest.raises(ss.DesignConflict, match="never retyped"):
        ss.design_ddl("site_shop", design, _existing())


def test_design_ddl_refuses_foreign_table():
    with pytest.raises(ss.DesignConflict, match="not a site table"):
        ss.design_ddl("site_shop", DESIGN, {"orders": {"order_no": "text"}})


def test_role_grants_stay_in_the_schema():
    stmts = ss.role_grant_sql("site_shop", rw="site_shop_rw", ro="site_shop_ro")
    assert all('"site_shop"' in s for s in stmts)
    joined = " ".join(stmts)
    assert "DELETE" not in joined and "TRUNCATE" not in joined
    ro = [s for s in stmts if s.endswith("site_shop_ro") and "TABLES" in s]
    assert ro and all("GRANT SELECT ON" in s for s in ro)


# -- writer decisions ---------------------------------------------------------


def test_decide_upsert():
    h = ss.content_hash({"a": 1})
    assert ss.decide_upsert(None, h) == "insert"
    assert ss.decide_upsert({"_hash": h, "_removed_at": None}, h) is None
    assert ss.decide_upsert({"_hash": "old", "_removed_at": None}, h) == "update"
    assert ss.decide_upsert({"_hash": h, "_removed_at": datetime.now()}, h) == "restore"


def test_decide_fixed():
    h = ss.content_hash({"a": 1})
    assert ss.decide_fixed(None, h) == "insert"
    assert ss.decide_fixed({"content_hash": h, "valid_to": None}, h) is None
    assert ss.decide_fixed({"content_hash": "x", "valid_to": None}, h) == "version"
    assert ss.decide_fixed({"content_hash": h, "valid_to": datetime.now()}, h) == "restore"


def test_content_hash_ignores_key_order():
    assert ss.content_hash({"a": 1, "b": 2}) == ss.content_hash({"b": 2, "a": 1})


def test_record_key():
    spec = {"name": "orders", "key": ["order_no"]}
    assert ss.record_key(spec, {"order_no": " A1 "}) == "A1"
    with pytest.raises(ss.SiteError):
        ss.record_key(spec, {"order_no": ""})


@pytest.mark.parametrize(
    "value,kind,out",
    [("12", "integer", 12), ("1,234.50", "number", None), ("yes", "boolean", True), ("", "text", None)],
)
def test_coerce(value, kind, out):
    got = ss.coerce(value, kind)
    if out is None and value:
        assert got is not None
    else:
        assert got == out


def test_naive_timestamps_use_the_design_timezone():
    hk = ss.design_zone({"timezone": "Asia/Hong_Kong"})
    utc = timezone.utc
    assert ss.design_zone({}) is utc
    assert ss.coerce("2026-11-11T09:30:00", "timestamp", hk).astimezone(utc) == datetime(2026, 11, 11, 1, 30, tzinfo=utc)
    assert ss.coerce(datetime(2026, 11, 11, 9, 30), "timestamptz", hk).astimezone(utc).hour == 1
    # Values that carry an offset keep it; the default stays UTC.
    assert ss.coerce("2026-11-11T09:30:00Z", "timestamp", hk) == datetime(2026, 11, 11, 9, 30, tzinfo=utc)
    assert ss.coerce("2026-11-11T09:30:00+02:00", "timestamp", hk).astimezone(utc).hour == 7
    assert ss.coerce("2026-11-11T09:30:00", "timestamp") == datetime(2026, 11, 11, 9, 30, tzinfo=utc)
    # DST zones resolve per date.
    ny = ss.design_zone({"timezone": "America/New_York"})
    assert ss.coerce("2026-07-01T12:00:00", "timestamp", ny).astimezone(utc).hour == 16
    assert ss.coerce("2026-12-01T12:00:00", "timestamp", ny).astimezone(utc).hour == 17


@pytest.mark.parametrize("zone", ["HKT", "", 8, "Not/AZone"])
def test_validate_design_rejects_a_bad_timezone(zone):
    design = {"timezone": zone, "entities": [{"name": "about", "kind": "fixed", "columns": []}]}
    with pytest.raises(ss.SiteError, match="IANA"):
        ss.validate_design(design)


def test_validate_design_keeps_a_valid_timezone():
    design = {"timezone": "Asia/Hong_Kong", "entities": [{"name": "about", "kind": "fixed", "columns": []}]}
    assert ss.validate_design(design)["timezone"] == "Asia/Hong_Kong"


# -- refresh planning ---------------------------------------------------------


def test_plan_modes_full_every_and_fixed():
    now = datetime(2026, 11, 10, tzinfo=timezone.utc)
    modes = ss.plan_modes(DESIGN, requested_entities=None, requested_mode=None,
                          default_mode="incremental", last_full={"orders": now - timedelta(days=1)}, now=now)
    assert modes == {"about": "full", "orders": "incremental"}
    modes = ss.plan_modes(DESIGN, requested_entities=["orders"], requested_mode=None,
                          default_mode="incremental", last_full={"orders": now - timedelta(days=8)}, now=now)
    assert modes == {"orders": "full"}
    modes = ss.plan_modes(DESIGN, requested_entities=None, requested_mode="incremental",
                          default_mode="full", last_full={}, now=now)
    assert modes["about"] == "full"
    with pytest.raises(ss.SiteError, match="unknown"):
        ss.plan_modes(DESIGN, requested_entities=["nope"], requested_mode=None,
                      default_mode="full", last_full={})


def test_recipe_runner_import_guard(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", None)
    with pytest.raises(ss.SiteError) as err:
        ss._recipe_runner()
    assert err.value.status == 503
    fake = types.ModuleType("hermes_cli.site_recipe_runner")
    fake.run_recipe = lambda *a, **k: iter(())
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", fake)
    import hermes_cli

    monkeypatch.setattr(hermes_cli, "site_recipe_runner", fake, raising=False)
    assert ss._recipe_runner() is fake.run_recipe


def test_check_recipe_refuses_mutating_steps(monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", None)
    ok = {"entities": {"orders": {"steps": [{"action": "click", "selector": "a.next-page"}]}}}
    assert ss.check_recipe(ok) == ok
    bad = {"entities": {"orders": {"steps": [{"action": "click", "text": "Delete order"}]}}}
    with pytest.raises(ss.SiteError, match="forbidden"):
        ss.check_recipe(bad)


# -- read-only query guard ------------------------------------------------------


@pytest.mark.parametrize("sql", ["SELECT * FROM orders", "with t as (select 1) select * from t", "select 1;"])
def test_check_select_accepts(sql):
    assert ss.check_select(sql)


@pytest.mark.parametrize("sql", ["DELETE FROM orders", "select 1; drop table orders", "", "update orders set a=1"])
def test_check_select_refuses(sql):
    with pytest.raises(ss.SiteError):
        ss.check_select(sql)


# -- access -------------------------------------------------------------------


def P(user_id, role):
    return SimpleNamespace(user_id=user_id, role=role)


def test_access_level():
    s = site()
    assert ss.access_level(s, P("zed", "owner"), None) == "admin"
    assert ss.access_level(s, P("adam", "admin"), None) == "admin"
    assert ss.access_level(s, P("alice", "member"), None) == "admin"
    assert ss.access_level(s, P("bob", "member"), "read") == "read"
    assert ss.access_level(s, P("bob", "member"), "admin") == "admin"
    assert ss.access_level(s, P("carol", "viewer"), None) is None
    assert ss.access_level(s, None, "admin") is None


def test_create_roles_default_and_set():
    assert ss.create_roles({}) == ["owner", "admin"]
    cfg = {}
    assert ss.set_create_roles(cfg, ["member"]) == ["owner", "member"]
    assert cfg == {"sites": {"create_roles": ["owner", "member"]}}
    assert ss.can_create(P("m", "member"), cfg)
    assert not ss.can_create(P("v", "viewer"), cfg)
    assert not ss.can_create(P("m", "member"), {})
    with pytest.raises(ss.SiteError):
        ss.set_create_roles(cfg, ["root"])


def test_site_view_never_has_credentials():
    view = site(credential_ref="site-login/abc").view("read")
    assert view["login_saved"] is True and view["access"] == "read"
    assert not any("password" in k for k in view)


# -- export ---------------------------------------------------------------------


def test_csv_neutralises_formulas():
    data = ss.to_csv(["a", "b"], [["=HYPERLINK(1)", "plain"], ["+1", None]]).decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in data and "'+1" in data and "plain" in data


def test_xlsx_roundtrip():
    openpyxl = pytest.importorskip("openpyxl")
    import io

    data = ss.to_xlsx(["a", "b"], [["=1+1", 2]], title="orders")
    wb = openpyxl.load_workbook(io.BytesIO(data))
    ws = wb.active
    assert [c.value for c in ws[1]] == ["a", "b"]
    assert ws.cell(2, 1).value == "'=1+1" and ws.cell(2, 2).value == 2


def test_role_dsn_keeps_supavisor_tenant():
    dsn = ss.role_dsn("postgresql://postgres.tenant:pw@db.example:6543/postgres", "site_shop_ro", "p@ss")
    assert dsn == "postgresql://site_shop_ro.tenant:p%40ss@db.example:6543/postgres"
    assert ss.role_dsn("postgres://app:x@h/db", "r", "s") == "postgres://r:s@h/db"


def test_plan_modes_recipe_always_full():
    recipe = {"entities": {"orders": {"mode": "full", "steps": []}}}
    modes = ss.plan_modes(DESIGN, requested_entities=["orders"], requested_mode=None,
                          default_mode="incremental", last_full={"orders": datetime.now(timezone.utc)},
                          recipe=recipe)
    assert modes == {"orders": "full"}
    assert ss.recipe_entity(recipe, "orders")["mode"] == "full"
    assert ss.recipe_entity({"entities": [{"name": "x", "mode": "full"}]}, "x")["mode"] == "full"
    assert ss.recipe_entity(None, "x") == {}


def test_new_report_only_when_runner_takes_one(monkeypatch):
    mod = types.ModuleType("fake_runner_mod")

    class RunReport:
        def __init__(self):
            self.pages = 0

    def with_report(recipe, credential, *, entities=None, mode, cursors, report=None):
        return iter(())

    def without(recipe, credential, *, entities=None, mode, cursors):
        return iter(())

    for fn in (with_report, without):
        fn.__module__ = "fake_runner_mod"
    mod.RunReport = RunReport
    monkeypatch.setitem(sys.modules, "fake_runner_mod", mod)
    assert isinstance(ss._new_report(with_report), RunReport)
    assert ss._new_report(without) is None


def test_merge_report_sums_over_groups():
    into = {}
    ss._merge_report(into, {"pages": 2, "rows": {"a": 3}, "full_entities": ["a"], "cursors": {"a": 1}})
    ss._merge_report(into, {"pages": 1, "rows": {"a": 1, "b": 2}, "failed": {"b": "x"}})
    assert into["pages"] == 3 and into["rows"] == {"a": 4, "b": 2}
    assert into["full_entities"] == ["a"] and into["failed"] == {"b": "x"} and into["cursors"] == {"a": 1}


def test_consume_keeps_the_runner_on_one_thread():
    """Sync Playwright breaks if a later batch is pulled on another thread."""
    import asyncio
    import threading

    threads: list = []

    def runner():
        try:
            for i in range(ss._BATCH * 3 + 7):
                threads.append(threading.get_ident())
                yield ("orders", "variable", str(i), {"order_no": str(i)})
        finally:
            threads.append(threading.get_ident())

    stored: list = []

    class Writer:
        entities = {"orders": {"kind": "variable"}}

        async def upsert(self, entity, records):
            stored.extend(records)

    run = ss.SiteRun(id="r", mode="full", trigger="schedule")

    async def main():
        # A busy default pool would hand later batches to other threads.
        busy = [asyncio.to_thread(threading.Event().wait, 0.05) for _ in range(8)]
        await asyncio.gather(ss._consume(Writer(), run, runner(), {"orders"}), *busy)

    asyncio.run(main())
    assert len(stored) == ss._BATCH * 3 + 7
    assert len(set(threads)) == 1 and threads[0] != threading.get_ident()


# -- refresh lifecycle (fake connections) -------------------------------------


class _Conn:
    def __init__(self, name, log):
        self.name, self.log, self.closed = name, log, False

    async def fetchval(self, sql, *args):
        return True if "pg_try_advisory_lock" in sql else None

    async def fetch(self, sql, *args):
        return []

    async def execute(self, sql, *args):
        self.log.append((self.name, sql, args))
        return "UPDATE 0"

    async def close(self):
        self.closed = True

    def transaction(self):
        import contextlib

        return contextlib.nullcontext()


class _Db:
    def __init__(self):
        self.log: list = []
        self.lock = _Conn("lock", self.log)
        self.writer = _Conn("writer", self.log)

    async def provisioner(self):
        return self.lock

    async def restricted(self, site, write=False):
        return self.writer

    def finished(self):
        """The status/error the run was closed with, or None while it is open."""
        for name, sql, args in self.log:
            if name == "writer" and sql.startswith("UPDATE _runs SET finished_at"):
                return args[1], args[7]
        return None

    def released(self):
        unlocked = any(n == "lock" and "pg_advisory_unlock" in sql for n, sql, _ in self.log)
        return unlocked and self.lock.closed and self.writer.closed


def _refresh_world(monkeypatch, runner):
    import threading

    seen = {}

    async def approved(_site, db=None):
        return 1, DESIGN, {"entities": {"about": {"steps": []}, "orders": {"steps": []}}}

    async def none(*_a, **_k):
        return {}

    async def login(_site, _login=None):
        from hermes_constants import get_hermes_home_override

        seen["home"] = get_hermes_home_override()
        seen["thread"] = threading.current_thread().name
        return None

    monkeypatch.setattr(ss, "approved_design", approved)
    monkeypatch.setattr(ss, "_last_full_by_entity", none)
    monkeypatch.setattr(ss, "_cursors", none)
    monkeypatch.setattr(ss, "load_login", login)
    monkeypatch.setattr(ss, "_recipe_runner", lambda: runner)
    return seen


def _wait_for(check, timeout=10.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_refresh_outlives_the_short_lived_loop_that_started_it(monkeypatch, tmp_path):
    """An agent tool's loop is closed (pending tasks cancelled) right after the call returns."""
    import asyncio
    import threading

    from hermes_constants import reset_hermes_home_override, set_hermes_home_override

    release = threading.Event()

    def runner(recipe, credential, *, entities=None, mode, cursors):
        release.wait(10)
        return
        yield

    seen = _refresh_world(monkeypatch, runner)
    db = _Db()

    loop = asyncio.new_event_loop()
    token = set_hermes_home_override(tmp_path / "profiles" / "ops")
    try:
        view = loop.run_until_complete(ss.start_refresh(site(), trigger="agent", db=db))
    finally:
        reset_hermes_home_override(token)
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.close()
    assert view["status"] == "running" and db.finished() is None

    release.set()
    assert _wait_for(lambda: db.finished() is not None and db.released())
    assert db.finished() == ("ok", None)
    # The caller's profile scoping travelled with the refresh onto its own loop.
    assert seen["home"] == str(tmp_path / "profiles" / "ops")
    assert seen["thread"] != threading.current_thread().name


def test_cancelled_refresh_closes_the_run_and_releases_the_lock(monkeypatch):
    import asyncio
    import threading

    started, release = threading.Event(), threading.Event()

    def runner(recipe, credential, *, entities=None, mode, cursors):
        started.set()
        release.wait(10)
        return
        yield

    _refresh_world(monkeypatch, runner)
    db = _Db()

    async def main():
        task = asyncio.create_task(ss.start_refresh(site(), trigger="manual", wait=True, db=db))
        await asyncio.to_thread(started.wait, 10)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert db.finished() == ("error", ss.CANCELLED_RUN_ERROR)
    assert db.released()


# -- saved browser sessions (Sign in with live browser) ----------------------


class _SessionStore:
    def __init__(self):
        self.rows = {}

    async def get(self, principal, provider, name):
        row = self.rows.get((principal.user_id, provider, name))
        return SimpleNamespace(owner_user_id=principal.user_id, payload=dict(row)) if row else None

    async def put(self, principal, *, provider, name, kind, payload, visibility):
        assert kind == ss.SESSION_KIND and visibility == principal.private_visibility
        self.rows[(principal.user_id, provider, name)] = dict(payload)


@pytest.fixture
def session_store(monkeypatch):
    import hermes_cli.credential_store as cs

    store = _SessionStore()
    waits = []
    monkeypatch.setattr(cs, "default_credential_store", lambda: store)

    async def raise_wait(site, login=None):
        waits.append(("raise", site.id))

    async def settle_wait(site, principal, login=None):
        waits.append(("settle", principal.user_id))

    monkeypatch.setattr(ss, "_raise_session_wait", raise_wait)
    monkeypatch.setattr(ss, "_settle_session_wait", settle_wait)
    store.waits = waits
    return store


def _owned_site():
    return ss.Site(id="s1", slug="shop", name="Shop", base_url="https://shop.example", owner_user_id="alice",
                   profile="default", status="active", schema_name="site_shop", db_role="site_shop_rw")


def test_a_saved_session_belongs_to_the_owner_and_feeds_refreshes(session_store, monkeypatch):
    site = _owned_site()
    state = {"cookies": [{"name": "sid", "value": "v"}], "origins": []}
    with pytest.raises(ss.SiteError) as err:
        asyncio.run(ss.save_session(SimpleNamespace(user_id="mallory"), site, state))
    assert err.value.status == 403 and not session_store.rows
    with pytest.raises(ss.SiteError):
        asyncio.run(ss.save_session(SimpleNamespace(user_id="alice"), site, {"cookies": []}))
    asyncio.run(ss.save_session(SimpleNamespace(user_id="alice"), site, state))
    assert list(session_store.rows) == [("alice", ss.SESSION_PROVIDER, "shop")]
    assert session_store.waits == [("settle", "alice")]

    async def login(_site, _login=None):
        return {"username": "u", "password": "p"}

    monkeypatch.setattr(ss, "load_login", login)
    cred = asyncio.run(ss.run_credential(site))
    assert cred["username"] == "u" and json.loads(cred["session_state"]) == state
    info = asyncio.run(ss.session_info(site))
    assert info["saved_at"] and info["expired_at"] is None and "storage_state" not in info


def test_an_expired_session_raises_needs_you_and_a_good_run_clears_it(session_store):
    site = _owned_site()
    asyncio.run(ss.save_session(SimpleNamespace(user_id="alice"), site, {"cookies": [{"name": "a"}]}))
    asyncio.run(ss.note_session_checked(site, expired=True))
    assert asyncio.run(ss.session_info(site))["expired_at"]
    assert ("raise", "s1") in session_store.waits
    asyncio.run(ss.note_session_checked(site, expired=False))
    assert asyncio.run(ss.session_info(site))["expired_at"] is None


def test_a_per_login_design_leads_every_key_with_the_login_column():
    design = ss.validate_design({"per_login": True, "entities": [
        {"name": "orders", "kind": "variable", "columns": [{"name": "id", "type": "text"}], "key": ["id"]},
        {"name": "about", "kind": "fixed", "columns": [{"name": "body", "type": "text"}]},
    ]})
    orders, about = design["entities"]
    assert orders["columns"][0] == {"name": "login", "type": "text"} and orders["key"] == ["login", "id"]
    assert about["key"] == ["login"]
    assert ss.validate_design(design) == design  # stable when validated again
    with pytest.raises(ss.SiteError):
        ss.validate_design({"per_login": True, "entities": [
            {"name": "orders", "kind": "variable", "columns": [{"name": "id"}, {"name": "login", "type": "int"}],
             "key": ["id"]}]})
    with pytest.raises(ss.SiteError):
        ss.validate_design({"per_login": True, "entities": [
            {"name": "orders", "kind": "variable", "columns": [{"name": "id"}]}]})


def test_full_loads_and_cursors_are_scoped_to_their_login():
    assert ss._full_by_entity(["orders@a", "orders@b", "about"]) == {"orders": ["a", "b"], "about": None}
    assert ss._full_by_entity(["orders", "orders@a"]) == {"orders": None}
    failed = {"orders@b", "*@c"}
    entities = {"orders": {}}
    assert ss._cursor_kept("orders@a", entities, failed)
    assert not ss._cursor_kept("orders@b", entities, failed)
    assert not ss._cursor_kept("orders@c", entities, failed)
    assert not ss._cursor_kept("gone@a", entities, failed)
    assert ss._seen_for({"a|1"}, ["a"]) and not ss._seen_for({"a|1"}, ["b"])


class _LoginStore(_SessionStore):
    async def put(self, principal, *, provider, name, kind, payload, visibility):
        from hermes_cli.credential_store import validate_payload

        validate_payload(kind, payload)
        self.rows[(principal.user_id, provider, name)] = dict(payload)

    async def delete(self, principal, provider, name):
        return self.rows.pop((principal.user_id, provider, name), None) is not None


def test_named_logins_keep_their_own_api_token_and_session(monkeypatch):
    import hermes_cli.credential_store as cs

    store = _LoginStore()
    monkeypatch.setattr(cs, "default_credential_store", lambda: store)

    async def stored(site, logins, db, **_kw):
        site.logins = logins

    monkeypatch.setattr(ss, "_store_logins", stored)
    site = _owned_site()
    alice = SimpleNamespace(user_id="alice", private_visibility="private")
    with pytest.raises(ss.SiteError) as err:
        asyncio.run(ss.add_login(SimpleNamespace(user_id="mallory"), site, {"name": "prime"}))
    assert err.value.status == 403
    for bad in ("1x", "a b", "x-y", "x" * 40):
        with pytest.raises(ss.SiteError):
            asyncio.run(ss.add_login(alice, site, {"name": bad}))
    asyncio.run(ss.add_login(alice, site, {"name": "prime", "label": "PRIME", "api_token": "tok-1"}))
    asyncio.run(ss.add_login(alice, site, {"name": "dunare"}))
    with pytest.raises(ss.SiteError):
        asyncio.run(ss.add_login(alice, site, {"name": "prime"}))
    assert ("alice", ss.CREDENTIAL_PROVIDER, "shop~prime") in store.rows
    with pytest.raises(ss.SiteError):  # neither a password nor a token
        asyncio.run(ss.update_login(alice, site, "dunare", {"username": "u"}))
    asyncio.run(ss.update_login(alice, site, "dunare", {"api_token": "tok-2", "label": "DUNARE"}))
    assert asyncio.run(ss.run_credential(site, "dunare"))["api_token"] == "tok-2"
    assert asyncio.run(ss.run_credential(site))["api_token"] == "tok-1"  # first login by default
    with pytest.raises(ss.SiteError):
        asyncio.run(ss.run_credential(site, "nobody"))
    statuses = asyncio.run(ss.login_statuses(site))
    assert [(s["name"], s["label"], s["api_token_saved"]) for s in statuses] == [
        ("prime", "PRIME", True), ("dunare", "DUNARE", True)]
    assert "tok-" not in json.dumps(statuses)
    asyncio.run(ss.remove_login(alice, site, "prime"))
    assert site.login_names == ["dunare"] and ("alice", ss.CREDENTIAL_PROVIDER, "shop~prime") not in store.rows


def _legacy_login_env(monkeypatch):
    import hermes_cli.credential_store as cs

    store = _LoginStore()
    monkeypatch.setattr(cs, "default_credential_store", lambda: store)
    calls = []

    async def stored(site, logins, db, clear_credential_ref=False):
        site.logins = logins
        calls.append(clear_credential_ref)
        if clear_credential_ref:
            site.credential_ref = None

    monkeypatch.setattr(ss, "_store_logins", stored)
    site = _owned_site()
    site.credential_ref = "site-login/shop"
    alice = SimpleNamespace(user_id="alice", private_visibility="private")
    store.rows[("alice", ss.CREDENTIAL_PROVIDER, "shop")] = {"username": "u", "password": "p"}
    store.rows[("alice", ss.SESSION_PROVIDER, "shop")] = {"storage_state": {"cookies": []}, "saved_at": "t1"}
    return store, site, alice, calls


def test_a_pre_multi_login_site_lists_its_saved_login_as_main(monkeypatch):
    store, site, _alice, _calls = _legacy_login_env(monkeypatch)
    [row] = asyncio.run(ss.login_statuses(site))
    assert row["name"] == "main" and row["unnamed"] is True and row["password_saved"] is True
    assert row["session"] == {"saved_at": "t1", "checked_at": None, "expired_at": None}
    assert site.logins == []  # listing changes nothing
    del store.rows[("alice", ss.CREDENTIAL_PROVIDER, "shop")], store.rows[("alice", ss.SESSION_PROVIDER, "shop")]
    site.credential_ref = None
    assert asyncio.run(ss.login_statuses(site)) == []


def test_adding_a_login_keeps_the_original_one_as_main_and_first(monkeypatch):
    store, site, alice, calls = _legacy_login_env(monkeypatch)
    asyncio.run(ss.add_login(alice, site, {"name": "second", "api_token": "tok"}))
    assert site.login_names == ["main", "second"] and site.credential_ref is None and calls[0] is True
    assert ("alice", ss.CREDENTIAL_PROVIDER, "shop") not in store.rows
    assert ("alice", ss.SESSION_PROVIDER, "shop") not in store.rows
    credential = asyncio.run(ss.run_credential(site))  # refreshes still start with the original login
    assert credential["login"] == "main" and credential["username"] == "u"
    assert credential["session_state"] == {"cookies": []}
    assert "unnamed" not in json.dumps(asyncio.run(ss.login_statuses(site)))


def test_a_new_login_called_main_leaves_the_original_as_original(monkeypatch):
    _store, site, alice, _calls = _legacy_login_env(monkeypatch)
    asyncio.run(ss.add_login(alice, site, {"name": "main", "api_token": "tok"}))
    assert site.login_names == ["original", "main"]


def test_editing_main_on_a_pre_multi_login_site_names_it_first(monkeypatch):
    store, site, alice, _calls = _legacy_login_env(monkeypatch)
    asyncio.run(ss.update_login(alice, site, "main", {"label": "Shop admin"}))
    assert site.logins == [{"name": "main", "label": "Shop admin"}]
    assert store.rows[("alice", ss.CREDENTIAL_PROVIDER, "shop~main")]["username"] == "u"
    with pytest.raises(ss.SiteError):
        asyncio.run(ss.update_login(SimpleNamespace(user_id="mallory"), site, "main", {"label": "x"}))


def test_a_site_without_a_saved_login_adds_logins_as_before(monkeypatch):
    store, site, alice, _calls = _legacy_login_env(monkeypatch)
    store.rows.clear()
    site.credential_ref = None
    asyncio.run(ss.add_login(alice, site, {"name": "prime"}))
    assert site.login_names == ["prime"]


def _scheduled(status, *, ago=timedelta(hours=2), **detail):
    now = datetime(2026, 12, 6, 17, 0, tzinfo=timezone.utc)
    return {"id": "r1", "status": status, "finished_at": None if status == "running" else now - ago,
            "detail": detail or None}, now


def test_follow_up_reruns_only_the_failed_entities_of_a_partial_scheduled_run():
    last, now = _scheduled("partial", failed_entities=["devices", "rma@bob"])
    assert ss.follow_up(last, now) == {"entities": ["devices", "rma"], "retry_of": "r1"}
    last, now = _scheduled("partial", failed_entities=["*@bob"])
    assert ss.follow_up(last, now) == {"entities": None, "retry_of": "r1"}


def test_follow_up_waits_after_a_failed_run_but_catches_up_an_orphan_at_once():
    last, now = _scheduled("partial", ago=ss.RETRY_AFTER - timedelta(minutes=1), failed_entities=["devices"])
    assert ss.follow_up(last, now) is None
    last, now = _scheduled("error", error="boom")
    assert ss.follow_up(last, now) == {"entities": None, "retry_of": "r1"}
    last, now = _scheduled("running")
    assert ss.follow_up(last, now) == {"entities": None, "retry_of": "r1"}
    for error in (ss.ORPHANED_RUN_ERROR, ss.CANCELLED_RUN_ERROR):
        last, now = _scheduled("error", ago=timedelta(seconds=5))
        assert ss.follow_up(dict(last, error=error), now) == {"entities": None, "retry_of": "r1"}


def test_follow_up_runs_once_and_not_after_a_clean_run():
    last, now = _scheduled("partial", failed_entities=["devices"], retry_of="r0")
    assert ss.follow_up(last, now) is None
    last, now = _scheduled("partial", failed_entities=["devices"])
    assert ss.follow_up(last, now, ok_since=True) is None
    assert ss.follow_up(_scheduled("ok")[0], now) is None
    assert ss.follow_up(None, now) is None


def test_run_progress_tracks_multi_login_entities_and_caps_running_pct():
    prog = ss._RunProgress(total=6, per_login=2)
    prog.start_login(0, "prime", "orders")
    assert prog.completed == 0
    prog.note_entity("orders")
    assert prog.completed == 0
    prog.note_entity("invoices")
    assert prog.completed == 1
    prog.finish_login(0)
    assert prog.completed == 2
    prog.start_login(2, "dunare", "orders")
    prog.note_entity("orders")
    prog.note_entity("invoices")
    assert prog.completed == 5
    prog.finish_login(2)
    assert prog.completed == 6

    executed = []

    class _FakeConn:
        async def execute(self, sql, *args):
            executed.append((sql, args))

    writer = ss.SiteWriter(
        ss.Site(id="s1", slug="shop", name="Shop", base_url="https://shop.example", owner_user_id="u1"),
        {"entities": [{"name": "orders", "kind": "variable", "key": ["id"], "columns": [{"name": "id", "type": "text"}]}]},
        _FakeConn(),
    )
    run = ss.SiteRun(id="r1", mode="full", trigger="manual", pages=4, inserted=12, updated=3)
    asyncio.run(
        writer.update_progress(
            run,
            completed=6,
            total=6,
            pages_delta=2,
            current_login="dunare",
            current_entity="invoices",
        )
    )
    assert len(executed) == 1
    sql, args = executed[0]
    assert "UPDATE _runs SET" in sql and "status = 'running'" in sql
    assert args[1] == 6  # pages + pages_delta
    assert args[2] == 12  # inserted
    assert args[3] == 3  # updated
    assert args[6] == {
        "progress": {
            "completed": 6,
            "total": 6,
            "percent": 99,
            "login": "dunare",
            "entity": "invoices",
        }
    }
