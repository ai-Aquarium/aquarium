"""Safety gates, origin locking, SSRF/DNS-rebinding checks, and config for ``hermes app clone``.

All behavioral settings live under ``apps.clone`` in ``config.yaml`` (no new
non-secret ``HERMES_*`` env vars).
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any, Callable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

DEFAULT_CLONE_CONFIG: dict[str, Any] = {
    "enabled": False,
    "raw_retention_days": 7,
    "capture_timeout_seconds": 300,
    "memory_max_mb": 1536,
    "max_network_body_bytes": 524288,
    "rea_prefix": "/opt/aquarium/rea",
    "node_prefix": "/opt/aquarium/node",
    "browsers_path": "/opt/aquarium/browsers",
}

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_RFC1918_172 = ipaddress.ip_network("172.16.0.0/12")
_METADATA_NET = ipaddress.ip_network("169.254.0.0/16")
_PRIVATE_TLDS = (".localhost", ".local", ".lan", ".internal")


class CloneSafetyError(ValueError):
    """Base error for clone safety gate refusals."""


class CloneDisabledError(CloneSafetyError):
    """Raised when ``apps.clone.enabled`` is False."""


class ApprovalRequiredError(CloneSafetyError):
    """Raised when a capture/analyze step is attempted without human approval."""


class OriginNotAllowedError(CloneSafetyError):
    """Raised when a URL or redirect escapes the clone's approved origins."""


class UnsafeTargetError(CloneSafetyError):
    """Raised when a target URL resolves to a private, loopback, or metadata IP."""


def get_clone_config(config: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Return merged ``apps.clone`` settings from *config* (or loaded ``config.yaml``)."""
    cfg = dict(DEFAULT_CLONE_CONFIG)
    if config is None:
        try:
            from hermes_cli.config import load_config

            config = load_config()
        except Exception:
            config = {}
    apps_section = config.get("apps") if isinstance(config, Mapping) else None
    clone_section = apps_section.get("clone") if isinstance(apps_section, Mapping) else None
    if isinstance(clone_section, Mapping):
        for key, default in DEFAULT_CLONE_CONFIG.items():
            if key in clone_section and clone_section[key] is not None:
                cfg[key] = clone_section[key]
    return cfg


def require_clone_enabled(config: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Return clone config or raise :class:`CloneDisabledError` when disabled."""
    cfg = get_clone_config(config)
    if not bool(cfg.get("enabled", False)):
        raise CloneDisabledError(
            "App cloning is disabled (apps.clone.enabled is false in config.yaml)."
        )
    return cfg


def normalize_origin(url_or_origin: str) -> str:
    """Return canonical ``scheme://host[:port]`` for an ``http``/``https`` URL."""
    raw = (url_or_origin or "").strip()
    if not raw:
        raise UnsafeTargetError("Target URL must not be empty.")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise UnsafeTargetError(
            f"Unsupported URL scheme {scheme!r}; only http and https are allowed."
        )
    if parsed.username or parsed.password:
        raise UnsafeTargetError("Target URLs must not contain embedded credentials.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeTargetError(f"Target URL has no hostname: {raw!r}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeTargetError(f"Invalid port in URL {raw!r}: {exc}") from exc
    if ":" in host and not host.startswith("["):
        host_fmt = f"[{host}]"
    else:
        host_fmt = host
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host_fmt}"
    return f"{scheme}://{host_fmt}:{port}"


def is_public_ip(addr: str, *, allow_loopback: bool = False) -> bool:
    """Return True iff *addr* is a globally routable public IP (or loopback when explicitly allowed)."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if allow_loopback and ip.is_loopback:
        return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        if ip in _RFC1918_172 or ip in _CGNAT_NET or ip in _METADATA_NET:
            return False
    return True


def _default_resolver(hostname: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    ips: List[str] = []
    for _, _, _, _, sockaddr in infos:
        ip_str = sockaddr[0]
        if ip_str not in ips:
            ips.append(ip_str)
    return ips


def resolve_public_ips(
    hostname: str,
    *,
    port: int = 443,
    resolver: Optional[Callable[[str, int], Sequence[str]]] = None,
    allow_loopback: bool = False,
) -> List[str]:
    """Resolve *hostname* twice (DNS-rebinding check) and require every IP to be public.

    Returns the sorted list of verified IP strings suitable for nftables egress rules.
    """
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeTargetError("Hostname must not be empty.")

    # Literal IP address
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        ip_str = str(ip_obj)
        if not is_public_ip(ip_str, allow_loopback=allow_loopback):
            raise UnsafeTargetError(
                f"Target IP {ip_str} is private, loopback, or link-local and is refused."
            )
        return [ip_str]

    if not allow_loopback and (host == "localhost" or host.endswith(_PRIVATE_TLDS)):
        raise UnsafeTargetError(f"Target hostname {host!r} is a local/private name and is refused.")

    resolve_fn = resolver or _default_resolver
    try:
        first = list(resolve_fn(host, port))
        second = list(resolve_fn(host, port))
    except socket.gaierror as exc:
        raise UnsafeTargetError(f"DNS resolution failed for {host!r}: {exc}") from exc

    if not first or not second:
        raise UnsafeTargetError(f"DNS resolution returned no addresses for {host!r}.")

    # Check every address from both resolutions; also detect DNS rebinding where
    # the second lookup introduces a non-public IP or changes away from the first set.
    all_ips = set(first) | set(second)
    for ip_str in all_ips:
        if not is_public_ip(ip_str, allow_loopback=allow_loopback):
            raise UnsafeTargetError(
                f"Target hostname {host!r} resolved to non-public IP {ip_str} (SSRF/DNS-rebinding refused)."
            )
    if set(first) != set(second):
        raise UnsafeTargetError(
            f"Target hostname {host!r} changed DNS records between lookups ({sorted(first)} vs {sorted(second)}); refusing possible DNS rebinding."
        )
    return sorted(all_ips)


def validate_origin_allowed(url: str, allowed_origins: Sequence[str]) -> str:
    """Return canonical origin of *url* if it is in *allowed_origins*, else raise."""
    origin = normalize_origin(url)
    normalized_allowed = {normalize_origin(o) for o in allowed_origins}
    if origin not in normalized_allowed:
        raise OriginNotAllowedError(
            f"Origin {origin!r} is not in approved origins {sorted(normalized_allowed)}."
        )
    return origin


def validate_target_url(
    url: str,
    *,
    allowed_origins: Optional[Sequence[str]] = None,
    resolver: Optional[Callable[[str, int], Sequence[str]]] = None,
    allow_loopback: bool = False,
) -> Tuple[str, List[str]]:
    """Validate *url* against origin lock, ``_url_is_private``, and DNS-rebinding checks.

    Returns ``(canonical_origin, verified_ips)``.
    """
    origin = normalize_origin(url)
    if allowed_origins is not None:
        validate_origin_allowed(url, allowed_origins)

    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    # Reuse Aquarium's existing browser SSRF guard as a first layer when no custom
    # resolver is injected and loopback is not explicitly permitted.
    if resolver is None and not allow_loopback:
        try:
            from tools.browser_tool import _url_is_private

            if _url_is_private(url):
                raise UnsafeTargetError(
                    f"Target URL {url!r} was rejected by Aquarium's private-URL SSRF guard."
                )
        except ImportError:
            pass

    verified_ips = resolve_public_ips(
        host,
        port=port,
        resolver=resolver,
        allow_loopback=allow_loopback,
    )
    return origin, verified_ips


def assert_same_origin_redirect(
    initial_url: str,
    final_url: str,
    allowed_origins: Sequence[str],
) -> None:
    """Refuse redirects that cross to a different origin or escape *allowed_origins*."""
    initial_origin = normalize_origin(initial_url)
    final_origin = normalize_origin(final_url)
    if final_origin != initial_origin:
        raise OriginNotAllowedError(
            f"Refused cross-origin redirect from {initial_origin!r} to {final_origin!r}."
        )
    validate_origin_allowed(final_url, allowed_origins)
