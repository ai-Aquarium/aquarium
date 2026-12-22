"""Tests for hermes_cli/hosting/ adapters and non-materialized hosting credentials."""

from __future__ import annotations

import json

import httpx
import pytest

from hermes_cli.credential_store import (
    CREDENTIAL_KINDS,
    FileCredentialStore,
    merge_kept_secrets,
    redact_payload,
    validate_payload,
)
from hermes_cli.hosting import (
    ProviderAuthError,
    ProviderNotBuilt,
    get_provider,
    list_providers,
    redact_text,
)


class _Principal:
    def __init__(self, user_id: str = "u_owner") -> None:
        self.user_id = user_id


def test_redact_text_strips_tokens_and_jwts():
    raw = (
        "Authorization: Bearer super_secret_tok_12345 "
        "ghp_abcdefghijklmnopqrstuvwxyz123456 "
        "SUPABASE_SERVICE_ROLE_KEY=eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZSJ9.sig123456 "
        "custom=my-explicit-token"
    )
    cleaned = redact_text(raw, extra_secrets=("my-explicit-token",))
    assert "super_secret_tok_12345" not in cleaned
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "my-explicit-token" not in cleaned
    assert "[REDACTED]" in cleaned


def test_provider_registry_and_stubs():
    names = list_providers()
    for expected in ("vercel", "railway", "supabase", "github", "git"):
        assert expected in names

    for stub in ("aws_amplify", "alibaba_fc"):
        p = get_provider(stub, {"token": "t"})
        with pytest.raises(ProviderNotBuilt):
            import asyncio

            asyncio.run(p.status("ref"))


@pytest.mark.asyncio
async def test_vercel_provider_read_and_redaction():
    secret = "vcp_live_secret_token_999"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        assert request.url.params.get("teamId") == "team_abc"
        path = request.url.path
        if path == "/v2/user":
            return httpx.Response(200, json={"user": {"id": "u1"}})
        if path == "/v9/projects/prj_1":
            return httpx.Response(200, json={"id": "prj_1", "framework": "nextjs"})
        if path == "/v6/deployments":
            return httpx.Response(
                200,
                json={
                    "deployments": [
                        {
                            "uid": "dpl_1",
                            "state": "READY",
                            "url": "app.example.com",
                            "created": 1734800000,
                            "meta": {
                                "githubCommitSha": "a83f19cdeadbeef",
                                "githubCommitMessage": "deploy",
                            },
                        }
                    ]
                },
            )
        if path == "/v2/deployments/dpl_1/events":
            return httpx.Response(
                200,
                json=[
                    {"created": 1734800001, "text": f"token={secret} ok", "type": "stdout"},
                ],
            )
        if path == "/v2/usage":
            return httpx.Response(200, json={"totalCostUsd": 24.6})
        return httpx.Response(404)

    provider = get_provider(
        "vercel",
        {"token": secret, "team_id": "team_abc"},
        transport=httpx.MockTransport(handler),
    )
    assert await provider.validate_credential() is True
    st = await provider.status("prj_1")
    assert st.state == "ready"
    assert st.revision == "a83f19c"
    assert st.url == "https://app.example.com"

    logs = await provider.logs("prj_1", limit=10)
    assert len(logs) == 1
    assert secret not in logs[0].message
    assert "[REDACTED]" in logs[0].message

    usage = await provider.usage("prj_1")
    assert usage.spend_usd == pytest.approx(24.6)


@pytest.mark.asyncio
async def test_vercel_auth_error_maps_to_provider_auth_error():
    transport = httpx.MockTransport(lambda _req: httpx.Response(401, json={"error": "bad token"}))
    provider = get_provider("vercel", {"token": "expired"}, transport=transport)
    with pytest.raises(ProviderAuthError):
        await provider.status("prj_1")


@pytest.mark.asyncio
async def test_railway_provider_graphql_status_logs_usage():
    secret = "rw_secret_token_777"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        body = json.loads(request.content)
        q = body["query"]
        if "me {" in q:
            return httpx.Response(200, json={"data": {"me": {"id": "usr_1"}}})
        if "ServiceStatus" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "service": {
                            "id": "svc_1",
                            "name": "pipeline-runner",
                            "projectId": "proj_1",
                            "deployments": {
                                "edges": [
                                    {
                                        "node": {
                                            "id": "dep_1",
                                            "status": "SUCCESS",
                                            "createdAt": "2026-12-22T12:00:00Z",
                                            "staticUrl": "runner.up.railway.app",
                                            "meta": {"commitHash": "4f02b11abcdef"},
                                        }
                                    }
                                ]
                            },
                        }
                    }
                },
            )
        if "DeploymentLogs" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "deploymentLogs": [
                            {
                                "timestamp": "2026-12-22T12:01:00Z",
                                "message": f"API_KEY={secret} heartbeat ok",
                                "severity": "info",
                            }
                        ]
                    }
                },
            )
        if "EstimatedUsage" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "estimatedUsage": [
                            {"measurement": "CPU_USAGE", "estimatedValue": 5.25},
                            {"measurement": "MEMORY_USAGE_GB", "estimatedValue": 2.95},
                        ]
                    }
                },
            )
        return httpx.Response(400)

    provider = get_provider(
        "railway", {"token": secret}, transport=httpx.MockTransport(handler)
    )
    assert await provider.validate_credential() is True
    st = await provider.status("svc_1")
    assert st.state == "ready"
    assert st.revision == "4f02b11"
    assert st.detail == "pipeline-runner"

    logs = await provider.logs("svc_1")
    assert len(logs) == 1
    assert secret not in logs[0].message
    assert "[REDACTED]" in logs[0].message

    usage = await provider.usage("svc_1")
    assert usage.spend_usd == pytest.approx(8.2)


@pytest.mark.asyncio
async def test_supabase_management_provider_metadata_only():
    secret = "sbp_secret_mgmt_token_12345"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        path = request.url.path
        if path == "/v1/projects":
            return httpx.Response(200, json=[{"id": "ref1"}])
        if path == "/v1/projects/ref1":
            return httpx.Response(
                200,
                json={
                    "id": "ref1",
                    "status": "ACTIVE_HEALTHY",
                    "region": "ap-southeast-1",
                    "database": {"version": "15.6"},
                },
            )
        if path == "/v1/projects/ref1/database/migrations":
            return httpx.Response(200, json=[{"version": "20261220", "name": "init"}])
        if path == "/v1/projects/ref1/analytics/endpoints/logs.all":
            return httpx.Response(
                200,
                json={"result": [{"timestamp": "t1", "event_message": f"Bearer {secret}"}]},
            )
        return httpx.Response(404)

    provider = get_provider(
        "supabase", {"token": secret}, transport=httpx.MockTransport(handler)
    )
    assert await provider.validate_credential() is True
    st = await provider.status("ref1")
    assert st.state == "ready"
    assert st.revision == "15.6"
    assert "ap-southeast-1" in (st.detail or "")

    migrations = await provider.deployments("ref1")
    assert len(migrations) == 1 and migrations[0].id == "20261220"

    logs = await provider.logs("ref1")
    assert len(logs) == 1 and secret not in logs[0].message


@pytest.mark.asyncio
async def test_github_provider_status_commits_and_workflows():
    secret = "ghp_secret_github_token_99999"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        path = request.url.path
        if path == "/user":
            return httpx.Response(200, json={"login": "octocat"})
        if path == "/repos/acme/app":
            return httpx.Response(
                200,
                json={
                    "default_branch": "main",
                    "private": True,
                    "html_url": "https://github.com/acme/app",
                    "open_issues_count": 3,
                },
            )
        if path == "/repos/acme/app/commits/main":
            return httpx.Response(200, json={"sha": "abcdef1234567890"})
        if path == "/repos/acme/app/commits":
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "abcdef1234567890",
                        "html_url": "https://github.com/acme/app/commit/abcdef1",
                        "commit": {
                            "message": "fix: runner\n\ndetails",
                            "author": {"date": "2026-12-22T11:00:00Z"},
                        },
                    }
                ],
            )
        if path == "/repos/acme/app/actions/runs":
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "name": "CI",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": "abcdef1234567890",
                            "updated_at": "2026-12-22T11:05:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    provider = get_provider(
        "github", {"token": secret}, transport=httpx.MockTransport(handler)
    )
    assert await provider.validate_credential() is True
    st = await provider.status("acme/app")
    assert st.state == "ready"
    assert st.revision == "main@abcdef1"

    commits = await provider.deployments("acme/app", limit=5)
    assert len(commits) == 1 and commits[0].trigger == "fix: runner"

    runs = await provider.logs("acme/app")
    assert len(runs) == 1 and "workflow=CI" in runs[0].message


@pytest.mark.asyncio
async def test_hosting_credential_kinds_are_redacted_and_never_materialized(tmp_path):
    hosting_kinds = (
        ("vercel", "vercel-token", {"token": "vcp_tok_1", "team_id": "team_1", "label": "Prod"}),
        ("railway", "railway-token", {"token": "rw_tok_1", "workspace_id": "ws_1"}),
        ("supabase", "supabase-management", {"token": "sbp_tok_1", "org_slug": "org1"}),
        ("external-mcp", "external-mcp-token", {"token": "mcp_tok_1", "endpoint_url": "https://x.test/mcp"}),
    )

    store = FileCredentialStore(tmp_path / "credentials")
    principal = _Principal("u_owner")

    for provider, kind, payload in hosting_kinds:
        spec = CREDENTIAL_KINDS[kind]
        assert spec.materialize is False
        assert spec.keep_secrets_on_put is True
        validate_payload(kind, payload)
        assert "token" not in redact_payload(kind, payload)

        # keep_secrets_on_put preserves token on metadata-only edit
        merged = merge_kept_secrets(kind, {"label": "Updated"}, payload)
        assert merged["token"] == payload["token"]

        cred = await store.put(
            principal,
            provider=provider,
            name=f"{provider}-own",
            kind=kind,
            payload=payload,
            visibility="private:u_owner",
        )
        assert "token" not in cred.redacted()["payload"]

    # Materialization directory must remain absent/empty for non-materialized kinds.
    mat_dir = tmp_path / "credentials-materialized"
    assert not mat_dir.exists() or list(mat_dir.rglob("*")) == []
