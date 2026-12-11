"""HTTP routes for per-person WeChat (iLink ClawBot) bots.

Anyone signed in can bind their own WeChat bot by scanning a QR code: the
login runs through ``gateway.platforms.weixin_login`` (in this process), the
QR is rendered here as SVG (the scan URL never reaches the browser), and on
``confirmed`` the bot token is saved as the caller's private ``weixin-bot``
credential, a ``weixin`` source is registered to them with a route to this
profile, and the scanner's iLink user id is bound to their principal. The
gateway (``gateway/person_weixin_accounts.py``) then runs the bot.

Only the bot's owner sees its controls (test, disconnect); the box
owner/admin see other people's bots as a status only. A login is bound to
the person who started it: anyone else gets 404 for its id.

Everything here is off unless ``platforms.weixin.enabled_in_ui`` is true in
config.yaml: the list is then empty and every other route is 404.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from gateway import person_weixin_accounts as runtime
from hermes_cli import source_registry as registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/weixin-accounts")

KIND = runtime.CREDENTIAL_KIND
PROVIDER = runtime.CREDENTIAL_PROVIDER
TEST_MESSAGE = (
    "Test message from Aquarium: this WeChat connection works. "
    "Only you received this."
)
#: Matches weixin_login's session expiry; a record is dropped after this.
_LOGIN_TTL_SECONDS = 600.0


@dataclass
class _Login:
    user_id: str
    profile: str
    created: float
    source_id: Optional[str] = None
    error: Optional[str] = None


_LOGINS: Dict[str, _Login] = {}


class PinBody(BaseModel):
    pin: str


def enabled_in_ui() -> bool:
    from hermes_cli.config import load_config_readonly

    try:
        cfg = load_config_readonly() or {}
    except Exception:
        return False
    platforms = cfg.get("platforms") if isinstance(cfg, dict) else None
    weixin = platforms.get("weixin") if isinstance(platforms, dict) else None
    return bool(isinstance(weixin, dict) and weixin.get("enabled_in_ui") is True)


def _require_enabled() -> None:
    if not enabled_in_ui():
        raise HTTPException(404, "Not Found")


async def _caller(request: Request):
    from hermes_cli.credentials_api import _principal

    return await _principal(request, allow_as=False)


def _store():
    from hermes_cli.credentials_api import _store as store

    return store()


def _is_admin(principal: Any) -> bool:
    return bool(getattr(principal, "is_owner", False)) or getattr(principal, "role", None) in (
        "owner", "admin",
    )


def _qr_svg(payload: Optional[str]) -> Optional[str]:
    if not payload:
        return None
    from tools.lazy_deps import ensure

    ensure("platform.weixin", prompt=False)
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    out = io.BytesIO()
    image.save(out)
    return out.getvalue().decode("utf-8")


def _prune_logins() -> None:
    now = time.time()
    for login_id in [k for k, v in _LOGINS.items() if now - v.created > _LOGIN_TTL_SECONDS]:
        _LOGINS.pop(login_id, None)


def _own_login(login_id: str, principal: Any) -> _Login:
    _prune_logins()
    record = _LOGINS.get(login_id)
    if record is None or record.user_id != principal.user_id:
        raise HTTPException(404, "No such login.")
    return record


async def _with_box(fn):
    try:
        connection = await registry.connect_box()
    except registry.SourceRegistryError as error:
        raise HTTPException(error.status, str(error)) from error
    try:
        return await fn(connection)
    finally:
        await connection.close()


async def _own_bots(user_id: str) -> List[Any]:
    return [
        c for c in await _store().resolve_by_kind(KIND, provider=PROVIDER)
        if c.owner_user_id == user_id
    ]


def _install_account_id() -> str:
    import os

    from agent.secret_scope import load_env_file
    from hermes_constants import get_hermes_home

    env = load_env_file(get_hermes_home() / ".env")
    return str(env.get("WEIXIN_ACCOUNT_ID") or os.getenv("WEIXIN_ACCOUNT_ID") or "").strip()


async def _channel_owner(ilink_user_id: str) -> Optional[str]:
    try:
        from hermes_cli.access import PrincipalStore
        from hermes_cli.web_server import _comms_app_store

        mapped = await PrincipalStore(_comms_app_store()).resolve_by_channel("weixin", ilink_user_id)
    except Exception:
        logger.debug("channel lookup unavailable", exc_info=True)
        return None
    return mapped.user_id if mapped is not None else None


async def _link_channel(user_id: str, ilink_user_id: str, *, link: bool) -> None:
    """(Un)bind the scanner's iLink id to ``user_id`` in the currently scoped profile."""
    try:
        from hermes_cli.access import PrincipalStore
        from hermes_cli.web_server import _comms_app_store

        store = PrincipalStore(_comms_app_store())
        if link:
            await store.link_channel(user_id, "weixin", ilink_user_id)
        else:
            await store.unlink_channel(user_id, "weixin", ilink_user_id)
    except Exception:
        logger.warning("Could not %s a WeChat user id", "bind" if link else "unbind", exc_info=True)


async def _bind(principal: Any, profile: str, creds: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Save the bot, register its source and bind the scanner. ``(source_id, error)``."""
    try:
        account_id = registry.normalize_address("weixin", str(creds.get("account_id") or ""))
    except registry.SourceRegistryError:
        return None, "incomplete_credentials"
    token = str(creds.get("token") or "").strip()
    peer = str(creds.get("user_id") or "").strip()
    if not token or not peer:
        return None, "incomplete_credentials"
    install = _install_account_id()
    if install and install == account_id:
        return None, "install_bot"
    owner = await _channel_owner(peer)
    if owner is not None and owner != principal.user_id:
        return None, "already_bound"

    async def find(connection):
        return await registry.get_source_by_address(connection, "weixin", account_id)

    existing = await _with_box(find)
    if existing is not None and existing.owner_user_id != principal.user_id:
        return None, "already_bound"

    payload = {"token": token, "account_id": account_id, "user_id": peer, "bound_at": str(time.time())}
    base_url = runtime.safe_base_url(creds.get("base_url"))
    if base_url:
        payload["base_url"] = base_url
    await _store().put(
        principal, provider=PROVIDER, name=account_id, kind=KIND, payload=payload,
        services=[], visibility=f"private:{principal.user_id}",
    )
    ref = {"profile": profile, "kind": KIND, "provider": PROVIDER, "name": account_id,
           "owner_user_id": principal.user_id}

    async def register(connection):
        source = await registry.register_source(
            connection, channel="weixin", address=account_id, owner_user_id=principal.user_id,
            credential_ref=ref,
        )
        if not any(r.profile_slug == profile and r.enabled for r in source.routes):
            await registry.set_route(
                connection, source_id=source.source_id, profile_slug=profile,
                enabled=True, actor_user_id=principal.user_id,
            )
        if not source.enabled:
            await registry.update_source(
                connection, source_id=source.source_id, actor_user_id=principal.user_id, enabled=True,
            )
        return source.source_id

    try:
        source_id = await _with_box(register)
    except registry.SourceOwnedByAnotherUser:
        await _store().delete(principal, PROVIDER, account_id)
        return None, "already_bound"
    except (registry.SourceRegistryError, HTTPException):
        if existing is None:
            await _store().delete(principal, PROVIDER, account_id)
        logger.warning("Could not register a WeChat bot as a source", exc_info=True)
        return None, "register_failed"
    await _link_channel(principal.user_id, peer, link=True)
    runtime.touch_change_marker()
    return source_id, None


async def _login_view(principal: Any, login_id: str, record: _Login, state: Any) -> Dict[str, Any]:
    from gateway.platforms import weixin_login

    status = state.status
    error = state.error
    if status == weixin_login.STATUS_CONFIRMED and record.source_id is None and record.error is None:
        record.source_id, record.error = await _bind(principal, record.profile, state.credentials or {})
    if status == weixin_login.STATUS_CONFIRMED and record.error is not None:
        status, error = weixin_login.STATUS_FAILED, record.error
    qr_svg = None
    if status not in ("confirmed", "failed"):
        qr_svg = await asyncio.to_thread(_qr_svg, state.qr_payload)
    return {
        "login_id": login_id,
        "status": status,
        "qr_svg": qr_svg,
        "error": error,
        "source_id": record.source_id if status == weixin_login.STATUS_CONFIRMED else None,
    }


def _account_view(source: Any, health: Dict[str, Any], *, mine: bool, owner_name: str) -> Dict[str, Any]:
    status = health["state"] if source.enabled else "stopped"
    return {
        "source_id": source.source_id,
        "account_label": registry.mask_weixin_id(source.address),
        "owner_user_id": source.owner_user_id,
        "owner_name": owner_name,
        "is_mine": mine,
        "profile": str((source.credential_ref or {}).get("profile") or "default"),
        "status": status,
        "paused_until": health.get("paused_until") if status == "paused" else None,
        "last_error": health.get("last_error"),
        "last_inbound_at": health.get("last_inbound_at"),
    }


def _profile_home(source: Any):
    return runtime.profile_home(runtime.credential_profile(source))


def _touch_markers(source: Any) -> None:
    """Wake every gateway that may run ``source``: this one and its profiles'."""
    runtime.touch_change_marker()
    profiles = {runtime.credential_profile(source)} | {r.profile_slug for r in source.routes or ()}
    for profile in profiles:
        home = runtime.profile_home(profile)
        if home is not None:
            runtime.touch_change_marker(home)


async def remove_account(principal: Any, source: Any) -> bool:
    """Disconnect a WeChat bot: remove its source, its token and the scanner's link.

    The token and link live in the profile the bot was bound in (its
    ``credential_ref``), whichever profile this request runs in. Shared by
    ``DELETE /api/weixin-accounts/{id}`` and the generic ``DELETE /api/sources/{id}``.
    """
    profile = runtime.credential_profile(source)
    cred = await runtime.source_credential(source)

    async def run(connection):
        return await registry.remove_source(
            connection, source_id=source.source_id, actor_user_id=principal.user_id
        )

    deleted = await _with_box(run)
    if cred is not None and cred.owner_user_id == principal.user_id:
        peer = str((cred.payload or {}).get("user_id") or "")
        with runtime.profile_scope(profile):
            await _store().delete(principal, PROVIDER, source.address)
            if peer:
                await _link_channel(principal.user_id, peer, link=False)
    runtime.clear_health(source.address, _profile_home(source))
    _touch_markers(source)
    return bool(deleted)


@router.get("")
async def list_accounts(request: Request):
    """The caller's bots, plus (owner/admin) everyone else's as a status only."""
    if not enabled_in_ui():
        return {"enabled": False, "accounts": []}
    principal = await _caller(request)
    admin = _is_admin(principal) or await registry.is_box_admin(principal.user_id)

    async def run(connection):
        return await registry.list_sources(connection, channel="weixin")

    accounts: List[Dict[str, Any]] = []
    for source in await _with_box(run):
        mine = source.owner_user_id == principal.user_id
        if not mine and not admin:
            continue
        health = runtime.read_health(source.address, _profile_home(source))
        owner_name = await registry.display_name_for(source.owner_user_id) or source.owner_user_id
        view = _account_view(source, health, mine=mine, owner_name=owner_name)
        if not mine:
            view["last_error"] = None
        accounts.append(view)
    accounts.sort(key=lambda a: (not a["is_mine"], a["owner_name"], a["account_label"]))
    return {"enabled": True, "accounts": accounts}


@router.post("/login")
async def start_login(request: Request):
    _require_enabled()
    principal = await _caller(request)
    roles = await registry.active_profile_roles(principal.user_id)
    if roles and not registry.may_route_with(roles):
        raise HTTPException(403, registry.VIEWER_REGISTER_REFUSED)
    from gateway.platforms import weixin_login
    from hermes_cli.profiles import get_active_profile_name
    from hermes_constants import get_hermes_home

    tokens = weixin_login.local_tokens(str(get_hermes_home()))
    tokens += [
        str((c.payload or {}).get("token") or "") for c in await _own_bots(principal.user_id)
    ]
    # The QR is on a web page anyone nearby may see: the phone must also type
    # the PIN back here (``need_pin``) before the bot binds.
    state = await weixin_login.start_login(local_token_list=[t for t in tokens if t], verify_pin=True)
    _prune_logins()
    _LOGINS[state.login_id] = _Login(
        user_id=principal.user_id, profile=get_active_profile_name(), created=time.time()
    )
    # _qr_svg may lazy-install qrcode (a blocking pip/uv run), so keep it off the event loop.
    qr_svg = await asyncio.to_thread(_qr_svg, state.qr_payload)
    return {"login_id": state.login_id, "status": state.status, "qr_svg": qr_svg}


@router.get("/login/{login_id}")
async def poll_login(request: Request, login_id: str):
    _require_enabled()
    principal = await _caller(request)
    record = _own_login(login_id, principal)
    from gateway.platforms import weixin_login

    state = await weixin_login.poll_login(login_id)
    return await _login_view(principal, login_id, record, state)


@router.post("/login/{login_id}/pin")
async def submit_pin(request: Request, login_id: str, body: PinBody):
    _require_enabled()
    principal = await _caller(request)
    record = _own_login(login_id, principal)
    from gateway.platforms import weixin_login

    state = await weixin_login.poll_login(login_id, pin=body.pin)
    return await _login_view(principal, login_id, record, state)


@router.delete("/login/{login_id}")
async def cancel_login(request: Request, login_id: str):
    _require_enabled()
    principal = await _caller(request)
    _own_login(login_id, principal)
    from gateway.platforms import weixin_login

    weixin_login.cancel_login(login_id)
    _LOGINS.pop(login_id, None)
    return {"ok": True}


async def _own_source(principal: Any, source_id: str):
    async def run(connection):
        return await registry.get_source(connection, source_id)

    source = await _with_box(run)
    if source is None or source.channel != "weixin":
        raise HTTPException(404, "No such WeChat account.")
    if source.owner_user_id != principal.user_id:
        raise HTTPException(403, "Only the person who connected this WeChat account can do this.")
    return source


@router.post("/{source_id}/test")
async def send_test(request: Request, source_id: str):
    _require_enabled()
    principal = await _caller(request)
    source = await _own_source(principal, source_id)
    cred = await runtime.source_credential(source)
    payload = (cred.payload if cred else None) or {}
    if not payload.get("token") or not payload.get("user_id"):
        return {"ok": False, "error": "not_connected"}
    error = await runtime.send_via_bot(
        account_id=source.address,
        token=str(payload["token"]),
        peer_user_id=str(payload["user_id"]),
        text=TEST_MESSAGE,
        base_url=str(payload.get("base_url") or ""),
        hermes_home=_profile_home(source),
    )
    return {"ok": error is None, "error": error}


@router.delete("/{source_id}")
async def delete_account(request: Request, source_id: str):
    _require_enabled()
    principal = await _caller(request)
    source = await _own_source(principal, source_id)
    await remove_account(principal, source)
    return {"ok": True}
