"""External hosting provider adapters (read-only, pure httpx)."""

from hermes_cli.hosting.base import (
    DeploymentInfo,
    HostingProvider,
    LogEntry,
    ProviderAuthError,
    ProviderError,
    ProviderNotBuilt,
    ProviderStatus,
    UsageSummary,
    get_provider,
    list_providers,
    redact_text,
    register_provider,
)

# Register built-in providers on package import.
from hermes_cli.hosting import git_provider as _git_provider  # noqa: F401
from hermes_cli.hosting import railway as _railway  # noqa: F401
from hermes_cli.hosting import supabase_mgmt as _supabase_mgmt  # noqa: F401
from hermes_cli.hosting import vercel as _vercel  # noqa: F401

__all__ = [
    "DeploymentInfo",
    "HostingProvider",
    "LogEntry",
    "ProviderAuthError",
    "ProviderError",
    "ProviderNotBuilt",
    "ProviderStatus",
    "UsageSummary",
    "get_provider",
    "list_providers",
    "redact_text",
    "register_provider",
]
