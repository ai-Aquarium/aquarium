"""Read-only Railway Runner hosting adapter (GraphQL v2 over httpx)."""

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

_RAILWAY_GQL = "https://backboard.railway.app/graphql/v2"

_STATE_MAP = {
    "SUCCESS": "ready",
    "ACTIVE": "ready",
    "BUILDING": "building",
    "DEPLOYING": "building",
    "INITIALIZING": "building",
    "QUEUED": "building",
    "FAILED": "error",
    "CRASHED": "error",
    "REMOVED": "degraded",
    "SLEEPING": "degraded",
}

_Q_ME = "query { me { id } }"

_Q_SERVICE_STATUS = """
query ServiceStatus($serviceId: String!, $limit: Int!) {
  service(id: $serviceId) {
    id
    name
    projectId
    deployments(first: $limit) {
      edges {
        node {
          id
          status
          createdAt
          staticUrl
          meta
        }
      }
    }
  }
}
"""

_Q_DEPLOYMENT_LOGS = """
query DeploymentLogs($deploymentId: String!, $limit: Int!) {
  deploymentLogs(deploymentId: $deploymentId, limit: $limit) {
    timestamp
    message
    severity
  }
}
"""

_Q_ESTIMATED_USAGE = """
query EstimatedUsage($projectId: String!) {
  estimatedUsage(projectId: $projectId, measurements: [CPU_USAGE, MEMORY_USAGE_GB]) {
    estimatedValue
    measurement
  }
}
"""


class RailwayProvider(HostingProvider):
    name = "railway"
    credential_kind = "railway-token"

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
            raise ProviderAuthError("railway-token payload is missing 'token'")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    async def _gql(
        self, query: str, variables: Optional[Mapping[str, Any]] = None
    ) -> Dict[str, Any]:
        try:
            async with self._client(_RAILWAY_GQL, self._headers()) as client:
                resp = await client.post(
                    "",
                    json={"query": query, "variables": dict(variables or {})},
                )
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Railway request failed: {redact_text(str(exc), (self._token,))}"
            ) from exc
        if resp.status_code in (401, 403):
            raise ProviderAuthError(f"Railway auth failed (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise ProviderError(
                f"Railway HTTP {resp.status_code}: {redact_text(resp.text[:300], (self._token,))}"
            )
        body = resp.json()
        if isinstance(body, dict) and body.get("errors"):
            msgs = [str(e.get("message") or e) for e in body["errors"] if isinstance(e, dict)]
            joined = "; ".join(msgs) or "GraphQL error"
            if "not authorized" in joined.lower() or "unauthorized" in joined.lower():
                raise ProviderAuthError(f"Railway auth error: {redact_text(joined, (self._token,))}")
            raise ProviderError(f"Railway GraphQL error: {redact_text(joined, (self._token,))}")
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    async def validate_credential(self) -> bool:
        data = await self._gql(_Q_ME)
        me = data.get("me")
        return bool(isinstance(me, dict) and me.get("id"))

    def _parse_deployments(self, service: Mapping[str, Any]) -> List[DeploymentInfo]:
        edges = ((service.get("deployments") or {}).get("edges")) or []
        out: List[DeploymentInfo] = []
        for edge in edges:
            node = edge.get("node") if isinstance(edge, dict) else None
            if not isinstance(node, dict):
                continue
            meta = node.get("meta") if isinstance(node.get("meta"), dict) else {}
            sha = meta.get("commitHash") or meta.get("commitSha")
            raw_url = node.get("staticUrl")
            url = (
                f"https://{raw_url}"
                if isinstance(raw_url, str) and raw_url and not raw_url.startswith("http")
                else raw_url
            )
            out.append(
                DeploymentInfo(
                    id=str(node.get("id") or ""),
                    state=str(node.get("status") or "UNKNOWN"),
                    commit_sha=str(sha) if sha else None,
                    url=url,
                    created_at=str(node.get("createdAt") or "") or None,
                    trigger=str(meta.get("commitMessage") or "")[:120] or None,
                )
            )
        return out

    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        data = await self._gql(_Q_SERVICE_STATUS, {"serviceId": resource_ref, "limit": 1})
        svc = data.get("service")
        if not isinstance(svc, dict):
            return ProviderStatus(
                provider=self.name,
                resource_ref=resource_ref,
                state="not_available",
                detail="Railway service not found",
            )
        deploys = self._parse_deployments(svc)
        latest = deploys[0] if deploys else None
        state = _STATE_MAP.get((latest.state or "").upper(), "unknown") if latest else "ready"
        return ProviderStatus(
            provider=self.name,
            resource_ref=resource_ref,
            state=state,
            url=latest.url if latest else None,
            revision=latest.commit_sha[:7] if latest and latest.commit_sha else None,
            detail=str(svc.get("name") or "") or None,
        )

    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        bounded = max(1, min(int(limit), 50))
        data = await self._gql(
            _Q_SERVICE_STATUS, {"serviceId": resource_ref, "limit": bounded}
        )
        svc = data.get("service")
        return self._parse_deployments(svc) if isinstance(svc, dict) else []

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
        data = await self._gql(
            _Q_DEPLOYMENT_LOGS,
            {"deploymentId": deploys[0].id, "limit": bounded},
        )
        rows = data.get("deploymentLogs") or []
        entries: List[LogEntry] = []
        for row in rows[:bounded]:
            if not isinstance(row, dict):
                continue
            msg = row.get("message") or ""
            if not msg:
                continue
            entries.append(
                LogEntry(
                    timestamp=str(row.get("timestamp") or "") or None,
                    message=redact_text(str(msg), (self._token,)),
                    level=str(row.get("severity") or "") or None,
                    source="railway",
                )
            )
        return entries

    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        project_id = None
        if isinstance(config, Mapping):
            project_id = str(config.get("project_id") or "").strip() or None
        if not project_id:
            data = await self._gql(
                _Q_SERVICE_STATUS, {"serviceId": resource_ref, "limit": 1}
            )
            svc = data.get("service")
            if isinstance(svc, dict):
                project_id = str(svc.get("projectId") or "").strip() or None
        if not project_id:
            return UsageSummary(provider=self.name, resource_ref=resource_ref, spend_usd=None)
        try:
            data = await self._gql(_Q_ESTIMATED_USAGE, {"projectId": project_id})
        except ProviderAuthError:
            raise
        except ProviderError:
            return UsageSummary(
                provider=self.name,
                resource_ref=resource_ref,
                spend_usd=None,
                metrics={"billing_available": False},
            )
        items = data.get("estimatedUsage") or []
        total = 0.0
        metrics: Dict[str, Any] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            val = item.get("estimatedValue")
            m = item.get("measurement")
            if isinstance(val, (int, float)):
                total += float(val)
                if m:
                    metrics[str(m)] = float(val)
        return UsageSummary(
            provider=self.name,
            resource_ref=resource_ref,
            spend_usd=round(total, 4) if metrics else None,
            metrics=metrics,
        )


register_provider("railway", RailwayProvider)
