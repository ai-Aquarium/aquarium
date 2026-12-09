"""site_sources against a real Postgres: provisioning, roles, SiteWriter, refresh.

Needs a disposable server: ``HERMES_TEST_SITE_PG_DSN=postgresql://postgres:pw@host:port/db``
(a superuser or a login with CREATEROLE). Skipped otherwise.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types
import uuid

import pytest

import hermes_cli.site_sources as ss
from hermes_cli.access import Principal

DSN = os.environ.get("HERMES_TEST_SITE_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")

DESIGN = {
    "entities": [
        {
            "name": "about",
            "kind": "fixed",
            "columns": [{"name": "title", "type": "text"}, {"name": "body", "type": "text"}],
            "key": ["title"],
        },
        {
            "name": "orders",
            "kind": "variable",
            "columns": [{"name": "order_no", "type": "text"}, {"name": "amount", "type": "number"}],
            "key": ["order_no"],
            "refresh": {"mode": "incremental", "cursor": "amount"},
        },
    ]
}
RECIPE = {
    "version": 1,
    "site": "shop",
    "base_url": "https://shop.example",
    "entities": {
        "orders": {
            "kind": "variable",
            "key": ["order_no"],
            "cursor": "amount",
            "steps": [
                {"op": "goto", "url": "/orders"},
                {
                    "op": "extract_table",
                    "table": "#orders",
                    "columns": {"order_no": {"header": "Order"}, "amount": {"header": "Amount", "type": "int"}},
                },
            ],
        }
    },
}
ALICE = Principal(user_id="alice", display="Alice", role="member")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "_role_secrets_path", lambda: tmp_path / "roles.json")
    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(ss, "_registry_ready", set())
    db = ss.SiteDatabase(DSN)
    ss.set_database(db)
    slug = f"t{uuid.uuid4().hex[:10]}"
    created = run(ss.create_site(ALICE, {"name": slug, "base_url": "https://shop.example"}))
    yield created
    ss.set_database(None)

    async def drop():
        import asyncpg

        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{created.schema_name}" CASCADE')
            for role in (created.writer_role, created.reader_role):
                await conn.execute(f"DROP OWNED BY {role}")
                await conn.execute(f"DROP ROLE IF EXISTS {role}")
            await conn.execute("DELETE FROM public.site_sources WHERE id = $1::uuid", created.id)
        finally:
            await conn.close()

    run(drop())


def approve(site, design=DESIGN):
    async def go():
        proposed = await ss.propose_design(site, design, RECIPE, by="alice")
        return await ss.apply_design(site, proposed["version"], approved_by="alice")

    return run(go())


async def _writer(site, design=DESIGN):
    conn = await ss.database().restricted(site, write=True)
    return ss.SiteWriter(site, design, conn)


def test_provision_and_apply_design(site):
    assert site.status == "draft" and site.schema_name == f"site_{site.slug}"
    out = approve(site)
    assert any("CREATE TABLE" in s for s in out["statements"])
    again = run(ss.propose_design(site, DESIGN, RECIPE, by="alice"))
    assert run(ss.apply_design(site, again["version"], approved_by="alice"))["statements"] == []
    retyped = {"entities": [dict(DESIGN["entities"][1], columns=[
        {"name": "order_no", "type": "text"}, {"name": "amount", "type": "text"}])]}
    with pytest.raises(ss.DesignConflict):  # refused when proposed, before any approval
        run(ss.propose_design(site, retyped, RECIPE, by="alice"))
    assert run(ss.get_site(site.id)).status == "active"


def test_writer_semantics_and_change_log(site):
    approve(site)

    async def go():
        w = await _writer(site)
        try:
            r1 = await w.begin_run("full", "manual")
            await w.upsert("orders", [{"order_no": "A1", "amount": "10"}, {"order_no": "A2", "amount": "5"}])
            assert await w.record_fixed("about", None, {"title": "Us", "body": "v1"}) == "insert"
            r1 = await w.finish_run(r1, full_entities=["orders", "about"])
            assert (r1.status, r1.inserted, r1.removed) == ("ok", 2, 0)

            # incremental: A2 unseen -> NOT removed; A1 changed -> update
            r2 = await w.begin_run("incremental", "schedule")
            counts = await w.upsert("orders", [{"order_no": "A1", "amount": "11"}])
            assert counts["updated"] == 1
            r2 = await w.finish_run(r2, full_entities=[])
            assert r2.removed == 0

            # failed full run never removes
            r3 = await w.begin_run("full", "manual")
            await w.upsert("orders", [{"order_no": "A1", "amount": "11"}])
            r3 = await w.finish_run(r3, full_entities=["orders"], error="boom")
            assert (r3.status, r3.removed) == ("error", 0)

            # clean full run: A2 unseen -> removed (kept, marked)
            r4 = await w.begin_run("full", "manual")
            c4 = await w.upsert("orders", [{"order_no": "A1", "amount": "11"}])
            assert c4["unchanged"] == 1
            assert await w.record_fixed("about", None, {"title": "Us", "body": "v2"}) == "version"
            r4 = await w.finish_run(r4, full_entities=["orders", "about"])
            assert r4.removed == 1 and r4.versions == 1

            # A2 comes back -> restore
            r5 = await w.begin_run("incremental", "manual")
            assert (await w.upsert("orders", [{"order_no": "A2", "amount": "5"}]))["restored"] == 1
            await w.finish_run(r5)

            # a full load that returns nothing for a populated entity removes nothing
            r6 = await w.begin_run("full", "schedule")
            r6 = await w.finish_run(r6, full_entities=["orders", "about"])
            assert (r6.status, r6.removed) == ("ok", 0)
            assert [m.split(":")[0] for m in r6.warnings] == ["orders", "about"]
            assert r6.view()["warnings"] == r6.warnings
            detail = await w.conn.fetchval("SELECT detail FROM _runs WHERE id = $1::uuid", r6.id)
            detail = json.loads(detail) if isinstance(detail, str) else detail
            assert detail["full_entities"] == [] and len(detail["warnings"]) == 2
            live = await w.conn.fetchval("SELECT count(*) FROM orders WHERE _removed_at IS NULL")
            assert live == 2
        finally:
            await w.conn.close()

        rows = await ss.table_rows(site, "orders", include_removed=True)
        by_key = {r["_key"]: r for r in rows["rows"]}
        assert set(by_key) == {"A1", "A2"} and by_key["A2"]["_removed_at"] is None
        hist = await ss.history(site, "orders", "A2")
        assert [c["op"] for c in hist["changes"]] == ["insert", "remove", "restore"]
        fixed = await ss.history(site, "about", "Us")
        assert [v["version"] for v in fixed["versions"]] == [1, 2]
        assert [c["op"] for c in fixed["changes"]] == ["insert", "version"]
        hist_a1 = await ss.history(site, "orders", "A1")
        assert [c["op"] for c in hist_a1["changes"]] == ["insert", "update"]
        runs = await ss.list_runs(site)
        assert len(runs) == 6

    run(go())


def test_writer_stores_naive_timestamps_in_the_design_timezone(site):
    from datetime import datetime, timezone

    import asyncpg

    def entity(name):
        return {
            "name": name,
            "kind": "variable",
            "columns": [{"name": "no", "type": "text"}, {"name": "placed_at", "type": "timestamp"}],
            "key": ["no"],
        }

    utc_design = {"entities": [entity("orders"), entity("events")]}
    # The revision names the site's zone and (for now) drops events; its table stays.
    hk_design = {"timezone": "Asia/Hong_Kong", "entities": [entity("orders")]}
    approve(site, utc_design)

    async def load(approved, names):
        w = await _writer(site, approved)
        try:
            await w.begin_run("full", "manual")
            for name in names:
                await w.upsert(
                    name,
                    [
                        {"no": "L1", "placed_at": "2026-11-11T09:30:00"},
                        {"no": "Z1", "placed_at": "2026-11-11T09:30:00Z"},
                    ],
                )
            await w.finish_run(full_entities=list(names))
            return {
                name: {
                    r["_key"]: r["placed_at"].astimezone(timezone.utc)
                    for r in await w.conn.fetch(f"SELECT _key, placed_at FROM {name}")
                }
                for name in ("orders", "events")
            }
        finally:
            await w.conn.close()

    utc = timezone.utc
    local, zulu = datetime(2026, 11, 11, 1, 30, tzinfo=utc), datetime(2026, 11, 11, 9, 30, tzinfo=utc)
    assert run(load(utc_design, ["orders", "events"]))["orders"]["L1"] == zulu

    async def revise(design):
        proposed = await ss.propose_design(site, design, RECIPE, by="alice")
        return await ss.apply_design(site, proposed["version"], approved_by="alice")

    # While a refresh holds the site's lock, a zone change is refused (it would be undone).
    async def approve_during_refresh():
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute("SELECT pg_advisory_lock($1, $2)", ss._LOCK_NS, ss._lock_key(site))
            with pytest.raises(ss.SiteError) as err:
                await revise(hk_design)
            assert err.value.status == 409
        finally:
            await conn.close()

    run(approve_during_refresh())
    # Rows already stored are re-derived even though their payload hash is unchanged,
    # including the retained table the revision no longer names.
    assert run(revise(hk_design))["rezoned"] == {"events": 2, "orders": 2}
    stored = run(load(hk_design, ["orders"]))
    assert stored == {"orders": {"L1": local, "Z1": zulu}, "events": {"L1": local, "Z1": zulu}}
    # Bringing events back under the same zone needs no second pass.
    out = run(revise({"timezone": "Asia/Hong_Kong", "entities": [entity("orders"), entity("events")]}))
    assert "rezoned" not in out
    assert run(load(hk_design, []))["events"] == {"L1": local, "Z1": zulu}


def test_reader_role_is_confined(site):
    approve(site)

    async def go():
        out = await ss.query(site, "SELECT count(*) AS n FROM orders")
        assert out["rows"][0][0] == 0 or out["rows"][0] == {"n": 0} or out["rows"]
        for bad in (
            "SELECT * FROM public.site_sources",
            "SELECT * FROM public.site_source_grants",
        ):
            with pytest.raises(ss.SiteError):
                await ss.query(site, bad)
        conn = await ss.database().restricted(site, write=False)
        try:
            import asyncpg

            with pytest.raises(asyncpg.PostgresError):
                await conn.execute("INSERT INTO orders (_key, _hash, _payload) VALUES ('x', 'h', '{}')")
        finally:
            await conn.close()
        wconn = await ss.database().restricted(site, write=True)
        try:
            import asyncpg

            with pytest.raises(asyncpg.PostgresError):
                await wconn.execute("DELETE FROM orders")
            with pytest.raises(asyncpg.PostgresError):
                await wconn.execute("CREATE TABLE sneaky (a int)")
        finally:
            await wconn.close()

    run(go())


def test_refresh_now_calls_run_recipe(site, monkeypatch):
    approve(site)
    seen = {}

    def run_recipe(recipe, credential, *, entities=None, mode, cursors):
        seen.setdefault("calls", []).append((tuple(entities), mode))
        if mode == "full":
            yield ("about", "fixed", "Us", {"title": "Us", "body": "hello"})
        else:
            yield ("_page", "", None, {})
            yield ("orders", "variable", "B1", {"order_no": "B1", "amount": 3})

    fake = types.ModuleType("hermes_cli.site_recipe_runner")
    fake.run_recipe = run_recipe
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", fake)
    import hermes_cli

    monkeypatch.setattr(hermes_cli, "site_recipe_runner", fake, raising=False)
    site = run(ss.get_site(site.id))
    out = run(ss.start_refresh(site, trigger="manual", wait=True))
    assert out["entity_modes"] == {"about": "full", "orders": "incremental"}
    assert sorted(seen["calls"]) == [(("about",), "full"), (("orders",), "incremental")]
    runs = run(ss.list_runs(site))
    assert runs[0]["status"] == "ok" and runs[0]["inserted"] == 1 and runs[0]["pages"] == 1


DESIGN3 = {
    "entities": DESIGN["entities"]
    + [
        {
            "name": "stock",
            "kind": "variable",
            "columns": [{"name": "sku", "type": "text"}],
            "key": ["sku"],
        }
    ]
}
RECIPE3 = {"entities": {"about": {"steps": []}, "orders": {"steps": []}, "stock": {"steps": []}}}


def _install_runner(monkeypatch, fn, report_cls):
    fake = types.ModuleType("hermes_cli.site_recipe_runner")
    fn.__module__ = "hermes_cli.site_recipe_runner"
    fake.run_recipe = fn
    fake.RunReport = report_cls
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", fake)
    import hermes_cli

    monkeypatch.setattr(hermes_cli, "site_recipe_runner", fake, raising=False)


def test_refresh_uses_runner_report(site, monkeypatch):
    """Removal follows report.full_entities; failed entities keep their rows; cursors are stored."""
    from dataclasses import dataclass, field

    @dataclass
    class RunReport:
        pages: int = 0
        rows: dict = field(default_factory=dict)
        completed: list = field(default_factory=list)
        full_entities: list = field(default_factory=list)
        failed: dict = field(default_factory=dict)
        cursors: dict = field(default_factory=dict)

        def as_dict(self):
            return dict(vars(self))

    class RecipeRunError(RuntimeError):
        pass

    plan = {"round": 1}

    def run_recipe(recipe, credential, *, entities=None, mode, cursors, report=None):
        first = plan["round"] == 1
        plan.setdefault("seen_cursors", []).append(dict(cursors))
        for name in entities:
            if name == "orders":
                rows = [("A1", 1), ("A2", 2)] if first else [("A1", 1)]
                for key, amount in rows:
                    yield ("orders", "variable", key, {"order_no": key, "amount": amount})
                report.cursors["orders"] = 99
                report.full_entities.append("orders")  # e.g. no cursor yet -> full extract
            elif name == "stock":
                if first:
                    yield ("stock", "variable", "S1", {"sku": "S1"})
                    report.full_entities.append("stock")
                else:
                    report.failed["stock"] = "layout changed"
                    continue
            elif name == "about":
                yield ("about", "fixed", "Us", {"title": "Us", "body": "b"})
                report.full_entities.append("about")
            report.completed.append(name)
            report.pages += 1
        if report.failed:
            raise RecipeRunError("some entities failed")

    RecipeRunError.__name__ = "RecipeRunError"
    _install_runner(monkeypatch, run_recipe, RunReport)
    approve(site, DESIGN3)
    site = run(ss.get_site(site.id))
    run(ss.start_refresh(site, trigger="manual", wait=True))
    plan["round"] = 2
    run(ss.start_refresh(site, trigger="manual", wait=True, mode="incremental"))

    runs = run(ss.list_runs(site))
    assert runs[0]["status"] == "partial" and runs[1]["status"] == "ok"
    detail = runs[0]["detail"]
    detail = detail if isinstance(detail, dict) else __import__("json").loads(detail)
    assert "stock" in detail["failed_entities"] and "stock" not in detail["full_entities"]
    assert detail["report"]["failed"] == {"stock": "layout changed"}
    orders = {r["_key"]: r for r in run(ss.table_rows(site, "orders", include_removed=True))["rows"]}
    assert orders["A2"]["_removed_at"] is not None  # full per report -> removed
    stock = run(ss.table_rows(site, "stock", include_removed=True))["rows"]
    assert [r["_removed_at"] for r in stock] == [None]  # failed entity -> kept
    assert any(c.get("orders") == 99 for c in plan["seen_cursors"])  # stored report cursor fed back


# -- least-privilege app login (hermes_app-like, not the schema owner) ----------


def test_non_owner_app_login_needs_migrate_and_site_admin(tmp_path, monkeypatch):
    """A login without CREATEROLE / CREATE fails loudly; after the migrate steps it works."""
    import asyncpg

    tag = uuid.uuid4().hex[:8]
    dbname, app_role = f"sitenonowner_{tag}", f"t_app_{tag}"
    app_pw = f"pw{tag}"
    monkeypatch.setattr(ss, "_role_secrets_path", lambda: tmp_path / "roles.json")
    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(ss, "_registry_ready", set())
    base = DSN.rsplit("/", 1)[0]
    owner_dsn = f"{base}/{dbname}"
    host = DSN.split("@", 1)[1]
    app_dsn = f"postgresql://{app_role}:{app_pw}@{host.rsplit('/', 1)[0]}/{dbname}"

    async def owner(sql_or_fn):
        conn = await asyncpg.connect(owner_dsn)
        try:
            if callable(sql_or_fn):
                return await sql_or_fn(conn)
            return await conn.execute(sql_or_fn)
        finally:
            await conn.close()

    async def setup():
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(f'CREATE DATABASE "{dbname}"')
            await conn.execute(
                f"CREATE ROLE {app_role} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB PASSWORD '{app_pw}'"
            )
        finally:
            await conn.close()
        # Like the box: public is not writable by the app login.
        await owner("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

    async def teardown(site_roles):
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
            for role in (*site_roles, ss.SITE_ADMIN_ROLE, app_role):
                await conn.execute(f"DROP ROLE IF EXISTS {role}")
        finally:
            await conn.close()

    run(setup())
    site_roles: list = []
    try:
        db = ss.SiteDatabase(app_dsn)
        ss.set_database(db)
        body = {"name": f"np{tag}", "base_url": "https://shop.example"}

        # 1. No registry and no right to create it: a clear 503, nothing skipped silently.
        with pytest.raises(ss.SiteError) as err:
            run(ss.create_site(ALICE, body))
        assert err.value.status == 503 and "hermes db migrate" in str(err.value)

        # 2. Registry from migrate (owner) but no site admin yet: the app login cannot provision.
        run(owner(lambda c: ss.migrate_registry(c, app_role=app_role)))
        ss._registry_ready.clear()
        assert run(ss.list_sites()) == []
        with pytest.raises(ss.SiteError) as err:
            run(ss.create_site(ALICE, body))
        assert err.value.status == 503 and ss.SITE_ADMIN_ROLE in str(err.value)
        assert run(ss.list_sites()) == []  # no half-created registry row left behind

        # 3. Migrate's site admin login (password in the hermes-readable role file).
        run(owner(lambda c: ss.ensure_site_admin(c, password="site-admin-pw")))
        assert ss._role_password(ss.SITE_ADMIN_ROLE, create=False) == "site-admin-pw"
        attrs = run(owner(lambda c: c.fetchrow(
            "SELECT rolsuper, rolcreaterole, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = $1",
            ss.SITE_ADMIN_ROLE,
        )))
        assert dict(attrs) == {"rolsuper": False, "rolcreaterole": True, "rolbypassrls": False, "rolcanlogin": True}

        site = run(ss.create_site(ALICE, body))
        site_roles = [site.writer_role, site.reader_role]
        approve(site)
        assert run(ss.approved_design(site))[0] == 1
        assert run(ss.get_site(site.id)).status == "active"
        info = run(owner(lambda c: c.fetchrow(
            "SELECT pg_get_userbyid(nspowner) AS owner, has_schema_privilege($2, nspname, 'USAGE') AS app "
            "FROM pg_namespace WHERE nspname = $1",
            site.schema_name,
            app_role,
        )))
        assert info["owner"] == ss.SITE_ADMIN_ROLE and info["app"] is False
        assert run(ss.table_rows(site, "orders"))["rows"] == []

        # 4. A wrong stored password names the fix instead of a raw auth error.
        ss._store_role_password(ss.SITE_ADMIN_ROLE, "wrong")
        with pytest.raises(ss.SiteError) as err:
            run(ss.list_designs(site))
        assert err.value.status == 503 and "hermes db migrate" in str(err.value)
    finally:
        ss.set_database(None)
        run(teardown(site_roles))

def test_refresh_without_browser_engine_records_clear_error(site, monkeypatch):
    """The real runner on a box without playwright: the run fails with a readable error, no traceback text."""
    import tools.lazy_deps

    for name in [m for m in sys.modules if m == "playwright" or m.startswith("playwright.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "playwright", None)

    def no_install(*_a, **_k):
        raise tools.lazy_deps.FeatureUnavailable("sites.playwright", ("playwright",), "lazy installs are disabled")

    monkeypatch.setattr(tools.lazy_deps, "ensure", no_install)
    monkeypatch.setattr("tools.url_safety.is_safe_url", lambda _url: True)  # shop.example has no DNS here

    async def saved_login(_site, _login=None):
        return {"username": "u", "password": "hunter2"}

    monkeypatch.setattr(ss, "load_login", saved_login)
    approve(site)
    site = run(ss.get_site(site.id))
    run(ss.start_refresh(site, trigger="manual", wait=True))

    latest = run(ss.list_runs(site))[0]
    assert latest["status"] == "error"
    assert latest["error"].startswith("browser engine not installed")
    assert "Traceback" not in latest["error"] and "ImportError" not in latest["error"]
    assert "hunter2" not in latest["error"]


def test_site_admin_migrate_by_non_superuser_owner_adopts_old_sites(tmp_path, monkeypatch):
    """Re-runnable by a CREATEROLE (non-superuser) owner; adopts only genuine old sites."""
    import asyncpg

    tag = uuid.uuid4().hex[:8]
    dbname, owner_role = f"siteadopt_{tag}", f"t_own_{tag}"
    monkeypatch.setattr(ss, "_role_secrets_path", lambda: tmp_path / "roles.json")
    monkeypatch.setattr(ss, "current_profile", lambda: "default")
    monkeypatch.setattr(ss, "_registry_ready", set())
    host = DSN.split("@", 1)[1].rsplit("/", 1)[0]
    owner_dsn = f"postgresql://{owner_role}:pw{tag}@{host}/{dbname}"

    async def as_owner(fn):
        conn = await asyncpg.connect(owner_dsn)
        try:
            return await fn(conn)
        finally:
            await conn.close()

    async def setup():
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(
                f"CREATE ROLE {owner_role} LOGIN CREATEROLE NOSUPERUSER PASSWORD 'pw{tag}'"
            )
            await conn.execute(f'CREATE DATABASE "{dbname}" OWNER {owner_role}')
        finally:
            await conn.close()

    run(setup())
    site_roles: list = []
    try:
        # A site provisioned the old way, directly by the owner login.
        ss.set_database(ss.SiteDatabase(owner_dsn))
        site = run(ss.create_site(ALICE, {"name": f"old{tag}", "base_url": "https://shop.example"}))
        site_roles = [site.writer_role, site.reader_role]
        approve(site)

        async def forge(conn):
            await conn.execute("CREATE SCHEMA app_x; CREATE TABLE app_x.secrets (v text)")
            await conn.execute(
                "INSERT INTO public.site_sources (id, slug, name, base_url, owner_user_id, "
                "schema_name, db_role) VALUES (gen_random_uuid(), 'evil', 'e', 'https://e.example', "
                "'mallory', 'app_x', 'site_evil_rw'), (gen_random_uuid(), $1, 'dup', "
                "'https://e.example', 'mallory', $2, $3)",
                f"{site.slug}2", site.schema_name, site.writer_role,
            )

        run(as_owner(forge))
        for _ in range(2):  # the second run alters the existing role: no superuser-only options
            run(as_owner(lambda c: ss.ensure_site_admin(c)))
        # Re-run with a new password (as deploy does once db-admin.env carries one).
        run(as_owner(lambda c: ss.ensure_site_admin(c, password=f"new-{tag}")))
        assert ss._role_password(ss.SITE_ADMIN_ROLE, create=False) == f"new-{tag}"

        async def site_admin_login():
            conn = await asyncpg.connect(f"postgresql://{ss.SITE_ADMIN_ROLE}:new-{tag}@{host}/{dbname}")
            await conn.close()

        run(site_admin_login())

        async def owners(conn):
            return {
                "schemas": dict(await conn.fetch(
                    "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = ANY($1)",
                    [site.schema_name, "app_x"],
                )),
                "tables": {r["tableowner"] for r in await conn.fetch(
                    "SELECT tableowner FROM pg_tables WHERE schemaname = $1", site.schema_name
                )},
                "admin_of": {r["rolname"] for r in await conn.fetch(
                    "SELECT rolname FROM pg_roles WHERE rolname = ANY($1) "
                    "AND pg_has_role($2, oid, 'USAGE WITH ADMIN OPTION')",
                    site_roles, ss.SITE_ADMIN_ROLE,
                )},
            }

        got = run(as_owner(owners))
        assert got["schemas"] == {site.schema_name: ss.SITE_ADMIN_ROLE, "app_x": owner_role}
        assert got["tables"] == {ss.SITE_ADMIN_ROLE}
        assert got["admin_of"] == set(site_roles)

        # A half-finished earlier adoption (schema moved, a table not) is repaired.
        async def unadopt_table():
            conn = await asyncpg.connect(f"{DSN.rsplit('/', 1)[0]}/{dbname}")
            try:
                for table in ("_designs", "_meta"):
                    await conn.execute(f"ALTER TABLE {site.schema_name}.{table} OWNER TO {owner_role}")
            finally:
                await conn.close()

        run(unadopt_table())
        run(as_owner(lambda c: ss.ensure_site_admin(c)))
        assert run(as_owner(owners))["tables"] == {ss.SITE_ADMIN_ROLE}

        # A role that gained SUPERUSER: refused loudly, and the stored password is kept.
        async def as_superuser(sql):
            conn = await asyncpg.connect(f"{DSN.rsplit('/', 1)[0]}/{dbname}")
            try:
                await conn.execute(sql)
            finally:
                await conn.close()

        run(as_superuser(f"ALTER ROLE {ss.SITE_ADMIN_ROLE} SUPERUSER"))
        with pytest.raises(RuntimeError, match="SUPERUSER"):
            run(as_owner(lambda c: ss.ensure_site_admin(c, password="never-applied")))
        assert ss._role_password(ss.SITE_ADMIN_ROLE, create=False) == f"new-{tag}"
        run(as_superuser(f"ALTER ROLE {ss.SITE_ADMIN_ROLE} NOSUPERUSER CREATEDB"))
        with pytest.raises(RuntimeError, match="CREATEDB"):
            run(as_owner(lambda c: ss.ensure_site_admin(c, password="never-applied")))
        assert ss._role_password(ss.SITE_ADMIN_ROLE, create=False) == f"new-{tag}"
        run(as_superuser(f"ALTER ROLE {ss.SITE_ADMIN_ROLE} NOCREATEDB"))

        # The site admin now runs everything, including re-provisioning both roles.
        run(ss.provision_schema(site))
        assert run(ss.list_designs(site))[0]["status"] == "approved"
    finally:
        ss.set_database(None)

        async def teardown():
            conn = await asyncpg.connect(DSN)
            try:
                await conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
                for role in (*site_roles, ss.SITE_ADMIN_ROLE, owner_role):
                    await conn.execute(f"DROP ROLE IF EXISTS {role}")
            finally:
                await conn.close()

        run(teardown())


def test_describe_entity_counts_live_rows_and_common_values(site):
    approve(site)

    async def go():
        admin = await __import__("asyncpg").connect(DSN)
        try:
            s = site.schema_name
            await admin.execute(
                f'INSERT INTO "{s}".orders (_key, _hash, _payload, order_no, amount, _removed_at) VALUES '
                "('a','h','{}','A1',5,NULL),('b','h','{}','A2',5,NULL),"
                "('c','h','{}','A3',7,NULL),('d','h','{}','A4',9,now())"
            )
            await admin.execute(
                f'INSERT INTO "{s}"._fixed_versions (entity, content_key, version, content_hash, payload, valid_to) VALUES '
                """('about','k1',1,'h','{"title":"Old","body":"x"}',now()),"""
                """('about','k1',2,'h','{"title":"Hello","body":"y"}',NULL)"""
            )
        finally:
            await admin.close()
        orders = await ss.describe_entity(site, "orders")
        assert orders["rows"] == 3 and orders["key"] == ["order_no"]
        amount = next(c for c in orders["columns"] if c["name"] == "amount")
        assert amount["filled"] == 3 and amount["distinct"] == 2
        assert amount["common_values"][0][1] == 2 and amount["key"] is False
        about = await ss.describe_entity(site, "about", samples=0)
        title = next(c for c in about["columns"] if c["name"] == "title")
        assert about["rows"] == 1 and title["filled"] == 1 and title["common_values"] == []
        with pytest.raises(ss.SiteError):
            await ss.describe_entity(site, "nope")
        assert [t["name"] for t in await ss.table_summaries(site, q="AMOUNT")] == ["orders"]
        assert [t["name"] for t in await ss.table_summaries(site, q="title")] == ["about"]
        assert await ss.table_summaries(site, q="order title") == []

    run(go())


def _blocking_runner(monkeypatch, started, release):
    def run_recipe(recipe, credential, *, entities=None, mode, cursors):
        started.set()
        release.wait(30)
        yield ("orders", "variable", "A1", {"order_no": "A1", "amount": 1})

    fake = types.ModuleType("hermes_cli.site_recipe_runner")
    fake.run_recipe = run_recipe
    monkeypatch.setitem(sys.modules, "hermes_cli.site_recipe_runner", fake)
    import hermes_cli

    monkeypatch.setattr(hermes_cli, "site_recipe_runner", fake, raising=False)


def _until_finished(site, timeout=30.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        runs = run(ss.list_runs(site))
        if runs and runs[0]["status"] != "running":
            return runs
        time.sleep(0.1)
    raise AssertionError("the refresh never finished")


def test_agent_refresh_finishes_after_the_tool_loop_is_closed(site, monkeypatch):
    """model_tools._run_async closes the tool's loop (cancelling its tasks) once the call returns."""
    import threading

    started, release = threading.Event(), threading.Event()
    _blocking_runner(monkeypatch, started, release)
    approve(site)
    site = run(ss.get_site(site.id))

    loop = asyncio.new_event_loop()
    try:
        view = loop.run_until_complete(ss.start_refresh(site, trigger="agent"))
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.close()
    assert started.wait(10)
    release.set()

    runs = _until_finished(site)
    assert runs[0]["id"] == view["id"] and runs[0]["status"] == "ok" and runs[0]["inserted"] == 1
    # The advisory lock went with it: the next refresh is not refused as "already running".
    run(ss.start_refresh(site, trigger="manual", wait=True))
    assert run(ss.list_runs(site))[0]["status"] == "ok"


def test_cancelled_refresh_is_closed_and_unlocked(site, monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()
    _blocking_runner(monkeypatch, started, release)
    approve(site)
    site = run(ss.get_site(site.id))

    async def cancel_midway():
        task = asyncio.create_task(ss.start_refresh(site, trigger="manual", wait=True))
        await asyncio.to_thread(started.wait, 10)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(cancel_midway())
    latest = run(ss.list_runs(site))[0]
    assert latest["status"] == "error" and latest["error"] == ss.CANCELLED_RUN_ERROR
    run(ss.start_refresh(site, trigger="manual", wait=True))
    assert run(ss.list_runs(site))[0]["status"] == "ok"


def test_next_refresh_marks_orphaned_running_runs_interrupted(site, monkeypatch):
    """A process killed mid-refresh (e.g. a service restart) leaves its run 'running'."""
    import threading

    started, release = threading.Event(), threading.Event()
    release.set()
    _blocking_runner(monkeypatch, started, release)
    approve(site)
    site = run(ss.get_site(site.id))

    async def orphan():
        w = await _writer(site)
        try:
            return (await w.begin_run("incremental", "agent")).id
        finally:
            await w.conn.close()

    orphan_id = run(orphan())
    run(ss.start_refresh(site, trigger="manual", wait=True))

    runs = {r["id"]: r for r in run(ss.list_runs(site))}
    assert runs[orphan_id]["status"] == "error"
    assert runs[orphan_id]["error"] == ss.ORPHANED_RUN_ERROR
    assert runs[orphan_id]["finished_at"] is not None
    assert [r["status"] for r in runs.values() if r["id"] != orphan_id] == ["ok"]


PER_LOGIN = {"per_login": True, "entities": DESIGN["entities"]}


def test_per_login_refresh_keeps_each_logins_rows_apart(site, monkeypatch):
    """One table for every login: the login column leads the key, and a failed login keeps its rows."""
    from dataclasses import dataclass, field

    @dataclass
    class RunReport:
        pages: int = 0
        rows: dict = field(default_factory=dict)
        completed: list = field(default_factory=list)
        full_entities: list = field(default_factory=list)
        failed: dict = field(default_factory=dict)
        cursors: dict = field(default_factory=dict)

        def as_dict(self):
            return dict(vars(self))

    class SessionExpired(RuntimeError):
        pass

    plan = {"round": 1, "cursors": []}
    data = {1: {"prime": [("A1", 1), ("A2", 2)], "dunare": [("A1", 5)]},
            2: {"prime": [("A1", 3)], "dunare": None}}

    def run_recipe(recipe, credential, *, entities=None, mode, cursors, report=None):
        who = credential["who"]
        plan["cursors"].append((who, mode, dict(cursors)))
        rows = data[plan["round"]][who]
        if rows is None:
            raise SessionExpired("signed out")
        for name in entities:
            if name == "orders":
                for key, amount in rows:
                    yield ("orders", "variable", key, {"order_no": key, "amount": amount})
                report.cursors["orders"] = max(a for _, a in rows)
                report.full_entities.append("orders")
            elif name == "about":
                yield ("about", "fixed", None, {"title": "Us", "body": who})
                report.full_entities.append("about")
            report.completed.append(name)

    async def credential(_site, login=None):
        return {"who": login}

    _install_runner(monkeypatch, run_recipe, RunReport)
    monkeypatch.setattr(ss, "run_credential", credential)
    for name in ("prime", "dunare"):
        run(ss.add_login(ALICE, site, {"name": name, "label": name.upper()}))
    site = run(ss.get_site(site.id))
    assert site.login_names == ["prime", "dunare"]
    approve(site, PER_LOGIN)
    run(ss.start_refresh(site, trigger="manual", wait=True, mode="full"))

    orders = {r["_key"]: r for r in run(ss.table_rows(site, "orders"))["rows"]}
    assert set(orders) == {"prime|A1", "prime|A2", "dunare|A1"}
    assert orders["dunare|A1"]["login"] == "dunare" and str(orders["dunare|A1"]["amount"]) == "5"
    only = run(ss.table_rows(site, "orders", login="prime"))["rows"]
    assert {r["_key"] for r in only} == {"prime|A1", "prime|A2"}
    about = {r["_key"] for r in run(ss.table_rows(site, "about"))["rows"]}
    assert about == {"prime|Us", "dunare|Us"}

    plan["round"] = 2
    run(ss.start_refresh(site, trigger="manual", wait=True, mode="incremental"))
    latest = run(ss.list_runs(site))[0]
    detail = latest["detail"] if isinstance(latest["detail"], dict) else json.loads(latest["detail"])
    assert latest["status"] == "partial" and "*@dunare" in detail["failed_entities"]
    assert detail["report"]["logins"]["dunare"]["error"].startswith("SessionExpired")
    orders = {r["_key"]: r for r in run(ss.table_rows(site, "orders", include_removed=True))["rows"]}
    assert orders["prime|A2"]["_removed_at"] is not None  # prime's full load no longer has it
    assert str(orders["prime|A1"]["amount"]) == "3"
    assert orders["dunare|A1"]["_removed_at"] is None  # dunare failed: kept
    incremental = {who: c for who, mode, c in plan["cursors"] if mode == "incremental"}
    assert incremental == {"prime": {"orders": 2}, "dunare": {"orders": 5}}  # each login's own cursor


def test_a_per_login_site_needs_a_login_before_refreshing(site):
    approve(site, PER_LOGIN)
    with pytest.raises(ss.SiteError) as err:
        run(ss.start_refresh(run(ss.get_site(site.id)), trigger="manual", wait=True))
    assert err.value.status == 409


def test_adding_a_login_to_an_older_site_stores_its_saved_login_as_main(site, monkeypatch):
    import hermes_cli.credential_store as cs
    from types import SimpleNamespace

    rows = {}

    class Store:
        async def get(self, principal, provider, name):
            payload = rows.get((provider, name))
            return SimpleNamespace(payload=payload, owner_user_id="alice") if payload else None

        async def put(self, principal, *, provider, name, kind, payload, visibility):
            rows[(provider, name)] = payload

        async def delete(self, principal, provider, name):
            rows.pop((provider, name), None)

    monkeypatch.setattr(cs, "default_credential_store", lambda: Store())

    async def legacy():
        async with ss._registry(None) as conn:
            await conn.execute(
                "UPDATE public.site_sources SET credential_ref = 'old' WHERE id = $1::uuid", site.id
            )

    run(legacy())
    rows[(ss.CREDENTIAL_PROVIDER, site.slug)] = {"username": "u", "password": "p"}
    site = run(ss.get_site(site.id))
    assert [r["name"] for r in run(ss.login_statuses(site))] == ["main"]
    run(ss.add_login(ALICE, site, {"name": "second"}))
    stored = run(ss.get_site(site.id))
    assert stored.login_names == ["main", "second"] and not stored.credential_ref
    assert rows == {(ss.CREDENTIAL_PROVIDER, f"{site.slug}~main"): {"username": "u", "password": "p"}}


async def _scheduled_run(site, status=None, *, detail=None):
    w = await _writer(site)
    try:
        rid = (await w.begin_run("incremental", "schedule")).id
        if status:
            await w.conn.execute(
                "UPDATE _runs SET status = $2, finished_at = now() - interval '2 hours', "
                "started_at = now() - interval '3 hours', detail = $3 WHERE id = $1::uuid",
                rid, status, detail,
            )
        return rid
    finally:
        await w.conn.close()


def _follow_up(site):
    return run(ss.start_refresh(site, trigger="schedule", wait=True, due=ss._follow_up_check(site)))


def test_partial_scheduled_run_is_rerun_once_for_its_failed_entities(site, monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()
    release.set()
    _blocking_runner(monkeypatch, started, release)
    approve(site)
    site = run(ss.get_site(site.id))
    failed = run(_scheduled_run(site, "partial", detail={"failed_entities": ["orders"]}))

    view = _follow_up(site)
    assert view is not None and view["trigger"] == "schedule"
    latest = run(ss.list_runs(site))[0]
    assert latest["detail"]["retry_of"] == failed
    assert set(latest["detail"]["entity_modes"]) == {"orders"}
    assert _follow_up(site) is None


def test_scheduled_run_orphaned_by_a_restart_is_caught_up_at_once(site, monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()
    release.set()
    _blocking_runner(monkeypatch, started, release)
    approve(site)
    site = run(ss.get_site(site.id))
    orphan = run(_scheduled_run(site))

    assert _follow_up(site) is not None
    runs = {r["id"]: r for r in run(ss.list_runs(site))}
    assert runs[orphan]["error"] == ss.ORPHANED_RUN_ERROR
    retry = next(r for r in runs.values() if r["id"] != orphan)
    assert retry["status"] == "ok" and retry["detail"]["retry_of"] == orphan
    assert _follow_up(site) is None
