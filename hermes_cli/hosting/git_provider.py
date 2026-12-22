"""Read-only GitHub repository adapter (reuses existing ``github-token`` credential kind)."""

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

_GITHUB_API = "https://api.github.com"


class GitHubProvider(HostingProvider):
    name = "github"
    credential_kind = "github-token"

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
            raise ProviderAuthError("github-token payload is missing 'token'")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _validate_repo_ref(self, resource_ref: str) -> str:
        ref = (resource_ref or "").strip().strip("/")
        if ref.count("/") != 1 or any(not part for part in ref.split("/")):
            raise ProviderError(
                f"GitHub resource_ref must be 'owner/repo', got {resource_ref!r}"
            )
        return ref

    async def _get_json(
        self,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        allow_missing: bool = False,
    ) -> Any:
        try:
            async with self._client(_GITHUB_API, self._headers()) as client:
                resp = await client.get(path, params=dict(params or {}))
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"GitHub request failed: {redact_text(str(exc), (self._token,))}"
            ) from exc
        if resp.status_code in (401, 403):
            raise ProviderAuthError(f"GitHub auth failed (HTTP {resp.status_code})")
        if allow_missing and resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ProviderError(
                f"GitHub HTTP {resp.status_code}: {redact_text(resp.text[:300], (self._token,))}"
            )
        return resp.json() if resp.content else {}

    async def validate_credential(self) -> bool:
        data = await self._get_json("/user")
        return bool(isinstance(data, dict) and data.get("login"))

    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        repo_ref = self._validate_repo_ref(resource_ref)
        repo = await self._get_json(f"/repos/{repo_ref}")
        if not isinstance(repo, dict):
            return ProviderStatus(
                provider=self.name,
                resource_ref=repo_ref,
                state="not_available",
            )
        branch = (
            str(config.get("branch") or "").strip()
            if isinstance(config, Mapping)
            else ""
        ) or str(repo.get("default_branch") or "main")
        head = await self._get_json(
            f"/repos/{repo_ref}/commits/{branch}", allow_missing=True
        )
        sha = str(head.get("sha") or "") if isinstance(head, dict) else ""
        return ProviderStatus(
            provider=self.name,
            resource_ref=repo_ref,
            state="ready",
            url=str(repo.get("html_url") or f"https://github.com/{repo_ref}"),
            revision=f"{branch}@{sha[:7]}" if sha else branch,
            detail="private" if repo.get("private") else "public",
        )

    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        repo_ref = self._validate_repo_ref(resource_ref)
        bounded = max(1, min(int(limit), 50))
        params: Dict[str, Any] = {"per_page": bounded}
        if isinstance(config, Mapping) and config.get("branch"):
            params["sha"] = str(config["branch"])
        rows = await self._get_json(f"/repos/{repo_ref}/commits", params=params)
        if not isinstance(rows, list):
            return []
        out: List[DeploymentInfo] = []
        for item in rows[:bounded]:
            if not isinstance(item, dict):
                continue
            sha = str(item.get("sha") or "")
            commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
            author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
            msg = str(commit.get("message") or "").splitlines()[0][:120] if commit.get("message") else None
            out.append(
                DeploymentInfo(
                    id=sha[:12],
                    state="COMMITTED",
                    commit_sha=sha or None,
                    url=str(item.get("html_url") or "") or None,
                    created_at=str(author.get("date") or "") or None,
                    trigger=msg,
                )
            )
        return out

    async def logs(
        self,
        resource_ref: str,
        *,
        limit: int = 20,
        config: Mapping[str, Any] = (),
    ) -> List[LogEntry]:
        repo_ref = self._validate_repo_ref(resource_ref)
        bounded = max(1, min(int(limit), 50))
        data = await self._get_json(
            f"/repos/{repo_ref}/actions/runs",
            params={"per_page": bounded},
            allow_missing=True,
        )
        runs = data.get("workflow_runs") if isinstance(data, dict) else []
        entries: List[LogEntry] = []
        for run in (runs or [])[:bounded]:
            if not isinstance(run, dict):
                continue
            summary = (
                f"workflow={run.get('name')} status={run.get('status')} "
                f"conclusion={run.get('conclusion')} sha={str(run.get('head_sha') or '')[:7]}"
            )
            entries.append(
                LogEntry(
                    timestamp=str(run.get("updated_at") or run.get("created_at") or "") or None,
                    message=redact_text(summary, (self._token,)),
                    level=str(run.get("conclusion") or run.get("status") or "") or None,
                    source="github",
                )
            )
        return entries

    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        repo_ref = self._validate_repo_ref(resource_ref)
        repo = await self._get_json(f"/repos/{repo_ref}")
        metrics: Dict[str, Any] = {}
        if isinstance(repo, dict):
            for key in ("default_branch", "private", "open_issues_count"):
                if repo.get(key) is not None:
                    metrics[key] = repo[key]
        return UsageSummary(
            provider=self.name,
            resource_ref=repo_ref,
            spend_usd=None,
            metrics=metrics,
        )


register_provider("github", GitHubProvider)
register_provider("git", GitHubProvider)
