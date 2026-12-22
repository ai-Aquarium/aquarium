"""Read-only Supabase Management API adapter (metadata only, pure httpx)."""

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

_SUPABASE_MGMT_API = "https://api.supabase.com/v1"

_STATE_MAP = {
    "ACTIVE_HEALTHY": "ready",
    "COMING_UP": "building",
    "GOING_DOWN": "degraded",
    "INACTIVE": "degraded",
    "PAUSED": "degraded",
    "PAUSE_FAILED": "error",
    "RESTORE_FAILED": "error",
    "ACTIVE_UNHEALTHY": "error",
}


class SupabaseManagementProvider(HostingProvider):
    name = "supabase"
    credential_kind = "supabase-management"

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
            raise ProviderAuthError("supabase-management payload is missing 'token'")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }

    async def _get_json(self, path: str, *, allow_missing: bool = False) -> Any:
        try:
            async with self._client(_SUPABASE_MGMT_API, self._headers()) as client:
                resp = await client.get(path)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Supabase request failed: {redact_text(str(exc), (self._token,))}"
            ) from exc
        if resp.status_code in (401, 403):
            raise ProviderAuthError(f"Supabase auth failed (HTTP {resp.status_code})")
        if allow_missing and resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ProviderError(
                f"Supabase HTTP {resp.status_code}: {redact_text(resp.text[:300], (self._token,))}"
            )
        return resp.json() if resp.content else {}

    async def validate_credential(self) -> bool:
        data = await self._get_json("/projects")
        return isinstance(data, list)

    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        proj = await self._get_json(f"/projects/{resource_ref}")
        if not isinstance(proj, dict):
            return ProviderStatus(
                provider=self.name,
                resource_ref=resource_ref,
                state="not_available",
            )
        raw_status = str(proj.get("status") or "").upper()
        state = _STATE_MAP.get(raw_status, "unknown")
        region = proj.get("region")
        db = proj.get("database") if isinstance(proj.get("database"), dict) else {}
        pg_ver = db.get("version")
        parts = [p for p in (region, f"pg {pg_ver}" if pg_ver else None) if p]
        return ProviderStatus(
            provider=self.name,
            resource_ref=resource_ref,
            state=state,
            url=f"https://supabase.com/dashboard/project/{resource_ref}",
            revision=str(pg_ver) if pg_ver else None,
            detail=" · ".join(parts) if parts else raw_status or None,
        )

    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        bounded = max(1, min(int(limit), 50))
        rows = await self._get_json(
            f"/projects/{resource_ref}/database/migrations", allow_missing=True
        )
        if not isinstance(rows, list):
            return []
        out: List[DeploymentInfo] = []
        for item in rows[:bounded]:
            if not isinstance(item, dict):
                continue
            ver = str(item.get("version") or "")
            out.append(
                DeploymentInfo(
                    id=ver,
                    state="APPLIED",
                    commit_sha=ver or None,
                    trigger=str(item.get("name") or "") or None,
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
        data = await self._get_json(
            f"/projects/{resource_ref}/analytics/endpoints/logs.all",
            allow_missing=True,
        )
        rows = data.get("result") if isinstance(data, dict) else []
        entries: List[LogEntry] = []
        for row in (rows or [])[:bounded]:
            if not isinstance(row, dict):
                continue
            msg = row.get("event_message") or row.get("message") or ""
            if not msg:
                continue
            entries.append(
                LogEntry(
                    timestamp=str(row.get("timestamp") or "") or None,
                    message=redact_text(str(msg), (self._token,)),
                    level=str(row.get("level") or "") or None,
                    source="supabase",
                )
            )
        return entries

    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        proj = await self._get_json(f"/projects/{resource_ref}")
        metrics: Dict[str, Any] = {}
        if isinstance(proj, dict):
            for key in ("region", "status", "organization_id"):
                if proj.get(key) is not None:
                    metrics[key] = proj[key]
        return UsageSummary(
            provider=self.name,
            resource_ref=resource_ref,
            spend_usd=None,
            metrics=metrics,
        )


register_provider("supabase", SupabaseManagementProvider)
