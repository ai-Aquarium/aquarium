"""Per-person WeChat (iLink ClawBot) bots in the gateway.

A person binds their own WeChat bot by scanning a QR code in agent-home
(``hermes_cli/weixin_api.py``). That saves the bot token as their private
``weixin-bot`` credential (provider ``weixin``, name = iLink bot id) and
registers a ``weixin`` source in the box registry whose ``credential_ref``
points at it. For every enabled ``weixin`` source with an enabled route to a
profile this gateway serves, the gateway runs one isolated ``WeixinAdapter``
(``extra["isolated"]``: no ``WEIXIN_*`` env fallback) and:

* accepts only direct chats from the scanner's iLink user id (adapter
  ``dm_policy="allowlist"`` + ``allow_from`` at intake, re-checked in
  :meth:`_person_wx_authorization`); groups are off;
* handles every message as the source's owner (``internal_user_id`` is
  stamped from the owner, never resolved from the sender);
* replies through the same bot (``account_id = "weixin:<ilink bot id>"``), so
  each ``(bot, peer)`` pair has its own session.

The install-wide bot configured from ``WEIXIN_*`` (``hermes gateway setup``)
keeps running as before and is never run twice here. Adding, pausing or
removing one source starts/stops only that bot: the API touches
``$HERMES_HOME/weixin_accounts.changed`` and the loop below re-reads within a
few seconds (and periodically anyway).

Each running bot's :meth:`WeixinAdapter.health` is written to
``$HERMES_HOME/weixin/runtime/<bot id>.json`` so the web API (another
process) can show its status; :func:`send_to_owner` is the delivery helper
for Needs-you / digests / scheduled messages.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

from gateway.config import Platform, PlatformConfig

logger = logging.getLogger(__name__)

ACCOUNT_PREFIX = "weixin:"
CREDENTIAL_KIND = "weixin-bot"
CREDENTIAL_PROVIDER = "weixin"
CHANGE_MARKER = "weixin_accounts.changed"
#: A health file older than this means the gateway is not running the bot.
HEALTH_STALE_SECONDS = 60.0
_POLL_SECONDS = 5.0
_FULL_RESYNC_SECONDS = 60.0
_REGISTRY_TIMEOUT = 10.0

#: Running per-person adapters of this process: account key -> (adapter, spec).
_LIVE: Dict[str, Tuple[Any, "WeixinAccountSpec"]] = {}


@dataclass(frozen=True)
class WeixinAccountSpec:
    source_id: str
    account_id: str          # iLink bot id (``ilink_bot_id``)
    owner_user_id: str
    peer_user_id: str        # the scanner's iLink user id, the only sender
    token: str
    base_url: str = ""
    profile: str = "default"   # the enabled route that handles its messages
    #: The profile whose home holds the bot's credential and health file.
    home: Optional[Path] = field(default=None, compare=False)

    @property
    def account_key(self) -> str:
        return f"{ACCOUNT_PREFIX}{self.account_id}"

    @property
    def fingerprint(self) -> str:
        raw = (
            f"{self.source_id}|{self.owner_user_id}|{self.peer_user_id}|{self.token}"
            f"|{self.base_url}|{self.profile}"
        )
        return hashlib.sha256(raw.encode()).hexdigest()


def account_key(account_id: str) -> str:
    return f"{ACCOUNT_PREFIX}{account_id}"


def safe_base_url(value: Any) -> str:
    """``value`` when it is an https iLink endpoint under ``weixin.qq.com``, else ``""``.

    A stored credential's ``base_url`` is never trusted as-is: the gateway
    polls it with the bot token, so anything else falls back to the default.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError:
        parsed, port = None, None
    host = ((parsed.hostname if parsed else "") or "").lower()
    if (
        parsed is None
        or parsed.scheme != "https"
        or parsed.username or parsed.password
        or port not in (None, 443)
        or not (host == "weixin.qq.com" or host.endswith(".weixin.qq.com"))
    ):
        logger.warning("Ignoring a WeChat base_url outside https://*.weixin.qq.com")
        return ""
    return raw.rstrip("/")


def credential_profile(source: Any) -> str:
    """The profile whose credential store holds the source's bot token."""
    return str((getattr(source, "credential_ref", None) or {}).get("profile") or "default")


def routed_profile(source: Any) -> Optional[str]:
    """The profile that handles the source's messages: an enabled route.

    The credential's own profile when its route is on, else the first other
    enabled route; ``None`` when every route is off.
    """
    enabled = sorted(
        str(r.profile_slug) for r in getattr(source, "routes", None) or () if getattr(r, "enabled", False)
    )
    if not enabled:
        return None
    home = credential_profile(source)
    return home if home in enabled else enabled[0]


def profile_home(profile: str) -> Optional[Path]:
    from hermes_cli import source_registry as registry

    entry = registry._registry_entry(profile)
    return entry.hermes_home if entry is not None else None


def profile_scope(profile: str):
    """Enter ``profile``'s runtime scope (its config, credential store, home)."""
    home = profile_home(profile)
    if home is None:
        return nullcontext()
    from hermes_cli.console_scope import _scoped_to

    return _scoped_to(home)


async def profile_credentials(profile: str) -> List[Any]:
    """Every ``weixin-bot`` credential in ``profile``'s own store."""
    from hermes_cli.credential_store import default_credential_store

    with profile_scope(profile):
        return await default_credential_store().resolve_by_kind(CREDENTIAL_KIND, provider=CREDENTIAL_PROVIDER)


async def source_credential(source: Any) -> Optional[Any]:
    """The source owner's credential for its bot, read from the source's profile."""
    for cred in await profile_credentials(credential_profile(source)):
        if (
            cred.owner_user_id == source.owner_user_id
            and str((cred.payload or {}).get("account_id") or "") == source.address
        ):
            return cred
    return None


def touch_change_marker(hermes_home: Optional[Path] = None) -> None:
    """Tell a running gateway to re-read the per-person WeChat bots now."""
    from hermes_constants import get_hermes_home

    path = Path(hermes_home or get_hermes_home()) / CHANGE_MARKER
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(time.time()))
    except OSError:
        logger.debug("could not touch %s", path, exc_info=True)


def _health_dir(hermes_home: Optional[Path] = None) -> Path:
    from hermes_constants import get_hermes_home

    return Path(hermes_home or get_hermes_home()) / "weixin" / "runtime"


def _health_path(account_id: str, hermes_home: Optional[Path] = None) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._@-]", "_", str(account_id)) or "_"
    return _health_dir(hermes_home) / f"{safe}.json"


def write_health(account_id: str, health: Dict[str, Any], hermes_home: Optional[Path] = None) -> None:
    path = _health_path(account_id, hermes_home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({**health, "updated_at": time.time()}))
        os.replace(tmp, path)
    except OSError:
        logger.debug("could not write %s", path, exc_info=True)


def clear_health(account_id: str, hermes_home: Optional[Path] = None) -> None:
    try:
        _health_path(account_id, hermes_home).unlink()
    except OSError:
        pass


def read_health(account_id: str, hermes_home: Optional[Path] = None) -> Dict[str, Any]:
    """The bot's last reported health; ``state == "disconnected"`` when the
    gateway does not run it (no file, or not refreshed lately)."""
    live = _LIVE.get(account_key(account_id))
    if live is not None:
        return _adapter_health(live[0])
    empty = {"state": "disconnected", "paused_until": None, "last_error": None, "last_inbound_at": None}
    try:
        data = json.loads(_health_path(account_id, hermes_home).read_text())
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict) or time.time() - float(data.get("updated_at") or 0) > HEALTH_STALE_SECONDS:
        return {**empty, "last_error": data.get("last_error") if isinstance(data, dict) else None}
    state = data.get("state") if data.get("state") in ("connected", "paused", "stopped") else "disconnected"
    paused_until = data.get("paused_until")
    if state == "paused" and paused_until is not None and float(paused_until) <= time.time():
        state, paused_until = "connected", None
    return {
        "state": state,
        "paused_until": paused_until,
        "last_error": data.get("last_error"),
        "last_inbound_at": data.get("last_inbound_at"),
    }


def _adapter_health(adapter: Any) -> Dict[str, Any]:
    try:
        health = dict(adapter.health())
    except Exception:
        logger.debug("weixin adapter health() failed", exc_info=True)
        return {"state": "stopped", "paused_until": None, "last_error": None, "last_inbound_at": None}
    return {
        "state": health.get("state") if health.get("state") in ("connected", "paused", "stopped") else "stopped",
        "paused_until": health.get("paused_until"),
        "last_error": health.get("last_error"),
        "last_inbound_at": health.get("last_inbound_at"),
    }


def desired_weixin_accounts(
    sources: Iterable[Any],
    credentials: Mapping[str, Iterable[Any]],
    *,
    served: Iterable[str],
    install_account_id: str = "",
    homes: Optional[Mapping[str, Optional[Path]]] = None,
) -> Dict[str, WeixinAccountSpec]:
    """Enabled ``weixin`` sources routed to a ``served`` profile, with their owner's credential.

    ``credentials`` maps a profile to the ``weixin-bot`` credentials in its
    store. A source runs only when one of its enabled routes is served here
    and the credential in its ``credential_ref`` profile belongs to the
    source's owner, is for the same bot, and records the scanner's iLink user
    id. The install-wide ``WEIXIN_*`` bot never runs here.
    """
    served = set(served)
    by_key: Dict[Tuple[str, str, str], Any] = {}
    for profile, creds in credentials.items():
        for cred in creds:
            if getattr(cred, "kind", "") != CREDENTIAL_KIND:
                continue
            payload = getattr(cred, "payload", None) or {}
            bot = str(payload.get("account_id") or "").strip()
            if bot:
                by_key[(profile, str(cred.owner_user_id), bot)] = cred
    specs: Dict[str, WeixinAccountSpec] = {}
    for source in sources:
        if getattr(source, "channel", "") != "weixin" or not getattr(source, "enabled", False):
            continue
        handler = routed_profile(source)
        if handler is None or handler not in served:
            continue
        if install_account_id and source.address == install_account_id:
            logger.warning("WeChat bot %s is the install's own bot; not run as a person's bot", source.address)
            continue
        cred_profile = credential_profile(source)
        cred = by_key.get((cred_profile, source.owner_user_id, source.address))
        payload = (getattr(cred, "payload", None) or {}) if cred is not None else {}
        token = str(payload.get("token") or "").strip()
        peer = str(payload.get("user_id") or "").strip()
        if not token or not peer:
            continue
        spec = WeixinAccountSpec(
            source_id=str(source.source_id),
            account_id=source.address,
            owner_user_id=source.owner_user_id,
            peer_user_id=peer,
            token=token,
            base_url=safe_base_url(payload.get("base_url")),
            profile=handler,
            home=(homes or {}).get(cred_profile),
        )
        specs[spec.account_key] = spec
    return specs


def platform_config(spec: WeixinAccountSpec) -> PlatformConfig:
    """The isolated adapter config for one person's bot (never env-backed)."""
    extra: Dict[str, Any] = {
        "isolated": True,
        "account_id": spec.account_id,
        "token": spec.token,
        "dm_policy": "allowlist",
        "allow_from": [spec.peer_user_id],
        "owner_user_id": spec.owner_user_id,
        "group_policy": "disabled",
    }
    if safe_base_url(spec.base_url):
        extra["base_url"] = safe_base_url(spec.base_url)
    return PlatformConfig(enabled=True, token=spec.token, extra=extra)


class PersonWeixinAccountsMixin:
    """Lifecycle + routing for per-person WeChat bots on ``GatewayRunner``."""

    def _person_wx_adapters(self) -> Dict[str, Any]:
        adapters = getattr(self, "_person_wx_adapter_map", None)
        if adapters is None:
            adapters = self._person_wx_adapter_map = {}
        return adapters

    def _person_wx_specs(self) -> Dict[str, WeixinAccountSpec]:
        specs = getattr(self, "_person_wx_spec_map", None)
        if specs is None:
            specs = self._person_wx_spec_map = {}
        return specs

    def _person_wx_authorization(self, source: Any) -> Optional[bool]:
        """``None`` for any other source; else whether the sender may use the bot."""
        key = str(getattr(source, "account_id", None) or "")
        if not key.startswith(ACCOUNT_PREFIX):
            return None
        spec = self._person_wx_specs().get(key)
        return bool(
            spec is not None
            and getattr(source, "platform", None) == Platform.WEIXIN
            and getattr(source, "chat_type", None) == "dm"
            and str(getattr(source, "user_id", None) or "") == spec.peer_user_id
            and str(getattr(source, "chat_id", None) or "") == spec.peer_user_id
        )

    async def _load_person_wx_state(self) -> Tuple[List[Any], Dict[str, List[Any]]]:
        from hermes_cli import source_registry as registry

        with registry.default_profile_scope():
            connection = await asyncio.wait_for(registry.connect_box(), _REGISTRY_TIMEOUT)
        try:
            sources = await asyncio.wait_for(
                registry.list_sources(connection, channel="weixin"), _REGISTRY_TIMEOUT
            )
        finally:
            await connection.close()
        # Each bot's token is in the store of the profile it was bound in.
        creds = {
            profile: await profile_credentials(profile)
            for profile in sorted({credential_profile(s) for s in sources})
        }
        return sources, creds

    def _person_wx_served_profiles(self) -> set:
        """This gateway's profiles: the active one, plus every profile when multiplexing."""
        from hermes_cli.profiles import get_active_profile_name, profiles_to_serve

        served = {get_active_profile_name() or "default"}
        if getattr(getattr(self, "config", None), "multiplex_profiles", False):
            served |= {name for name, _home in profiles_to_serve(multiplex=True)}
        return served

    async def _reconcile_person_weixin_accounts(self) -> None:
        try:
            sources, creds = await self._load_person_wx_state()
        except Exception:
            # A registry/store outage must not stop bots that are running fine.
            logger.warning("Could not read per-person WeChat bots", exc_info=True)
            return
        install = ""
        legacy = getattr(getattr(self, "config", None), "platforms", {}).get(Platform.WEIXIN)
        if legacy is not None and getattr(legacy, "enabled", False):
            install = str((legacy.extra or {}).get("account_id") or "").strip()
        install = install or os.getenv("WEIXIN_ACCOUNT_ID", "").strip()
        desired = desired_weixin_accounts(
            sources, creds, served=self._person_wx_served_profiles(), install_account_id=install,
            homes={profile: profile_home(profile) for profile in creds},
        )
        specs = self._person_wx_specs()
        for key in list(specs):
            want = desired.get(key)
            if want is None or want.fingerprint != specs[key].fingerprint:
                await self._stop_person_wx(key)
        for key, spec in desired.items():
            if key not in self._person_wx_adapters():
                await self._start_person_wx(spec)

    def _person_wx_secondary(self, spec: WeixinAccountSpec) -> bool:
        """Whether ``spec`` is handled by a profile other than this gateway's own."""
        from hermes_cli.profiles import get_active_profile_name

        return spec.profile != (get_active_profile_name() or "default")

    async def _start_person_wx(self, spec: WeixinAccountSpec) -> bool:
        # A multiplexed profile's bot is built in that profile's runtime scope.
        scope = profile_scope(spec.profile) if self._person_wx_secondary(spec) else nullcontext()
        with scope:
            adapter = self._create_adapter(Platform.WEIXIN, platform_config(spec))
        if adapter is None:
            return False
        key = spec.account_key
        adapter.set_message_handler(self._make_person_wx_handler(key))
        adapter.set_fatal_error_handler(self._handle_person_wx_fatal_error)
        adapter.set_session_store(self.session_store)
        adapter.set_busy_session_handler(self._handle_active_session_busy_message)
        adapter.set_authorization_check(self._make_person_wx_auth_check(key))
        adapter._busy_text_mode = getattr(self, "_busy_text_mode", None)
        # Registered before connect so an early message already routes here.
        self._person_wx_specs()[key] = spec
        self._person_wx_adapters()[key] = adapter
        _LIVE[key] = (adapter, spec)
        try:
            ok = await self._connect_adapter_with_timeout(adapter, Platform.WEIXIN)
        except Exception:
            logger.warning("WeChat bot %s failed to start", key, exc_info=True)
            ok = False
        if not ok:
            await self._stop_person_wx(key)
            return False
        write_health(spec.account_id, _adapter_health(adapter), spec.home)
        logger.info("✓ weixin connected (person bot %s)", key)
        return True

    async def _stop_person_wx(self, key: str) -> None:
        spec = self._person_wx_specs().pop(key, None)
        adapter = self._person_wx_adapters().pop(key, None)
        if _LIVE.get(key, (None,))[0] is adapter:
            _LIVE.pop(key, None)
        if adapter is not None:
            await self._safe_adapter_disconnect(adapter, Platform.WEIXIN)
        if spec is not None:
            clear_health(spec.account_id, spec.home)

    async def _handle_person_wx_fatal_error(self, adapter: Any) -> None:
        for key, live in list(self._person_wx_adapters().items()):
            if live is adapter:
                logger.warning("WeChat bot %s stopped after an error; will retry", key)
                await self._stop_person_wx(key)

    def _make_person_wx_auth_check(self, key: str):
        def check(user_id: str, chat_type: Optional[str] = None, chat_id: Optional[str] = None) -> bool:
            spec = self._person_wx_specs().get(key)
            return bool(spec and str(user_id or "") == spec.peer_user_id and chat_type in (None, "dm"))

        return check

    def _person_wx_principal_store(self, profile: str):
        """``profile``'s own principal store (people differ per profile), cached."""
        stores = getattr(self, "_person_wx_principal_stores", None)
        if stores is None:
            stores = self._person_wx_principal_stores = {}
        if profile not in stores:
            try:
                from hermes_cli.access import PrincipalStore
                from hermes_cli.config import load_config_readonly
                from hermes_cli.datastore import get_store

                with profile_scope(profile):
                    stores[profile] = PrincipalStore(
                        get_store("supabase-app", "prod", config=load_config_readonly() or {})
                    )
            except Exception:
                logger.warning("No principal store for profile %s", profile, exc_info=True)
                return None
        return stores[profile]

    async def _person_wx_owner(self, spec: WeixinAccountSpec):
        """The bot's owner as an active person of the profile the bot is routed to."""
        if not self._person_wx_secondary(spec):
            return await self._person_bot_owner(spec.owner_user_id)
        store = self._person_wx_principal_store(spec.profile)
        if store is None:
            return None
        try:
            # Read in that profile's scope too: its schema is claimed by its home.
            with profile_scope(spec.profile):
                principal = await store.get(spec.owner_user_id)
        except Exception:
            logger.warning("Could not resolve the owner of a WeChat bot", exc_info=True)
            return None
        if principal is None or not getattr(principal, "active", True):
            return None
        return principal

    async def _person_wx_owner_still_active(self, source) -> bool:
        """False when *source* reached a person's WeChat bot whose owner is no longer active."""
        spec = self._person_wx_specs().get(str(getattr(source, "account_id", "") or ""))
        if spec is None:
            return True
        return await self._person_wx_owner(spec) is not None

    def _make_person_wx_handler(self, key: str):
        async def _handler(event):
            source = getattr(event, "source", None)
            spec = self._person_wx_specs().get(key)
            if source is None or spec is None:
                return None
            source.account_id = key
            if self._person_wx_secondary(spec):
                source.profile = spec.profile
            if not self._person_wx_authorization(source):
                logger.info("Ignored a message to WeChat bot %s from an unbound sender", key)
                return None
            principal = await self._person_wx_owner(spec)
            if principal is None:
                logger.warning("WeChat bot %s: owner is not an active person; ignored", key)
                return None
            source.internal_user_id = principal.user_id
            source.internal_user_role = principal.role
            return await self._handle_message(event)

        return _handler

    def _write_person_wx_health(self) -> None:
        for spec_key, adapter in list(self._person_wx_adapters().items()):
            spec = self._person_wx_specs().get(spec_key)
            if spec is not None:
                write_health(spec.account_id, _adapter_health(adapter), spec.home)

    def _person_wx_marker_mtime(self) -> float:
        from hermes_constants import get_hermes_home

        try:
            return (get_hermes_home() / CHANGE_MARKER).stat().st_mtime
        except OSError:
            return 0.0

    async def _person_weixin_accounts_loop(self) -> None:
        seen = None
        since_full = 0.0
        while getattr(self, "_running", False):
            mtime = self._person_wx_marker_mtime()
            if mtime != seen or since_full >= _FULL_RESYNC_SECONDS:
                seen, since_full = mtime, 0.0
                try:
                    await self._reconcile_person_weixin_accounts()
                except Exception:
                    logger.warning("Per-person WeChat bot sync failed", exc_info=True)
            self._write_person_wx_health()
            await asyncio.sleep(_POLL_SECONDS)
            since_full += _POLL_SECONDS

    async def _stop_all_person_wx(self) -> None:
        for key in list(self._person_wx_adapters()):
            await self._stop_person_wx(key)


# -- delivery ------------------------------------------------------------------

async def _owner_bots(owner_user_id: str) -> List[Tuple[Any, Any, Optional[Path]]]:
    """``(source, credential, hermes_home)`` for each enabled bot of the owner."""
    from hermes_cli import source_registry as registry

    with registry.default_profile_scope():
        connection = await asyncio.wait_for(registry.connect_box(), _REGISTRY_TIMEOUT)
    try:
        sources = await registry.list_sources(connection, owner_user_id=owner_user_id, channel="weixin")
    finally:
        await connection.close()
    out: List[Tuple[Any, Any, Optional[Path]]] = []
    for source in sources:
        if not source.enabled or routed_profile(source) is None:
            continue
        cred = await source_credential(source)
        if cred is not None:
            out.append((source, cred, profile_home(credential_profile(source))))
    return out


async def send_via_bot(
    *,
    account_id: str,
    token: str,
    peer_user_id: str,
    text: str,
    base_url: str = "",
    media_paths: Optional[List[str]] = None,
    hermes_home: Optional[Path] = None,
) -> Optional[str]:
    """Send ``text`` (and media) from one bot to ``peer_user_id``.

    Returns ``None`` on success or a short error code: ``paused`` (iLink
    session expired; the owner must sign in again), ``not_connected`` (the
    gateway does not run the bot) or ``send_failed``.
    """
    from gateway.platforms import weixin as wx

    health = read_health(account_id, hermes_home)
    if health["state"] == "paused":
        return "paused"
    if health["state"] != "connected":
        return "not_connected"
    extra: Dict[str, Any] = {
        "isolated": True,
        "account_id": account_id,
        "base_url": safe_base_url(base_url) or wx.ILINK_BASE_URL,
        "cdn_base_url": wx.WEIXIN_CDN_BASE_URL,
    }

    async def _send() -> Dict[str, Any]:
        return await wx.send_weixin_direct(
            extra=extra,
            token=token,
            chat_id=peer_user_id,
            message=text,
            media_files=[(p, False) for p in media_paths or []],
        )

    try:
        if hermes_home is not None:
            from hermes_cli.console_scope import _scoped_to

            with _scoped_to(hermes_home):
                result = await _send()
        else:
            result = await _send()
    except Exception:
        logger.warning("WeChat send from bot %s failed", wx._safe_id(account_id), exc_info=True)
        return "send_failed"
    if not isinstance(result, dict) or result.get("error"):
        logger.warning(
            "WeChat send from bot %s failed: %s",
            wx._safe_id(account_id), (result or {}).get("error") if isinstance(result, dict) else result,
        )
        return "send_failed"
    return None


async def send_to_owner(
    owner_user_id: str,
    text: str,
    *,
    media_paths: list[str] | None = None,
) -> bool:
    """Send ``text`` to ``owner_user_id``'s own WeChat through their connected bot.

    Goes to the iLink user who bound the bot (never anyone else). ``False``
    when the owner has no connected bot (none, paused, not running) or the
    send failed.
    """
    owner_user_id = str(owner_user_id or "").strip()
    if not owner_user_id:
        return False
    candidates: List[Tuple[str, str, str, str, Optional[Path]]] = [
        (spec.account_id, spec.token, spec.peer_user_id, spec.base_url, spec.home)
        for adapter, spec in list(_LIVE.values())
        if spec.owner_user_id == owner_user_id
    ]
    if not candidates:
        try:
            bots = await _owner_bots(owner_user_id)
        except Exception:
            logger.warning("Could not look up the WeChat bots of a person", exc_info=True)
            return False
        for source, cred, home in bots:
            payload = cred.payload or {}
            token, peer = str(payload.get("token") or ""), str(payload.get("user_id") or "")
            if token and peer:
                candidates.append((source.address, token, peer, str(payload.get("base_url") or ""), home))
    for account_id, token, peer, base_url, home in candidates:
        error = await send_via_bot(
            account_id=account_id, token=token, peer_user_id=peer, text=text,
            base_url=base_url, media_paths=media_paths, hermes_home=home,
        )
        if error is None:
            return True
    return False
