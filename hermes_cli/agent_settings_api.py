"""HTTP routes for the agent's iteration budget — what agent-home settings edits.

``agent.max_turns`` is the number of model calls one agent session may make
before it stops mid-task. Every chat, cron job and kanban worker reads it when
its session starts, so a change here reaches the next session, never one
already running.

Owner only: the budget bounds how much any session on this box may spend.

Mounted by ``web_server.py`` beside the goals router.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/registry/agent-settings")

MAX_TURNS_KEY = "agent.max_turns"
MAX_TURNS_MIN = 1
MAX_TURNS_MAX = 10000


def _default_max_turns() -> int:
    from hermes_cli.config import DEFAULT_CONFIG

    return int(DEFAULT_CONFIG["agent"]["max_turns"])


def _current_max_turns() -> int:
    from hermes_cli.config import load_config

    value = (load_config().get("agent") or {}).get("max_turns")
    try:
        return int(value) if value else _default_max_turns()
    except (TypeError, ValueError):
        return _default_max_turns()


def _is_managed() -> bool:
    from hermes_cli import managed_scope
    from hermes_cli.config import is_managed

    return bool(is_managed() or managed_scope.is_key_managed(MAX_TURNS_KEY))


def _payload() -> dict[str, Any]:
    return {
        "max_turns": _current_max_turns(),
        "default_max_turns": _default_max_turns(),
        "min": MAX_TURNS_MIN,
        "max": MAX_TURNS_MAX,
        "managed": _is_managed(),
        "effective": "next_session",
    }


async def _resolve_principal(request: Request):
    from hermes_cli.web_server import _comms_resolve_principal

    return await _comms_resolve_principal(request, allow_as=False)


@router.get("")
async def get_agent_settings(request: Request) -> dict[str, Any]:
    await _resolve_principal(request)
    return _payload()


@router.patch("")
async def update_agent_settings(request: Request) -> dict[str, Any]:
    """Set ``agent.max_turns`` in config.yaml. Owner only."""
    principal = await _resolve_principal(request)
    if not principal.is_owner:
        raise HTTPException(
            status_code=403, detail="Only the owner may change the iteration limit"
        )
    body = await request.json()
    raw = body.get("max_turns") if isinstance(body, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HTTPException(status_code=400, detail="max_turns must be a whole number")
    if not MAX_TURNS_MIN <= raw <= MAX_TURNS_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"max_turns must be between {MAX_TURNS_MIN} and {MAX_TURNS_MAX}",
        )
    if _is_managed():
        raise HTTPException(
            status_code=409,
            detail="The iteration limit is managed by your administrator",
        )

    from hermes_cli.config import read_raw_config, save_config

    config = read_raw_config()
    agent = dict(config.get("agent") or {})
    agent["max_turns"] = raw
    config["agent"] = agent
    config.pop("max_turns", None)
    save_config(config, preserve_keys={("agent", "max_turns")})
    logger.info("agent.max_turns set to %d by %s", raw, principal.user_id)
    return _payload()
