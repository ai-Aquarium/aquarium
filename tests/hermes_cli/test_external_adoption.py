"""Tests for generic external-solution adoption (P8-3 PR 2/4)."""

from __future__ import annotations

import argparse
from unittest.mock import AsyncMock

import pytest

from hermes_cli.access import Principal
from hermes_cli.consent import ConsentPolicy
from hermes_cli.hosting.registry import (
    HOSTING_COMPONENTS_TABLE,
    HOSTING_TABLE,
    adopt_external_solution,
    get_external_hosting,
    list_external_hosting,
    validate_components,
    validate_public_url,
)
from hermes_cli.tool_cmd import _parse_component_flag, register_tool_subparser
from hermes_cli.tools_registry import Tool, ToolConfigError


def _owner() -> Principal:
    return Principal(user_id="u_owner", role="owner", display="Owner")


def _viewer() -> Principal:
    return Principal(user_id="u_viewer", role="viewer", display="Viewer")


class _FakeConn:
    """Minimal asyncpg-like connection recording SQL calls for adoption tests."""

    def __init__(self, *, tables_exist: bool = False) -> None:
        self.tables_exist = tables_exist
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))
        if f"CREATE TABLE IF NOT EXISTS {HOSTING_TABLE}" in sql:
            self.tables_exist = True

    async def fetchval(self, sql: str, *args):
        if "to_regclass" in sql:
            return args[0] if self.tables_exist else None
        return None

    async def fetchrow(self, sql: str, *args):
        return None

    async def fetch(self, sql: str, *args):
        return []

    async def close(self):
        return None


class _FakeRegistry:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn
        self.store = object()
        self.created_calls: list[dict] = []

    async def _connect(self):
        return self._conn

    async def create(self, principal, name, kind, **kwargs) -> Tool:
        self.created_calls.append({"principal": principal, "name": name, "kind": kind, **kwargs})
        return Tool(
            id=f"tool_{name}",
            name=name,
            kind=kind,
            stack="nextjs-node",
            owner_user_id=principal.user_id,
            visibility=kwargs.get("visibility") or f"private:{principal.user_id}",
            mode="prod",
            status=kwargs.get("status", "enabled"),
            mcp_endpoint_ref=kwargs.get("mcp_endpoint_ref"),
            web_url=kwargs.get("web_url"),
            config_json={},
            hosting=kwargs.get("hosting"),
            display_name=kwargs.get("display_name"),
            public_url=kwargs.get("public_url"),
            build_state=kwargs.get("build_state"),
        )


def test_validate_components_composable_and_strict():
    comps = validate_components(
        [
            {
                "role": "web",
                "provider": "vercel",
                "resource_ref": "prj_1",
                "credential_provider": "vercel",
                "credential_name": "vercel-own",
            },
            {
                "role": "worker",
                "provider": "railway",
                "resource_ref": "svc_1",
                "credential_provider": "railway",
                "credential_name": "railway-own",
            },
            {"role": "database", "provider": "supabase", "resource_ref": "suparef1"},
            {"role": "source", "provider": "github", "resource_ref": "org/repo", "config": {"branch": "main"}},
        ]
    )
    assert len(comps) == 4
    assert [c.provider for c in comps] == ["vercel", "railway", "supabase", "github"]

    with pytest.raises(ValueError, match="unknown component provider"):
        validate_components([{"role": "web", "provider": "unknown_cloud", "resource_ref": "x"}])

    with pytest.raises(ValueError, match="duplicate component"):
        validate_components(
            [
                {"role": "web", "provider": "vercel", "resource_ref": "prj_1"},
                {"role": "web", "provider": "vercel", "resource_ref": "prj_1"},
            ]
        )

    with pytest.raises(ValueError, match="both be set"):
        validate_components(
            [
                {
                    "role": "web",
                    "provider": "vercel",
                    "resource_ref": "prj_1",
                    "credential_provider": "vercel",
                }
            ]
        )

    with pytest.raises(ToolConfigError):
        validate_components(
            [
                {
                    "role": "web",
                    "provider": "vercel",
                    "resource_ref": "prj_1",
                    "config": {"HERMES_BAD": "1"},
                }
            ]
        )


def test_validate_public_url():
    assert validate_public_url("https://app.example.com") == "https://app.example.com"
    assert validate_public_url(None) is None
    with pytest.raises(ValueError, match="http\\(s\\) URL"):
        validate_public_url("javascript:alert(1)")


@pytest.mark.asyncio
async def test_adopt_external_enforces_c6_approval_and_viewer_block():
    conn = _FakeConn()
    reg = _FakeRegistry(conn)

    with pytest.raises(PermissionError, match="viewer"):
        await adopt_external_solution(reg, _viewer(), "demo", require_approval=False)

    with pytest.raises(PermissionError, match="denied"):
        await adopt_external_solution(
            reg,
            _owner(),
            "demo",
            approval_policy=ConsentPolicy(auto_approve_reversible=True),
            approval_callback=lambda _cmd, _desc, **_kw: "deny",
        )
    assert reg.created_calls == []
    assert conn.executed == []


@pytest.mark.asyncio
async def test_adopt_external_persists_composable_components_and_optional_mcp(monkeypatch):
    conn = _FakeConn()
    reg = _FakeRegistry(conn)

    mcp_calls: list[dict] = []

    class _FakeMCPRegistry:
        def __init__(self, _store) -> None:
            pass

        async def initialize(self, *, connection=None):
            return None

        async def register(self, principal, name, kind, transport, **kwargs):
            mcp_calls.append({"name": name, "kind": kind, "transport": transport, **kwargs})
            return AsyncMock(name=name)

    monkeypatch.setattr("hermes_cli.mcp_endpoints.MCPEndpointRegistry", _FakeMCPRegistry)

    res = await adopt_external_solution(
        reg,
        _owner(),
        "billing-portal",
        display_name="Billing Portal",
        public_url="https://billing.example.com",
        monthly_spend_cap_usd=60.0,
        components=[
            {"role": "web", "provider": "vercel", "resource_ref": "prj_1"},
            {"role": "worker", "provider": "railway", "resource_ref": "svc_1"},
            {"role": "database", "provider": "supabase", "resource_ref": "supa_1"},
            {"role": "source", "provider": "github", "resource_ref": "acme/billing"},
        ],
        mcp_url="https://billing.example.com/api/ops-mcp",
        mcp_secret_ref="billing-mcp-bearer",
        approval_callback=lambda _cmd, _desc, **_kw: "once",
    )

    assert res.tool.kind == "external"
    assert res.tool.hosting == "external"
    assert res.mcp_endpoint_ref == "xa-billing-portal"
    assert res.approval_mode == "prompted"
    assert len(res.hosting.components) == 4

    # Generic xa-<slug> MCP registered with bearer ref (no app-specific token names)
    assert len(mcp_calls) == 1
    assert mcp_calls[0]["name"] == "xa-billing-portal"
    assert mcp_calls[0]["app_kind"] == "external"
    assert mcp_calls[0]["secret_ref"] == "billing-mcp-bearer"
    assert mcp_calls[0]["transport"] == {
        "type": "http",
        "url": "https://billing.example.com/api/ops-mcp",
        "auth": "bearer",
    }

    # All 4 component INSERTs executed
    comp_inserts = [s for s, _ in conn.executed if f"INSERT INTO {HOSTING_COMPONENTS_TABLE}" in s]
    assert len(comp_inserts) == 4


@pytest.mark.asyncio
async def test_adopt_external_without_mcp_and_r2_default_off():
    conn = _FakeConn(tables_exist=False)
    reg = _FakeRegistry(conn)

    # R2: before any adoption, reads return None / [] without creating tables
    assert await get_external_hosting(reg, "anything") is None
    assert await list_external_hosting(reg) == []
    assert conn.executed == []

    # Adopt a minimal Railway + GitHub worker with no Vercel, Supabase, or MCP
    res = await adopt_external_solution(
        reg,
        _owner(),
        "invoice-sync",
        components=[
            {"role": "worker", "provider": "railway", "resource_ref": "svc_sync"},
            {"role": "source", "provider": "github", "resource_ref": "acme/invoice-sync"},
        ],
        require_approval=False,
    )
    assert res.mcp_endpoint_ref is None
    assert len(res.hosting.components) == 2


def test_cli_adopt_component_parser():
    parsed = _parse_component_flag("worker:railway:svc_123@railway/railway-own")
    assert parsed == {
        "role": "worker",
        "provider": "railway",
        "resource_ref": "svc_123",
        "credential_provider": "railway",
        "credential_name": "railway-own",
    }
    no_cred = _parse_component_flag("source:github:acme/repo")
    assert no_cred == {"role": "source", "provider": "github", "resource_ref": "acme/repo"}

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    register_tool_subparser(sub)
    args = parser.parse_args(
        [
            "tool",
            "adopt",
            "my-app",
            "--url",
            "https://my-app.example.com",
            "--component",
            "web:vercel:prj_1@vercel/v-own",
            "--spend-cap",
            "45",
        ]
    )
    assert args.tool_action == "adopt"
    assert args.name == "my-app"
    assert args.spend_cap == 45.0
    assert args.component == ["web:vercel:prj_1@vercel/v-own"]
