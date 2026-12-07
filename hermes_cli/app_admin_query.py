"""Break-glass read over Aquarium's own app schema, for the owner and admins.

The per-person areas in :mod:`hermes_cli.app_data` answer most questions. For
the rare one they can't, the owner or an admin can run one read-only SELECT
over the app schema itself, approved per call (``site_db`` ``admin_query``).
The gateway keeps the keys; the agent's terminal never gets them.

The query runs on a connection logged in as :data:`ROLE`, a ``NOBYPASSRLS``
login that holds column-level ``SELECT`` on the app schema and nothing else:

- tables that hold secrets (:data:`DENIED_TABLES`, or a name matching
  :data:`_SECRET_TABLE_RE`) get no grant at all, and secret-looking columns
  (:data:`_SECRET_COLUMN_RE`: passwords, tokens, hashes, payloads, keys) are
  left out of every grant, so Postgres itself refuses ``SELECT *`` or any
  reference to them. The grants are re-synced before every call, so a new
  table or column is covered the moment it exists;
- the caller is bound as the principal, with elevated reads on, so row rules
  show the owner everything and an admin what an admin may read;
- the transaction is read-only with a statement timeout, rows and bytes are
  capped, and text cells pass through the secret redactor on the way out.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from hermes_cli import site_sources as ss
from hermes_cli.access import Principal, bind_elevated_reads, bind_principal

ROLE = "aquarium_admin_read"
ALLOWED_ROLES = ("owner", "admin")
MAX_ROWS = 200
TIMEOUT_MS = 15_000

#: Tables never readable here, whatever their columns are called.
DENIED_TABLES = frozenset({
    "credentials",
    "invitations",
    "secret_requests",
    "app_secret_meta",
    "mcp_endpoints",
})
_SECRET_TABLE_RE = re.compile(r"secret|credential|token|password", re.I)
_SECRET_COLUMN_RE = re.compile(
    r"pass(word|wd|phrase)|secret|token|payload|api_?key|private_?key|credential|"
    r"cookie|(^|_)hash($|_)|salt|(^|_)otp($|_)|bearer|authori[sz]ation|signature|"
    r"session_key|refresh|ciphertext|encrypted",
    re.I,
)
#: Functions a read-only query must not call: rebinding the row-rule settings,
#: reaching other servers or files, or tying up the database.
_DENIED_CALLS = re.compile(
    r"\b(set_config|dblink\w*|pg_read\w*|pg_ls_\w+|pg_stat_file|lo_\w+|pg_sleep\w*|"
    r"pg_terminate_backend|pg_cancel_backend|pg_advisory\w*|pg_notify|query_to_xml\w*|"
    r"table_to_xml\w*|cursor_to_xml\w*|database_to_xml\w*|schema_to_xml\w*|current_setting)\b",
    re.I,
)


def refusal(principal: Optional[Principal]) -> Optional[str]:
    """Why ``principal`` may not run a break-glass query, else ``None``."""
    if principal is None or not principal.user_id:
        return "no signed-in person is bound to this request"
    if principal.role not in ALLOWED_ROLES:
        return "only the owner or an admin can query Aquarium's own database directly"
    return None


def secret_table(name: str) -> bool:
    return name in DENIED_TABLES or bool(_SECRET_TABLE_RE.search(name))


def secret_column(name: str) -> bool:
    return bool(_SECRET_COLUMN_RE.search(name))


def check_sql(sql: Any) -> str:
    """One read-only SELECT that calls none of :data:`_DENIED_CALLS`."""
    from hermes_cli import data_engines as de

    text = de.check_read_only(sql, "postgres")
    words = " ".join(
        t.strip('"') if kind == "ident" else t
        for kind, t in de._segments(text, "postgres")
        if kind in ("code", "ident")
    )
    found = _DENIED_CALLS.search(words)
    if found:
        raise ss.SiteError(f"{found.group(0)} is not allowed in a break-glass query")
    return text


async def _tables(conn: Any, schema: str) -> Dict[str, List[str]]:
    rows = await conn.fetch(
        "SELECT c.relname AS t, a.attname AS c FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
        "WHERE n.nspname = $1 AND c.relkind IN ('r', 'p', 'v', 'm') ORDER BY c.relname, a.attnum",
        schema,
    )
    out: Dict[str, List[str]] = {}
    for r in rows:
        out.setdefault(r["t"], []).append(r["c"])
    return out


async def sync_grants(conn: Any, schema: str, *, grant: bool = True) -> Dict[str, Any]:
    """Grant :data:`ROLE` exactly the non-secret columns of ``schema`` (idempotent).

    Needs the schema owner's login. Returns what stays hidden:
    ``{"tables": [...], "columns": {table: [...]}}``; with ``grant=False``
    only that, for a gateway on a least-privilege login, which relies on the
    grants ``hermes db migrate`` made (a table created since gets none).
    """
    if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", ROLE):
        raise ss.SiteError(
            "break-glass queries aren't set up on this box; run `hermes db migrate`", 503
        )
    s = ss._ident(schema)
    hidden_tables: List[str] = []
    hidden_columns: Dict[str, List[str]] = {}
    async with conn.transaction():
        if grant:
            await conn.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA {s} FROM {ROLE}")
            await conn.execute(f"GRANT USAGE ON SCHEMA {s} TO {ROLE}")
        for table, columns in (await _tables(conn, schema)).items():
            if secret_table(table):
                hidden_tables.append(table)
                continue
            allowed = [c for c in columns if not secret_column(c)]
            hidden = [c for c in columns if secret_column(c)]
            if hidden:
                hidden_columns[table] = hidden
            if allowed and grant:
                cols = ", ".join(ss._ident(c) for c in allowed)
                await conn.execute(f"GRANT SELECT ({cols}) ON {s}.{ss._ident(table)} TO {ROLE}")
    return {"tables": hidden_tables, "columns": hidden_columns}


_REACH_SQL = """
SELECT r.rolsuper OR r.rolbypassrls AS privileged,
  (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname = $1
      AND c.relname = ANY($2::text[]) AND has_any_column_privilege(c.oid, 'SELECT')) AS tables,
  (SELECT count(*) FROM unnest($3::text[], $4::text[]) AS h(t, col)
    WHERE has_column_privilege(format('%I.%I', $1, h.t), h.col, 'SELECT')) AS columns
FROM pg_roles r WHERE r.rolname = current_user
"""


async def _connect(dsn: str, schema: str, hidden: Dict[str, Any]) -> Any:
    import asyncpg

    password = ss._role_password(ROLE, create=False)
    if not password:
        raise ss.SiteError(
            "break-glass queries aren't set up on this box; run `hermes db migrate`", 503
        )
    conn = await asyncpg.connect(
        ss.role_dsn(dsn, ROLE, password),
        server_settings={
            "search_path": schema,
            "statement_timeout": str(TIMEOUT_MS),
            "idle_in_transaction_session_timeout": str(TIMEOUT_MS),
            "application_name": "hermes-admin-query",
        },
    )
    try:
        pairs = [(t, c) for t, cols in hidden["columns"].items() for c in cols]
        reach = await conn.fetchrow(
            _REACH_SQL, schema, hidden["tables"], [t for t, _ in pairs], [c for _, c in pairs]
        )
        if reach is None or reach["privileged"] or reach["tables"] or reach["columns"]:
            raise ss.SiteError(
                f"refused: the {ROLE} login can reach secret tables or columns, or bypasses "
                "row rules; an admin must fix its grants",
                503,
            )
    except BaseException:
        await conn.close()
        raise
    return conn


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        from agent.redact import redact_sensitive_text

        return redact_sensitive_text(value)
    return value


async def query(
    principal: Optional[Principal],
    sql: str,
    *,
    max_rows: Any = MAX_ROWS,
    store: Any = None,
) -> Dict[str, Any]:
    """Run one approved break-glass SELECT for ``principal`` (owner/admin only)."""
    import asyncpg

    from hermes_cli import app_data
    from hermes_cli import data_engines as de

    why = refusal(principal)
    if why:
        raise ss.SiteError(why, 403)
    assert principal is not None
    sql = check_sql(sql)
    try:
        limit = max(1, min(int(max_rows or MAX_ROWS), MAX_ROWS))
    except (TypeError, ValueError):
        raise ss.SiteError("max_rows must be a number") from None
    store = store or app_data._app_store()
    admin = await store.connect()
    try:
        try:
            hidden = await sync_grants(admin, store.schema)
        except asyncpg.InsufficientPrivilegeError:
            hidden = await sync_grants(admin, store.schema, grant=False)
    finally:
        await admin.close()
    started = time.monotonic()
    conn = await _connect(store.dsn, store.schema, hidden)
    try:
        try:
            async with conn.transaction(readonly=True):
                await bind_principal(conn, principal)
                await bind_elevated_reads(conn, True)
                stmt = await conn.prepare(sql)
                columns = [a.name for a in stmt.get_attributes()]
                cursor = await stmt.cursor()
                rows = await cursor.fetch(limit + 1)
        except asyncpg.InsufficientPrivilegeError as exc:
            raise ss.SiteError(
                f"query refused: {exc}. Secret tables and columns can't be read here "
                "(see hidden); name the columns you need instead of *"
            ) from exc
        except asyncpg.PostgresError as exc:
            raise ss.SiteError(f"query failed: {exc}") from exc
    finally:
        await conn.close()
    shaped = de.shape(columns, [[_redact(v) for v in r.values()] for r in rows], max_rows=limit)
    return {
        **shaped,
        "schema": store.schema,
        "ms": int((time.monotonic() - started) * 1000),
        "hidden": hidden,
    }


async def ensure_role(
    conn: Any, *, schema: Optional[str] = None, password: Optional[str] = None
) -> None:
    """Create or re-key the :data:`ROLE` login (``hermes db migrate``).

    With ``schema`` it also gets that schema's non-secret columns
    (:func:`sync_grants`, re-run before each query where the gateway may).
    """
    from hermes_cli.access import _quote_literal

    secret = password or ss._role_password(ROLE, create=False) or secrets.token_urlsafe(32)
    literal = _quote_literal(secret)
    if await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", ROLE):
        await conn.execute(f"ALTER ROLE {ROLE} PASSWORD {literal}")
    else:
        await conn.execute(
            f"CREATE ROLE {ROLE} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE "
            f"NOINHERIT PASSWORD {literal}"
        )
    database = await conn.fetchval("SELECT current_database()")
    await conn.execute(f'GRANT CONNECT ON DATABASE "{database}" TO {ROLE}')
    ss._store_role_password(ROLE, secret)
    if schema:
        await sync_grants(conn, schema)


def summary(sql: str) -> Tuple[str, str]:
    """``(command, description)`` for the approval prompt."""
    return (
        f"site_db admin_query <<'SQL'\n{sql}\nSQL",
        "break-glass read of Aquarium's own database (every person's rows the "
        "owner/admin role can see; secret tables and columns stay hidden). "
        "Approval covers this one query only.",
    )
