"""agent-home upload size limits (Settings → Uploads).

Stored in the default profile's config.yaml under ``agent_home.uploads``:

* ``max_bytes`` — the largest file anyone may upload without asking
  (1 GB when unset or hand-edited to something invalid);
* ``approved_max_bytes`` — the hard limit: a bigger file needs an owner or
  admin to approve its upload (``hermes_cli.upload_approvals``), and nothing
  above this is accepted (5 GB by default, never below ``max_bytes``).

agent-home enforces both on every upload route and in the composers'
pre-check; owner/admin change them through ``PUT /api/agent-home/uploads``.
"""

from __future__ import annotations

from typing import Any, Dict

DEFAULT_MAX_BYTES = 1024**3
DEFAULT_APPROVED_MAX_BYTES = 5 * 1024**3
MIN_MAX_BYTES = 1024**2
MAX_MAX_BYTES = 1024**4


def _section(config: Dict[str, Any]) -> Dict[str, Any]:
    agent_home = config.get("agent_home")
    uploads = agent_home.get("uploads") if isinstance(agent_home, dict) else None
    return uploads if isinstance(uploads, dict) else {}


def _valid(value: Any) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and MIN_MAX_BYTES <= value <= MAX_MAX_BYTES
    )


def upload_max_bytes(config: Dict[str, Any]) -> int:
    value = _section(config).get("max_bytes")
    return value if _valid(value) else DEFAULT_MAX_BYTES


def approved_max_bytes(config: Dict[str, Any]) -> int:
    """The hard limit; never below the no-approval limit."""
    value = _section(config).get("approved_max_bytes")
    hard = value if _valid(value) else DEFAULT_APPROVED_MAX_BYTES
    return max(hard, upload_max_bytes(config))


def _range_error(field: str) -> ValueError:
    return ValueError(
        f"{field} must be a whole number between {MIN_MAX_BYTES} (1 MB) "
        f"and {MAX_MAX_BYTES} (1 TB)."
    )


def set_upload_limits(
    config: Dict[str, Any],
    *,
    max_bytes: Any = None,
    approved_max_bytes: Any = None,
) -> Dict[str, int]:
    """Store the given limits in *config*; ``ValueError`` when invalid.

    A limit left as ``None`` keeps its current value. The hard limit may not
    end up below the no-approval limit.
    """
    if max_bytes is not None and not _valid(max_bytes):
        raise _range_error("max_bytes")
    if approved_max_bytes is not None and not _valid(approved_max_bytes):
        raise _range_error("approved_max_bytes")
    new_max = max_bytes if max_bytes is not None else upload_max_bytes(config)
    stored_hard = _section(config).get("approved_max_bytes")
    new_hard = (
        approved_max_bytes
        if approved_max_bytes is not None
        else (stored_hard if _valid(stored_hard) else DEFAULT_APPROVED_MAX_BYTES)
    )
    if approved_max_bytes is not None and new_hard < new_max:
        raise ValueError(
            "approved_max_bytes (the largest upload with approval) cannot be "
            "below max_bytes (the largest upload without approval)."
        )
    agent_home = config.get("agent_home")
    if not isinstance(agent_home, dict):
        agent_home = config["agent_home"] = {}
    uploads = agent_home.get("uploads")
    if not isinstance(uploads, dict):
        uploads = agent_home["uploads"] = {}
    if max_bytes is not None:
        uploads["max_bytes"] = max_bytes
    if approved_max_bytes is not None:
        uploads["approved_max_bytes"] = approved_max_bytes
    return upload_settings(config)


def set_upload_max_bytes(config: Dict[str, Any], value: Any) -> int:
    """Store the no-approval limit in *config*; ``ValueError`` when out of range."""
    if value is None:
        raise _range_error("max_bytes")
    set_upload_limits(config, max_bytes=value)
    return value


def upload_settings(config: Dict[str, Any]) -> Dict[str, int]:
    return {
        "max_bytes": upload_max_bytes(config),
        "default_max_bytes": DEFAULT_MAX_BYTES,
        "approved_max_bytes": approved_max_bytes(config),
        "default_approved_max_bytes": DEFAULT_APPROVED_MAX_BYTES,
        "min_max_bytes": MIN_MAX_BYTES,
        "max_max_bytes": MAX_MAX_BYTES,
    }
