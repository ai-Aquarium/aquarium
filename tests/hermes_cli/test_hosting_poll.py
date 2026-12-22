"""Tests for default-off external hosting poller (P8-3 PR 3/4)."""

from __future__ import annotations

import pytest

from hermes_cli.hosting.base import (
    DeploymentInfo,
    HostingProvider,
    LogEntry,
    ProviderAuthError,
    ProviderStatus,
    UsageSummary,
)
from hermes_cli.hosting.poll import poll_once
from hermes_cli.hosting.registry import ExternalHostingRecord, HostingComponentSpec


class _FakeConn:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))

    async def fetchval(self, sql: str, *args):
        return "u_owner"

    async def close(self):
        return None


class _FakeRegistry:
    def __init__(self, records: list[ExternalHostingRecord], conn: _FakeConn) -> None:
        self._records = records
        self._conn = conn

    async def _connect(self):
        return self._conn

    async def list_external_hosting(self, *, connection=None):
        return list(self._records)


class _StubProvider(HostingProvider):
    def __init__(
        self,
        name: str,
        *,
        state: str = "ready",
        spend: float | None = None,
        auth_err: bool = False,
    ):
        super().__init__({})
        self.name = name
        self._state = state
        self._spend = spend
        self._auth_err = auth_err
        self.calls = 0

    async def validate_credential(self) -> bool:
        return not self._auth_err

    async def status(self, resource_ref, *, config=()):
        self.calls += 1
        if self._auth_err:
            raise ProviderAuthError("401 unauthorized")
        return ProviderStatus(
            provider=self.name,
            resource_ref=resource_ref,
            state=self._state,
            detail="ok",
        )

    async def deployments(self, resource_ref, *, limit=10, config=()):
        return [DeploymentInfo(id="d1", state="ready")]

    async def logs(self, resource_ref, *, limit=100, config=()):
        return [LogEntry(timestamp=None, message="ok")]

    async def usage(self, resource_ref, *, config=()):
        return UsageSummary(
            provider=self.name,
            resource_ref=resource_ref,
            spend_usd=self._spend,
        )


@pytest.mark.asyncio
async def test_poll_once_default_off_makes_zero_calls_when_no_external_solutions(monkeypatch):
    conn = _FakeConn()
    reg = _FakeRegistry([], conn)

    def _boom(_name, _creds):
        raise AssertionError("get_provider must not be called when no external rows exist")

    monkeypatch.setattr("hermes_cli.hosting.poll.get_provider", _boom)

    summary = await poll_once(reg)
    assert summary.polled == 0
    assert summary.results == []
    assert conn.executed == []


@pytest.mark.asyncio
async def test_poll_once_aggregates_multi_component_status_spend_and_alerts(monkeypatch):
    conn = _FakeConn()
    rec_ok = ExternalHostingRecord(
        tool_id="tol_1",
        tool_name="billing-portal",
        monthly_spend_cap_usd=50.0,
        components=(
            HostingComponentSpec(role="web", provider="vercel", resource_ref="prj_1"),
            HostingComponentSpec(role="worker", provider="railway", resource_ref="svc_1"),
        ),
    )
    rec_auth = ExternalHostingRecord(
        tool_id="tol_2",
        tool_name="expired-app",
        monthly_spend_cap_usd=20.0,
        components=(
            HostingComponentSpec(role="web", provider="supabase", resource_ref="ref_1"),
        ),
    )
    reg = _FakeRegistry([rec_ok, rec_auth], conn)

    providers = {
        "vercel": _StubProvider("vercel", state="ready", spend=35.0),
        "railway": _StubProvider("railway", state="ready", spend=25.0),
        "supabase": _StubProvider("supabase", auth_err=True),
    }
    monkeypatch.setattr(
        "hermes_cli.hosting.poll.get_provider", lambda name, _creds: providers[name]
    )

    alerts_seen: list[tuple[str, str, list[str]]] = []
    summary = await poll_once(
        reg,
        cred_loader=lambda _p, _n: {"token": "tok"},
        alert_callback=lambda name, state, alerts: alerts_seen.append((name, state, alerts)),
    )

    assert summary.polled == 2
    r1, r2 = summary.results
    assert r1.tool_name == "billing-portal"
    assert r1.state == "ready"
    assert r1.monthly_spend_usd == 60.0
    assert r1.over_cap is True
    assert r1.alerts == ["spend_cap_exceeded"]

    assert r2.tool_name == "expired-app"
    assert r2.state == "auth_required"
    assert r2.alerts == ["auth_required"]

    assert len(alerts_seen) == 2
    assert any("UPDATE tool_hosting" in sql for sql, _ in conn.executed)
    assert any("UPDATE tool_hosting_components" in sql for sql, _ in conn.executed)
