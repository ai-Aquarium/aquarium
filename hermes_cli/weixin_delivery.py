"""Lazy WeChat (iLink ClawBot) owner-delivery helpers for Needs-you, digest, and cron.

PR2 owns ``gateway.person_weixin_accounts.send_to_owner``. Importing it lazily
keeps PR3 safe when PR2 has not landed yet or when a deployment has no WeChat
accounts configured.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from typing import Any, List, Mapping, Optional

logger = logging.getLogger(__name__)


def weixin_ui_enabled(config: Optional[Mapping[str, Any]] = None) -> bool:
    """Return True when ``platforms.weixin.enabled_in_ui`` is truthy in config."""
    if config is None:
        try:
            from hermes_cli.config import load_config_readonly

            config = load_config_readonly() or {}
        except Exception:
            return False
    platforms = config.get("platforms") if isinstance(config, Mapping) else None
    weixin = platforms.get("weixin") if isinstance(platforms, Mapping) else None
    return bool(isinstance(weixin, Mapping) and weixin.get("enabled_in_ui"))


def list_weixin_accounts(user_id: Optional[str] = None) -> List[dict[str, Any]]:
    """Return known WeChat sources with status dicts (``source_id``, ``owner_user_id``, ``status``).

    Reads from ``hermes_cli.source_registry`` and overlays runtime health from
    ``gateway.person_weixin_accounts`` when available. Never raises.
    """
    try:
        from hermes_cli import source_registry

        sources = source_registry.list_sources(channel="weixin")
    except Exception:
        return []

    health_by_source: dict[str, dict[str, Any]] = {}
    try:
        from gateway import person_weixin_accounts

        get_health = getattr(person_weixin_accounts, "account_health_map", None)
        if callable(get_health):
            raw = get_health()
            if isinstance(raw, dict):
                health_by_source = raw
    except Exception:
        pass

    out: List[dict[str, Any]] = []
    for src in sources:
        owner = str(getattr(src, "owner_user_id", "") or "")
        if user_id is not None and owner != user_id:
            continue
        source_id = str(getattr(src, "source_id", "") or "")
        enabled = bool(getattr(src, "enabled", True))
        health = health_by_source.get(source_id) or {}
        state = health.get("state")
        if not state:
            state = "connected" if enabled else "stopped"
        out.append(
            {
                "source_id": source_id,
                "owner_user_id": owner,
                "enabled": enabled,
                "status": str(state),
            }
        )
    return out


def has_connected_weixin(user_id: Optional[str] = None) -> bool:
    """True when ``user_id`` (or any user when None) has a connected WeChat source."""
    return any(a.get("status") == "connected" for a in list_weixin_accounts(user_id))


async def send_to_owner_wechat(
    owner_user_id: str,
    text: str,
    *,
    media_paths: Optional[List[str]] = None,
) -> bool:
    """Deliver ``text`` (and optional media) to ``owner_user_id`` via their WeChat bot.

    Returns False when the user has no connected WeChat bot, the bot is paused,
    or PR2's ``gateway.person_weixin_accounts.send_to_owner`` is unavailable.
    Never raises.
    """
    if not owner_user_id or not (text or media_paths):
        return False
    try:
        from gateway.person_weixin_accounts import send_to_owner
    except ImportError:
        return False
    try:
        return bool(
            await send_to_owner(owner_user_id, text, media_paths=media_paths)
        )
    except Exception:
        logger.warning(
            "WeChat delivery to owner %s failed", owner_user_id, exc_info=True
        )
        return False


def send_to_owner_wechat_sync(
    owner_user_id: str,
    text: str,
    *,
    media_paths: Optional[List[str]] = None,
    loop: Optional[asyncio.AbstractEventLoop] = None,
    timeout: float = 30.0,
) -> bool:
    """Synchronous wrapper around :func:`send_to_owner_wechat`."""
    if not owner_user_id or not (text or media_paths):
        return False

    coro = send_to_owner_wechat(owner_user_id, text, media_paths=media_paths)
    if loop is not None and getattr(loop, "is_running", lambda: False)():
        try:
            future = asyncio.run_coroutine_threadsafe(coro, loop)
            return bool(future.result(timeout=timeout))
        except Exception:
            logger.warning(
                "WeChat sync delivery on gateway loop failed for %s",
                owner_user_id,
                exc_info=True,
            )
            return False

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            return bool(asyncio.run(coro))
        except Exception:
            logger.warning(
                "WeChat sync delivery failed for %s",
                owner_user_id,
                exc_info=True,
            )
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        try:
            return bool(pool.submit(asyncio.run, coro).result(timeout=timeout))
        except Exception:
            logger.warning(
                "WeChat threaded delivery failed for %s",
                owner_user_id,
                exc_info=True,
            )
            return False
