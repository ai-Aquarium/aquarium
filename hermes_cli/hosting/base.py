"""Base contracts, dataclasses, secret redaction, and registry for external hosting adapters.

Every adapter in ``hermes_cli/hosting/`` is:
* Read-only (v1 adopt-only contract: no provisioning, deploys, or teardown).
* Pure HTTP via ``httpx`` (never shells out to vendor CLIs).
* Secret-safe: tokens stay in-process inside the adapter instance and all log
  lines pass through :func:`redact_text` before leaving the adapter.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

import httpx


class ProviderError(Exception):
    """Base error raised by a hosting provider adapter."""


class ProviderAuthError(ProviderError):
    """Raised on 401/403 from a provider — surfaces as 'not_available', never 'down'."""


class ProviderNotBuilt(ProviderError):
    """Raised for provider slugs reserved in the catalog but not yet implemented."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    resource_ref: str
    state: str  # ready | building | degraded | error | not_available | unknown
    url: Optional[str] = None
    revision: Optional[str] = None
    detail: Optional[str] = None
    checked_at: str = field(default_factory=utc_now_iso)


@dataclass(frozen=True)
class DeploymentInfo:
    id: str
    state: str
    commit_sha: Optional[str] = None
    url: Optional[str] = None
    created_at: Optional[str] = None
    trigger: Optional[str] = None


@dataclass(frozen=True)
class LogEntry:
    timestamp: Optional[str]
    message: str
    level: Optional[str] = None
    source: Optional[str] = None


@dataclass(frozen=True)
class UsageSummary:
    provider: str
    resource_ref: str
    spend_usd: Optional[float] = None
    period_start: Optional[str] = None
    period_end: Optional[str] = None
    metrics: Dict[str, Any] = field(default_factory=dict)


# Patterns that look like tokens, bearer headers, JWTs, or secret env assignments.
_REDACT_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"',;]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
        r"\1[REDACTED]",
    ),
    # Common vendor token prefixes (GitHub, Supabase, Stripe, OpenAI, Vercel, Railway)
    (
        re.compile(
            r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat|sbp|sk_live|sk_test|vcp|rk_live)_[A-Za-z0-9_-]{8,}\b"
        ),
        "[REDACTED]",
    ),
    # JWTs (three base64url segments starting with eyJ)
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b"),
        "[REDACTED]",
    ),
    # KEY=value / TOKEN=value / SECRET=value / PASSWORD=value
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|PRIVATE_KEY|SERVICE_ROLE_KEY|ACCESS_KEY|AUTH_KEY)[A-Z0-9_]*\s*[:=]\s*)([^\s\"',;]+)"
        ),
        r"\1[REDACTED]",
    ),
)

_MAX_LOG_LINE_LEN = 2000


def redact_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Strip common credential patterns and any explicit secret values from ``text``."""
    out = str(text or "")
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "[REDACTED]")
    for pattern, repl in _REDACT_PATTERNS:
        out = pattern.sub(repl, out)
    if len(out) > _MAX_LOG_LINE_LEN:
        out = out[:_MAX_LOG_LINE_LEN] + "… [truncated]"
    return out


class HostingProvider(ABC):
    """Read-only adapter interface for an external hosting/service component."""

    name: str = ""
    credential_kind: str = ""

    def __init__(
        self,
        credential_payload: Mapping[str, Any],
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout: float = 15.0,
    ) -> None:
        self._payload = dict(credential_payload or {})
        self._transport = transport
        self._timeout = timeout

    def _client(self, base_url: str, headers: Mapping[str, str]) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=base_url,
            headers=dict(headers),
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    @abstractmethod
    async def validate_credential(self) -> bool:
        """Return True if the credential authenticates cleanly; raise ProviderAuthError on 401/403."""

    @abstractmethod
    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        """Return normalized health/status for ``resource_ref``."""

    @abstractmethod
    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        """Return recent deployments/revisions for ``resource_ref``."""

    @abstractmethod
    async def logs(
        self,
        resource_ref: str,
        *,
        limit: int = 100,
        config: Mapping[str, Any] = (),
    ) -> List[LogEntry]:
        """Return bounded, secret-redacted log entries for ``resource_ref``."""

    @abstractmethod
    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        """Return usage/spend metadata for ``resource_ref``."""


class _StubProvider(HostingProvider):
    """Placeholder for reserved provider slugs not yet built."""

    def __init__(
        self,
        provider_name: str,
        credential_payload: Mapping[str, Any],
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout: float = 15.0,
    ) -> None:
        super().__init__(credential_payload, transport=transport, timeout=timeout)
        self.name = provider_name

    def _raise(self) -> None:
        raise ProviderNotBuilt(
            f"Hosting provider {self.name!r} is not implemented yet."
        )

    async def validate_credential(self) -> bool:
        self._raise()
        return False

    async def status(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> ProviderStatus:
        self._raise()
        raise AssertionError("unreachable")

    async def deployments(
        self,
        resource_ref: str,
        *,
        limit: int = 10,
        config: Mapping[str, Any] = (),
    ) -> List[DeploymentInfo]:
        self._raise()
        raise AssertionError("unreachable")

    async def logs(
        self,
        resource_ref: str,
        *,
        limit: int = 100,
        config: Mapping[str, Any] = (),
    ) -> List[LogEntry]:
        self._raise()
        raise AssertionError("unreachable")

    async def usage(
        self, resource_ref: str, *, config: Mapping[str, Any] = ()
    ) -> UsageSummary:
        self._raise()
        raise AssertionError("unreachable")


ProviderFactory = Callable[..., HostingProvider]
_REGISTRY: Dict[str, ProviderFactory] = {}


def register_provider(name: str, factory: ProviderFactory) -> None:
    _REGISTRY[name.strip().lower()] = factory


def list_providers() -> Tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def get_provider(
    name: str,
    credential_payload: Mapping[str, Any],
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout: float = 15.0,
) -> HostingProvider:
    key = (name or "").strip().lower()
    factory = _REGISTRY.get(key)
    if factory is None:
        raise ProviderNotBuilt(f"Unknown hosting provider: {name!r}")
    return factory(credential_payload, transport=transport, timeout=timeout)


def _make_stub(provider_name: str) -> ProviderFactory:
    def _factory(
        credential_payload: Mapping[str, Any],
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout: float = 15.0,
    ) -> HostingProvider:
        return _StubProvider(
            provider_name,
            credential_payload,
            transport=transport,
            timeout=timeout,
        )

    return _factory


# Reserved provider slugs from tool_scaffold.PROVIDERS not yet implemented.
for _stub_name in ("aws_amplify", "alibaba_fc"):
    register_provider(_stub_name, _make_stub(_stub_name))
