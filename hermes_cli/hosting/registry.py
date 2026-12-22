"""Composable external-solution hosting registry and C6-gated adoption flow (P8-3).

Additive DDL only (R1): ``tool_hosting`` and ``tool_hosting_components`` are
created lazily on first adoption. On boxes with no adopted external solutions,
``get_hosting()`` and ``list_external_hosting()`` check ``to_regclass`` and
return ``None`` / ``[]`` without creating tables or making provider calls (R2).
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence
from urllib.parse import urlparse

from hermes_cli.access import Principal
from hermes_cli.consent import (
    ApprovalCallback,
    ConsentPolicy,
    evaluate_approval,
    load_consent_policy,
)
from hermes_cli.hosting import list_providers

if TYPE_CHECKING:
    import asyncpg

    from hermes_cli.tools_registry import Tool, ToolRegistry

HOSTING_TABLE = "tool_hosting"
HOSTING_COMPONENTS_TABLE = "tool_hosting_components"

_VALID_ROLE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_VALID_MODES = ("adopt", "managed")
_VALID_REF = re.compile(r"^[^\x00-\x1f\x7f]{1,256}$")
_VALID_SECRET_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


def _hosting_schema_sql() -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {HOSTING_TABLE} (
    tool_id TEXT PRIMARY KEY REFERENCES tools(id) ON DELETE CASCADE,
    tool_name TEXT NOT NULL UNIQUE,
    hosting_mode TEXT NOT NULL DEFAULT 'adopt'
        CHECK (hosting_mode IN ('adopt', 'managed')),
    monthly_spend_cap_usd DOUBLE PRECISION,
    last_status_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    last_usage_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    last_polled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS {HOSTING_COMPONENTS_TABLE} (
    id TEXT PRIMARY KEY,
    tool_id TEXT NOT NULL REFERENCES {HOSTING_TABLE}(tool_id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    resource_ref TEXT NOT NULL,
    credential_provider TEXT,
    credential_name TEXT,
    config_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    last_status_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    last_polled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tool_id, role, provider, resource_ref)
);
CREATE INDEX IF NOT EXISTS {HOSTING_COMPONENTS_TABLE}_tool_id_idx
    ON {HOSTING_COMPONENTS_TABLE} (tool_id);
"""


@dataclass(frozen=True)
class HostingComponentSpec:
    """One composable component attached to an adopted external solution."""

    role: str
    provider: str
    resource_ref: str
    credential_provider: Optional[str] = None
    credential_name: Optional[str] = None
    config: Dict[str, Any] = field(default_factory=dict)
    last_status: Dict[str, Any] = field(default_factory=dict)
    last_polled_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "provider": self.provider,
            "resource_ref": self.resource_ref,
            "credential_provider": self.credential_provider,
            "credential_name": self.credential_name,
            "config": dict(self.config),
            "last_status": dict(self.last_status),
            "last_polled_at": self.last_polled_at,
        }


@dataclass(frozen=True)
class ExternalHostingRecord:
    """Persisted hosting metadata + component list for an external solution."""

    tool_id: str
    tool_name: str
    hosting_mode: str = "adopt"
    monthly_spend_cap_usd: Optional[float] = None
    components: tuple[HostingComponentSpec, ...] = ()
    last_status: Dict[str, Any] = field(default_factory=dict)
    last_usage: Dict[str, Any] = field(default_factory=dict)
    last_polled_at: Optional[str] = None
    mcp_endpoint_ref: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "hosting_mode": self.hosting_mode,
            "monthly_spend_cap_usd": self.monthly_spend_cap_usd,
            "components": [c.to_dict() for c in self.components],
            "last_status": dict(self.last_status),
            "last_usage": dict(self.last_usage),
            "last_polled_at": self.last_polled_at,
            "mcp_endpoint_ref": self.mcp_endpoint_ref,
        }


@dataclass(frozen=True)
class AdoptionResult:
    tool: "Tool"
    hosting: ExternalHostingRecord
    mcp_endpoint_ref: Optional[str]
    approval_mode: str


def _parse_json_col(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def validate_public_url(url: Optional[str]) -> Optional[str]:
    if url is None:
        return None
    cleaned = str(url).strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError(f"public_url must be an http(s) URL with a host: {url!r}")
    return cleaned


def validate_external_mcp_url(url: Optional[str]) -> Optional[str]:
    """Validate an external MCP URL: require ``https://`` and block private networks."""
    if url is None:
        return None
    cleaned = str(url).strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if parsed.scheme != "https" or not host:
        raise ValueError(f"mcp_url must be an https:// URL with a public host: {url!r}")
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ValueError(f"mcp_url host {host!r} may not target a local/private network")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if not ip.is_global:
            raise ValueError(f"mcp_url IP {host!r} must be a globally routable public address")
    elif "." not in host:
        raise ValueError(f"mcp_url host {host!r} must be a public domain name")
    return cleaned


def validate_mcp_secret_ref(slug: str, secret_ref: Optional[str]) -> Optional[str]:
    """Ensure an adopted app's MCP bearer ref is scoped to ``xa-<slug>``."""
    if secret_ref is None:
        return None
    cleaned = str(secret_ref).strip()
    if not cleaned:
        return None
    if not _VALID_SECRET_REF.fullmatch(cleaned):
        raise ValueError(f"invalid mcp_secret_ref {secret_ref!r}")
    prefix = f"xa-{slug}"
    if cleaned != prefix and not cleaned.startswith((f"{prefix}-", f"{prefix}.")):
        raise ValueError(
            f"mcp_secret_ref must be scoped to {prefix!r} (e.g. {prefix!r} or '{prefix}-token')"
        )
    return cleaned


def validate_components(
    components: Sequence[Mapping[str, Any] | HostingComponentSpec],
) -> List[HostingComponentSpec]:
    """Validate and normalize a list of composable external-solution components."""
    from hermes_cli.tools_registry import validate_tool_config

    known = set(list_providers())
    out: List[HostingComponentSpec] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in components:
        if isinstance(raw, HostingComponentSpec):
            role = raw.role
            provider = raw.provider
            resource_ref = raw.resource_ref
            cred_provider = raw.credential_provider
            cred_name = raw.credential_name
            cfg = raw.config
        elif isinstance(raw, Mapping):
            role = str(raw.get("role") or "").strip().lower()
            provider = str(raw.get("provider") or "").strip().lower()
            resource_ref = str(raw.get("resource_ref") or raw.get("ref") or "").strip()
            cred_provider = (
                str(raw.get("credential_provider") or "").strip() or None
            )
            cred_name = str(raw.get("credential_name") or "").strip() or None
            cfg = raw.get("config") or {}
        else:
            raise ValueError("each component must be a mapping or HostingComponentSpec")

        if not _VALID_ROLE.fullmatch(role):
            raise ValueError(
                f"invalid component role {role!r}: use lowercase letters, digits, '-' or '_'"
            )
        if provider not in known:
            raise ValueError(
                f"unknown component provider {provider!r}; supported: {', '.join(sorted(known))}"
            )
        if not resource_ref or not _VALID_REF.fullmatch(resource_ref):
            raise ValueError(f"component {role!r} requires a valid resource_ref")
        if bool(cred_provider) != bool(cred_name):
            raise ValueError(
                f"component {role!r}: credential_provider and credential_name must both be set or both omitted"
            )
        normalized_cfg = validate_tool_config(cfg)
        key = (role, provider, resource_ref)
        if key in seen:
            raise ValueError(f"duplicate component: {role}/{provider}/{resource_ref}")
        seen.add(key)
        out.append(
            HostingComponentSpec(
                role=role,
                provider=provider,
                resource_ref=resource_ref,
                credential_provider=cred_provider,
                credential_name=cred_name,
                config=normalized_cfg,
            )
        )
    return out


async def _table_exists(conn: "asyncpg.Connection", table: str) -> bool:
    return (await conn.fetchval("SELECT to_regclass($1)", table)) is not None


@contextlib.asynccontextmanager
async def _maybe_transaction(conn: "asyncpg.Connection"):
    tx_factory = getattr(conn, "transaction", None)
    if callable(tx_factory):
        async with tx_factory():
            yield
    else:
        yield


async def adopt_external_solution(
    registry: "ToolRegistry",
    principal: Principal,
    slug: str,
    *,
    display_name: Optional[str] = None,
    description: Optional[str] = None,
    public_url: Optional[str] = None,
    components: Sequence[Mapping[str, Any] | HostingComponentSpec] = (),
    monthly_spend_cap_usd: Optional[float] = None,
    hosting_mode: str = "adopt",
    mcp_url: Optional[str] = None,
    mcp_secret_ref: Optional[str] = None,
    visibility: Optional[str] = None,
    approval_policy: Optional[ConsentPolicy] = None,
    approval_callback: Optional[ApprovalCallback] = None,
    require_approval: bool = True,
    connection: Optional["asyncpg.Connection"] = None,
) -> AdoptionResult:
    """Adopt an existing external solution under C6 approval.

    Creates/updates the ``tools`` row (``kind='external'``, ``hosting='external'``),
    persists its composable ``tool_hosting`` + ``tool_hosting_components`` rows,
    and optionally registers a generic ``xa-<slug>`` MCP endpoint.
    """
    if principal.role == "viewer":
        raise PermissionError("viewer principals may not adopt external solutions")
    if hosting_mode not in _VALID_MODES:
        raise ValueError(f"hosting_mode must be one of {_VALID_MODES}, got {hosting_mode!r}")
    if monthly_spend_cap_usd is not None:
        if isinstance(monthly_spend_cap_usd, bool) or float(monthly_spend_cap_usd) < 0:
            raise ValueError("monthly_spend_cap_usd must be a non-negative number")
        monthly_spend_cap_usd = float(monthly_spend_cap_usd)

    norm_url = validate_public_url(public_url)
    norm_mcp_url = validate_external_mcp_url(mcp_url)
    norm_secret_ref = validate_mcp_secret_ref(slug, mcp_secret_ref) if norm_mcp_url else None
    norm_components = validate_components(components)
    mcp_ref = f"xa-{slug}" if norm_mcp_url else None

    approval_mode = "skipped"
    if require_approval:
        policy = approval_policy or load_consent_policy()
        comp_summary = (
            ", ".join(f"{c.role}:{c.provider}({c.resource_ref})" for c in norm_components)
            or "no components"
        )
        decision = evaluate_approval(
            policy,
            reversible=False,
            command=f"hermes tool adopt {slug}",
            description=(
                f"Adopt external solution '{slug}' ({hosting_mode}) "
                f"with [{comp_summary}]"
                + (f", spend cap ${monthly_spend_cap_usd:.2f}/mo" if monthly_spend_cap_usd is not None else "")
                + (f", MCP {mcp_ref}" if mcp_ref else "")
            ),
            approval_callback=approval_callback,
        )
        if not decision.approved:
            raise PermissionError(f"Adoption of external solution {slug!r} was denied")
        approval_mode = decision.mode

    own = connection is None
    conn = connection or await registry._connect()
    try:
        from hermes_cli.mcp_endpoints import ENDPOINTS_TABLE, MCPEndpointRegistry

        existing_row = await conn.fetchrow(
            "SELECT kind, hosting FROM tools WHERE name = $1",
            slug,
        )
        if existing_row is not None:
            existing_kind = existing_row.get("kind")
            existing_hosting = existing_row.get("hosting")
            if existing_hosting == "local" or (
                existing_kind is not None and existing_kind != "external"
            ):
                raise ValueError(
                    f"tool {slug!r} already exists as a {existing_hosting or existing_kind} tool; "
                    "choose a different slug"
                )

        mcp_reg = MCPEndpointRegistry(registry.store)
        await conn.execute(_hosting_schema_sql())
        if norm_mcp_url:
            await mcp_reg.initialize(connection=conn)

        async with _maybe_transaction(conn):
            tool = await registry.create(
                principal,
                slug,
                "external",
                hosting="external",
                status="enabled",
                build_state="ready",
                display_name=display_name or slug,
                description=description,
                public_url=norm_url,
                web_url=norm_url,
                mcp_endpoint_ref=mcp_ref,
                visibility=visibility,
                connection=conn,
            )

            # Clear any orphaned row left for the same slug under an older tool_id
            await conn.execute(
                f"DELETE FROM {HOSTING_TABLE} WHERE tool_name = $1 AND tool_id <> $2",
                tool.name,
                tool.id,
            )
            await conn.execute(
                f"""
                INSERT INTO {HOSTING_TABLE} (tool_id, tool_name, hosting_mode, monthly_spend_cap_usd)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (tool_id) DO UPDATE SET
                    tool_name = EXCLUDED.tool_name,
                    hosting_mode = EXCLUDED.hosting_mode,
                    monthly_spend_cap_usd = EXCLUDED.monthly_spend_cap_usd,
                    updated_at = NOW()
                """,
                tool.id,
                tool.name,
                hosting_mode,
                monthly_spend_cap_usd,
            )
            await conn.execute(
                f"DELETE FROM {HOSTING_COMPONENTS_TABLE} WHERE tool_id = $1",
                tool.id,
            )
            for comp in norm_components:
                await conn.execute(
                    f"""
                    INSERT INTO {HOSTING_COMPONENTS_TABLE} (
                        id, tool_id, role, provider, resource_ref,
                        credential_provider, credential_name, config_json
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                    """,
                    f"thc_{uuid.uuid4().hex}",
                    tool.id,
                    comp.role,
                    comp.provider,
                    comp.resource_ref,
                    comp.credential_provider,
                    comp.credential_name,
                    json.dumps(comp.config, sort_keys=True),
                )

            if norm_mcp_url and mcp_ref:
                transport: Dict[str, Any] = {"type": "http", "url": norm_mcp_url}
                if norm_secret_ref:
                    transport["auth"] = "bearer"
                await mcp_reg.register(
                    principal,
                    mcp_ref,
                    "remote",
                    transport,
                    visibility=tool.visibility,
                    enabled=True,
                    app_kind="external",
                    secret_ref=norm_secret_ref,
                    connection=conn,
                )
            elif await _table_exists(conn, ENDPOINTS_TABLE):
                await conn.execute(
                    f"DELETE FROM {ENDPOINTS_TABLE} WHERE name = $1 AND app_kind = 'external'",
                    f"xa-{slug}",
                )

        record = ExternalHostingRecord(
            tool_id=tool.id,
            tool_name=tool.name,
            hosting_mode=hosting_mode,
            monthly_spend_cap_usd=monthly_spend_cap_usd,
            components=tuple(norm_components),
            mcp_endpoint_ref=mcp_ref,
        )
        return AdoptionResult(
            tool=tool,
            hosting=record,
            mcp_endpoint_ref=mcp_ref,
            approval_mode=approval_mode,
        )
    finally:
        if own:
            await conn.close()


async def get_external_hosting(
    registry: "ToolRegistry",
    tool_name: str,
    *,
    connection: Optional["asyncpg.Connection"] = None,
) -> Optional[ExternalHostingRecord]:
    """Return the hosting record + components for ``tool_name``, or ``None`` if absent."""
    own = connection is None
    conn = connection or await registry._connect()
    try:
        if not await _table_exists(conn, HOSTING_TABLE):
            return None
        row = await conn.fetchrow(
            f"""
            SELECT h.tool_id, h.tool_name, h.hosting_mode, h.monthly_spend_cap_usd,
                   h.last_status_json, h.last_usage_json, h.last_polled_at,
                   t.mcp_endpoint_ref
            FROM {HOSTING_TABLE} h
            LEFT JOIN tools t ON t.id = h.tool_id
            WHERE h.tool_name = $1
            """,
            tool_name,
        )
        if row is None:
            return None
        comp_rows = (
            await conn.fetch(
                f"""
                SELECT role, provider, resource_ref, credential_provider,
                       credential_name, config_json, last_status_json, last_polled_at
                FROM {HOSTING_COMPONENTS_TABLE}
                WHERE tool_id = $1
                ORDER BY created_at ASC, role ASC
                """,
                row["tool_id"],
            )
            if await _table_exists(conn, HOSTING_COMPONENTS_TABLE)
            else []
        )
        return _build_record(row, comp_rows)
    finally:
        if own:
            await conn.close()


async def list_external_hosting(
    registry: "ToolRegistry",
    *,
    connection: Optional["asyncpg.Connection"] = None,
) -> List[ExternalHostingRecord]:
    """Return all adopted external hosting records (empty list if table not yet created)."""
    own = connection is None
    conn = connection or await registry._connect()
    try:
        if not await _table_exists(conn, HOSTING_TABLE):
            return []
        rows = await conn.fetch(
            f"""
            SELECT h.tool_id, h.tool_name, h.hosting_mode, h.monthly_spend_cap_usd,
                   h.last_status_json, h.last_usage_json, h.last_polled_at,
                   t.mcp_endpoint_ref
            FROM {HOSTING_TABLE} h
            LEFT JOIN tools t ON t.id = h.tool_id
            ORDER BY h.tool_name ASC
            """
        )
        if not rows:
            return []
        has_comps = await _table_exists(conn, HOSTING_COMPONENTS_TABLE)
        by_tool: Dict[str, List[Any]] = {}
        if has_comps:
            comp_rows = await conn.fetch(
                f"""
                SELECT tool_id, role, provider, resource_ref, credential_provider,
                       credential_name, config_json, last_status_json, last_polled_at
                FROM {HOSTING_COMPONENTS_TABLE}
                ORDER BY created_at ASC, role ASC
                """
            )
            for cr in comp_rows:
                by_tool.setdefault(cr["tool_id"], []).append(cr)
        return [_build_record(r, by_tool.get(r["tool_id"], [])) for r in rows]
    finally:
        if own:
            await conn.close()


def _build_record(row: Mapping[str, Any], comp_rows: Sequence[Mapping[str, Any]]) -> ExternalHostingRecord:
    comps = tuple(
        HostingComponentSpec(
            role=str(c["role"]),
            provider=str(c["provider"]),
            resource_ref=str(c["resource_ref"]),
            credential_provider=c.get("credential_provider"),
            credential_name=c.get("credential_name"),
            config=_parse_json_col(c.get("config_json")),
            last_status=_parse_json_col(c.get("last_status_json")),
            last_polled_at=c["last_polled_at"].isoformat() if c.get("last_polled_at") else None,
        )
        for c in comp_rows
    )
    polled = row.get("last_polled_at")
    return ExternalHostingRecord(
        tool_id=str(row["tool_id"]),
        tool_name=str(row["tool_name"]),
        hosting_mode=str(row.get("hosting_mode") or "adopt"),
        monthly_spend_cap_usd=row.get("monthly_spend_cap_usd"),
        components=comps,
        last_status=_parse_json_col(row.get("last_status_json")),
        last_usage=_parse_json_col(row.get("last_usage_json")),
        last_polled_at=polled.isoformat() if polled else None,
        mcp_endpoint_ref=row.get("mcp_endpoint_ref"),
    )


async def copy_external_hosting_to_prod(
    connection: "asyncpg.Connection",
    dev: str,
    prod: str,
    *,
    dev_tool_id: str,
    prod_tool_id: str,
    tool_name: str,
) -> bool:
    """Copy a dev adopted external solution's hosting row + components to prod.

    Runs inside ``promote_tool``'s transaction. Returns ``True`` if a hosting
    record existed in ``dev`` and was copied, ``False`` otherwise (R2 no-op).
    """
    if await connection.fetchval(f"SELECT to_regclass('{dev}.{HOSTING_TABLE}')") is None:
        return False
    dev_row = await connection.fetchrow(
        f"""
        SELECT hosting_mode, monthly_spend_cap_usd
        FROM {dev}.{HOSTING_TABLE}
        WHERE tool_id = $1 OR tool_name = $2
        LIMIT 1
        """,
        dev_tool_id,
        tool_name,
    )
    if dev_row is None:
        return False

    await connection.execute(f"SET LOCAL search_path TO {prod}")
    await connection.execute(_hosting_schema_sql())
    await connection.execute(
        f"DELETE FROM {prod}.{HOSTING_TABLE} WHERE tool_name = $1 AND tool_id <> $2",
        tool_name,
        prod_tool_id,
    )
    await connection.execute(
        f"""
        INSERT INTO {prod}.{HOSTING_TABLE}
            (tool_id, tool_name, hosting_mode, monthly_spend_cap_usd)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (tool_id) DO UPDATE SET
            tool_name = EXCLUDED.tool_name,
            hosting_mode = EXCLUDED.hosting_mode,
            monthly_spend_cap_usd = EXCLUDED.monthly_spend_cap_usd,
            updated_at = NOW()
        """,
        prod_tool_id,
        tool_name,
        dev_row["hosting_mode"],
        dev_row["monthly_spend_cap_usd"],
    )
    await connection.execute(
        f"DELETE FROM {prod}.{HOSTING_COMPONENTS_TABLE} WHERE tool_id = $1",
        prod_tool_id,
    )
    if await connection.fetchval(
        f"SELECT to_regclass('{dev}.{HOSTING_COMPONENTS_TABLE}')"
    ) is not None:
        comp_rows = await connection.fetch(
            f"""
            SELECT role, provider, resource_ref, credential_provider,
                   credential_name, config_json
            FROM {dev}.{HOSTING_COMPONENTS_TABLE}
            WHERE tool_id = $1
            ORDER BY created_at ASC, role ASC
            """,
            dev_tool_id,
        )
        for comp in comp_rows:
            cfg = _parse_json_col(comp.get("config_json"))
            await connection.execute(
                f"""
                INSERT INTO {prod}.{HOSTING_COMPONENTS_TABLE} (
                    id, tool_id, role, provider, resource_ref,
                    credential_provider, credential_name, config_json
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                """,
                f"thc_{uuid.uuid4().hex}",
                prod_tool_id,
                comp["role"],
                comp["provider"],
                comp["resource_ref"],
                comp.get("credential_provider"),
                comp.get("credential_name"),
                json.dumps(cfg, sort_keys=True),
            )
    return True
