"""Read-only Vercel hosting adapter (pure httpx, no Vercel CLI)."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

import httpx

from hermes_cli.hosting.base import (
    DeploymentInfo,
    HostingProvider,
    LogEntry,
    ProviderAuthError,
    ProviderError,
    ProviderStatus,
    UsageSummary,
    redact_text,
    register_provider,
)

_VERCEL_API = "https://api.vercel.com"

_STATE_MAP = {
    "READY": "ready",
    "BUILDING": "building",
    "INITIALIZING": "building",
    "QUEUED": "building",
    "ERROR": "error",
    "CANCELED": "degraded",
}


class VercelProvider(HostingProvider):
    name = "vercel"
    credential_kind = "vercel-token"

    def __init__(
        self,
        credential_payload: Mapping[str, Any],
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout: float = 15.0,
    ) -> None:
        super().__init__(credential_payload, transport=transport, timeout=timeout)
        self._token = str(self._payload.get("token") or "").strip()
        if not self._token:
            raise ProviderAuthError("vercel-token payload is missing 'token'")
        self._team_id = str(self._payload.get("team_id") or "").strip() or None

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }

    def _params(self, extra: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = dict(extra or {})
        if self._team_id:
            params["teamId"] = self._team_id
        return params

    async def _get_json(
        self,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        try:
            async with self._client(_VERCEL_API, self._headers()) as client:
                resp = await client.get(path, params=self._params(params))
        except httpx.HTTPError as exc:
            raise ProviderError(f"Vercel request failed: {redact_text(str(exc), (self._token,))}") from exc
        if resp.status_code in (401, 403):
            raise ProviderAuthError(f"Vercel auth failed (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise ProviderError(
                f"Vercel HTTP {resp.status_code}: {redact_text(resp.text[:300], (self._token,))}"
            )
        return resp.json()

    async def validate_credential(self) -> bool:
        data = await self._get_json("/v2/user")
        return bool(isinstance(data, dict) and data.get("user"))

    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        proj = await self._get_json(f"/v9/projects/{resource_ref}")
        deploys = await self.deployments(resource_ref, limit=1, config=config)
        latest = deploys[0] if deploys else None
        state = _STATE_MAP.get((latest.state or "").upper(), "unknown") if latest else "ready"
        url = latest.url if latest and latest.url else None
        if not url and isinstance(proj, dict):
            targets = proj.get("targets") or {}
            prod = targets.get("production") if isinstance(targets, dict) else None
            if isinstance(prod, dict) and prod.get("url"):
                url = f"https://{prod['url']}"
        framework = proj.get("framework") if isinstance(proj, dict) else None
        detail = f"framework={framework}" if framework else None
        return ProviderStatus(
            provider=self.name,
            resource_ref=resource_ref,
            state=state,
            url=url,
            revision=latest.commit_sha[:7] if latest and latest.commit_sha else None,
            detail=detail,
        )

    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        bounded = max(1, min(int(limit), 50))
        data = await self._get_json(
            "/v6/deployments",
            params={"projectId": resource_ref, "limit": bounded},
        )
        rows = data.get("deployments") if isinstance(data, dict) else []
        out: List[DeploymentInfo] = []
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            sha = meta.get("githubCommitSha") or meta.get("gitCommitSha")
            raw_url = item.get("url")
            url = f"https://{raw_url}" if isinstance(raw_url, str) and raw_url and not raw_url.startswith("http") else raw_url
            out.append(
                DeploymentInfo(
                    id=str(item.get("uid") or item.get("id") or ""),
                    state=str(item.get("state") or item.get("readyState") or "UNKNOWN"),
                    commit_sha=str(sha) if sha else None,
                    url=url,
                    created_at=str(item.get("created")) if item.get("created") is not None else None,
                    trigger=str(meta.get("githubCommitMessage") or "")[:120] or None,
                )
            )
        return out

    async def logs(
        self,
        resource_ref: str,
        *,
        limit: int = 100,
        config: Mapping[str, Any] = (),
    ) -> List[LogEntry]:
        bounded = max(1, min(int(limit), 200))
        deploys = await self.deployments(resource_ref, limit=1, config=config)
        if not deploys or not deploys[0].id:
            return []
        data = await self._get_json(
            f"/v2/deployments/{deploys[0].id}/events",
            params={"limit": bounded},
        )
        events = data if isinstance(data, list) else (data.get("events") if isinstance(data, dict) else [])
        entries: List[LogEntry] = []
        for ev in (events or [])[:bounded]:
            if not isinstance(ev, dict):
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            raw_msg = ev.get("text") or payload.get("text") or ev.get("message") or ""
            if not raw_msg:
                continue
            entries.append(
                LogEntry(
                    timestamp=str(ev.get("created") or ev.get("date") or "") or None,
                    message=redact_text(str(raw_msg), (self._token,)),
                    level=str(ev.get("type") or "") or None,
                    source="vercel",
                )
            )
        return entries

    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        # Vercel billing/usage endpoints vary by plan; gracefully return metadata-only
        # summary if the token lacks billing scope instead of failing polling.
        try:
            async with self._client(_VERCEL_API, self._headers()) as client:
                resp = await client.get(
                    "/v2/usage",
                    params=self._params({"projectId": resource_ref}),
                )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Vercel usage request failed: {redact_text(str(exc), (self._token,))}") from exc
        if resp.status_code == 401:
            raise ProviderAuthError("Vercel auth failed (HTTP 401)")
        if resp.status_code in (403, 404):
            return UsageSummary(
                provider=self.name,
                resource_ref=resource_ref,
                spend_usd=None,
                metrics={"billing_available": False},
            )
        if resp.status_code >= 400:
            raise ProviderError(f"Vercel usage HTTP {resp.status_code}")
        data = resp.json() if resp.content else {}
        spend = None
        if isinstance(data, dict):
            raw_spend = data.get("totalCostUsd") or data.get("spend_usd")
            if isinstance(raw_spend, (int, float)):
                spend = float(raw_spend)
        return UsageSummary(
            provider=self.name,
            resource_ref=resource_ref,
            spend_usd=spend,
            period_start=data.get("from") if isinstance(data, dict) else None,
            period_end=data.get("to") if isinstance(data, dict) else None,
            metrics={"billing_available": spend is not None},
        )


register_provider("vercel", VercelProvider)
