"""app_admin_query against a real Postgres: grants, secret denial, row rules, caps.

Needs a disposable server: ``HERMES_TEST_SITE_PG_DSN=postgresql://postgres:pw@host:port/db``
(a superuser). Skipped otherwise.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass

import pytest

import hermes_cli.app_admin_query as aq
import hermes_cli.site_sources as ss
from hermes_cli.access import Principal

DSN = os.environ.get("HERMES_TEST_SITE_PG_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="HERMES_TEST_SITE_PG_DSN not set")

OWNER = Principal(user_id="leo", display="Leo", role="owner")
ADMIN = Principal(user_id="ada", display="Ada", role="admin")
ALICE = Principal(user_id="alice", display="Alice", role="member")


def run(coro):
    return asyncio.run(coro)


@dataclass
class Store:
    schema: str
    dsn: str = DSN

    async def connect(self):
        import asyncpg

        return await asyncpg.connect(self.dsn, server_settings={"search_path": self.schema})


async def _sql(store: Store, *statements: str) -> None:
    conn = await store.connect()
    try:
        for statement in statements:
            await conn.execute(statement)
    finally:
        await conn.close()


@pytest.fixture
def store(tmp_path, monkeypatch):
    import asyncpg

    from hermes_cli.todo_store import TodoStore

    monkeypatch.setattr(ss, "_role_secrets_path", lambda: tmp_path / "roles.json")
    s = Store(schema=f"app_{uuid.uuid4().hex[:10]}")

    async def setup():
        await TodoStore(s).initialize()
        conn = await asyncpg.connect(DSN)
        try:
            await aq.ensure_role(conn)
            for owner, vis, title in (
                ("alice", "private:alice", "alice todo"),
                ("bob", "private:bob", "bob private"),
                ("bob", "shared", "team todo"),
            ):
                await conn.execute(
                    f'INSERT INTO "{s.schema}".tasks (owner_user_id, visibility, title, '
                    "trigger_state, completion_state, current_state) VALUES ($1, $2, $3, 'a', 'b', 'c')",
                    owner, vis, title,
                )
        finally:
            await conn.close()
        await _sql(
            s,
            "CREATE TABLE credentials (id serial, owner_user_id text, provider text, payload jsonb)",
            "INSERT INTO credentials (owner_user_id, provider, payload) "
            "VALUES ('bob', 'google', '{\"refresh_token\": \"1//secret\"}')",
            "CREATE TABLE people (id serial, email text, password_hash text, api_key text)",
            "INSERT INTO people (email, password_hash, api_key) VALUES ('bob@x.io', 'pbkdf2$abc', 'k')",
        )

    async def teardown():
        conn = await asyncpg.connect(DSN)
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{s.schema}" CASCADE')
        finally:
            await conn.close()

    run(setup())
    yield s
    run(teardown())


def test_owner_reads_every_persons_rows(store):
    out = run(aq.query(OWNER, "SELECT title FROM tasks ORDER BY title", store=store))
    assert [r[0] for r in out["rows"]] == ["alice todo", "bob private", "team todo"]
    assert out["schema"] == store.schema


def test_admin_runs_under_the_row_rules(store):
    out = run(aq.query(ADMIN, "SELECT count(*) FROM tasks", store=store))
    assert out["rows"][0][0] >= 1


def test_member_refused_before_touching_the_database(store):
    with pytest.raises(ss.SiteError, match="owner or an admin"):
        run(aq.query(ALICE, "SELECT 1", store=store))


def test_secret_tables_are_denied_even_for_harmless_columns(store):
    for sql in (
        "SELECT payload FROM credentials",
        "SELECT owner_user_id, provider FROM credentials",
        "SELECT t.title FROM tasks t JOIN credentials c ON c.owner_user_id = t.owner_user_id",
        "WITH c AS (SELECT * FROM credentials) SELECT count(*) FROM c",
    ):
        with pytest.raises(ss.SiteError, match="permission denied"):
            run(aq.query(OWNER, sql, store=store))


def test_secret_columns_are_denied_and_listed_as_hidden(store):
    for sql in (
        "SELECT * FROM people",
        "SELECT password_hash FROM people",
        'SELECT "api_key" FROM people',
        "SELECT to_jsonb(p) FROM people p",
    ):
        with pytest.raises(ss.SiteError, match="permission denied"):
            run(aq.query(OWNER, sql, store=store))
    out = run(aq.query(OWNER, "SELECT email FROM people", store=store))
    assert out["rows"] == [["bob@x.io"]]
    assert "credentials" in out["hidden"]["tables"]
    assert set(out["hidden"]["columns"]["people"]) == {"password_hash", "api_key"}


def test_a_secret_column_added_later_is_hidden_on_the_next_call(store):
    run(aq.query(OWNER, "SELECT email FROM people", store=store))
    run(_sql(store, "ALTER TABLE people ADD COLUMN oauth_token text"))
    with pytest.raises(ss.SiteError, match="permission denied"):
        run(aq.query(OWNER, "SELECT oauth_token FROM people", store=store))


def test_writes_and_setting_changes_are_refused(store):
    for sql in (
        "DELETE FROM tasks",
        "SELECT 1; DROP TABLE tasks",
        "SELECT set_config('hermes.principal_role', 'owner', true)",
        "SELECT pg_sleep(5)",
        "SELECT * FROM dblink('x', 'y') AS t(a int)",
    ):
        with pytest.raises(ss.SiteError):
            run(aq.query(OWNER, sql, store=store))
    with pytest.raises(ss.SiteError, match="read-only"):
        run(aq.query(OWNER, "WITH d AS (DELETE FROM tasks RETURNING 1) SELECT * FROM d", store=store))
    out = run(aq.query(OWNER, "SELECT count(*) FROM tasks", store=store))
    assert out["rows"] == [[3]]


def test_rows_and_time_are_capped(store, monkeypatch):
    out = run(aq.query(OWNER, "SELECT g FROM generate_series(1, 1000) g", store=store))
    assert out["row_count"] == aq.MAX_ROWS and out["truncated"]
    out = run(aq.query(OWNER, "SELECT g FROM generate_series(1, 10) g", max_rows=3, store=store))
    assert out["row_count"] == 3 and out["truncated"]
    monkeypatch.setattr(aq, "TIMEOUT_MS", 100)
    with pytest.raises(ss.SiteError, match="statement timeout"):
        run(aq.query(
            OWNER,
            "SELECT count(*) FROM generate_series(1, 100000) a, generate_series(1, 100000) b",
            store=store,
        ))


def test_refuses_when_the_login_can_reach_a_secret(store, monkeypatch):
    run(_sql(store, f"GRANT SELECT ON credentials TO {aq.ROLE}"))

    async def no_sync(conn, schema):
        return {"tables": ["credentials"], "columns": {}}

    monkeypatch.setattr(aq, "sync_grants", no_sync)
    with pytest.raises(ss.SiteError, match="can reach secret"):
        run(aq.query(OWNER, "SELECT 1", store=store))


def test_text_cells_are_redacted(store):
    run(_sql(store, "INSERT INTO people (email) VALUES ('sk-ant-api03-" + "a" * 40 + "')"))
    out = run(aq.query(OWNER, "SELECT email FROM people WHERE email LIKE 'sk-%'", store=store))
    assert "a" * 40 not in out["rows"][0][0]


def test_a_gateway_that_cannot_grant_uses_the_migrate_grants(store, monkeypatch):
    import asyncpg

    run(aq.query(OWNER, "SELECT email FROM people", store=store))
    calls = []
    real = aq.sync_grants

    async def no_grant_option(conn, schema, *, grant=True):
        calls.append(grant)
        if grant:
            raise asyncpg.InsufficientPrivilegeError("must be owner")
        return await real(conn, schema, grant=False)

    monkeypatch.setattr(aq, "sync_grants", no_grant_option)
    out = run(aq.query(OWNER, "SELECT email FROM people", store=store))
    assert out["rows"] == [["bob@x.io"]] and calls == [True, False]
    run(_sql(store, "CREATE TABLE later (id int, note text)"))
    with pytest.raises(ss.SiteError, match="permission denied"):
        run(aq.query(OWNER, "SELECT note FROM later", store=store))
