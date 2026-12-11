"""Non-interactive iLink QR binding for Weixin (protocol 3.x self-bind with phone PIN).

The flow follows Tencent's openclaw-weixin ``docs/protocol.md`` ("QR-code login" and
"Phone PIN") and the login state machine from NousResearch/hermes-agent#158156
(@zengyi1001), reshaped so a web API can drive it one poll at a time:

    state = await start_login(local_token_list=local_tokens(home))
    state = await poll_login(state.login_id)            # repeat until terminal
    state = await poll_login(state.login_id, pin="12")  # after status == "need_pin"

Credentials are returned on ``confirmed`` and never persisted here. The PIN is sent
on exactly one status poll and never stored.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from gateway.platforms import weixin as _wx

logger = logging.getLogger(__name__)

EP_GET_BOT_QR = "ilink/bot/get_bot_qrcode"
EP_GET_QR_STATUS = "ilink/bot/get_qrcode_status"
LOGIN_TTL_SECONDS = 480
QR_REQUEST_TIMEOUT_SECONDS = 35
MAX_QR_COUNT = 3
MAX_LOCAL_TOKENS = 10

STATUS_WAIT = "wait"
STATUS_SCANNED = "scanned"
STATUS_NEED_PIN = "need_pin"
STATUS_EXPIRED_REFRESHED = "expired_refreshed"
STATUS_CONFIRMED = "confirmed"
STATUS_FAILED = "failed"
STATUS_TIMEOUT = "timeout"
STATUS_CANCELLED = "cancelled"
TERMINAL_STATUSES = frozenset({STATUS_CONFIRMED, STATUS_FAILED, STATUS_TIMEOUT, STATUS_CANCELLED})

_PIN_RE = re.compile(r"[0-9]{1,12}")
_HOST_RE = re.compile(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?")
_VERIFY_PIN_BUSINESS_DATA = base64.b64encode(b'{"verify_pin":1}').decode("ascii")


class LoginRequestError(Exception):
    """Transport or payload failure talking to iLink; message is safe to log."""


@dataclass
class LoginState:
    login_id: str
    status: str
    qr_payload: Optional[str]
    refresh_count: int
    error: Optional[str] = None
    credentials: Optional[Dict[str, str]] = None


@dataclass
class _LoginSession:
    login_id: str
    bot_type: str
    local_token_list: List[str]
    verify_pin: bool
    deadline: float
    qrcode: str = ""
    qr_payload: str = ""
    qr_count: int = 1
    poll_base: str = _wx.ILINK_BASE_URL
    state: Optional[LoginState] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_SESSIONS: Dict[str, _LoginSession] = {}


def local_tokens(hermes_home: str) -> List[str]:
    """The most recently saved bot tokens (at most ten), for ``local_token_list``."""
    directory = Path(hermes_home) / "weixin" / "accounts"
    if not directory.is_dir():
        return []
    paths = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    tokens: List[str] = []
    for path in paths:
        if path.name.endswith((".context-tokens.json", ".sync.json")):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        token = data.get("token") if isinstance(data, dict) else None
        if isinstance(token, str) and token.strip():
            tokens.append(token.strip())
        if len(tokens) >= MAX_LOCAL_TOKENS:
            break
    return tokens


async def _request(method: str, url: str, *, headers: Dict[str, str], timeout: float,
                   data: Optional[str] = None) -> Dict[str, Any]:
    if not _wx.AIOHTTP_AVAILABLE:
        raise LoginRequestError("aiohttp is required for Weixin QR login")
    aiohttp = _wx.aiohttp

    async def _perform() -> Dict[str, Any]:
        async with aiohttp.ClientSession(trust_env=True, connector=_wx._make_ssl_connector()) as session:
            async with session.request(method, url, headers=headers, data=data) as response:
                text = await response.text()
                if not response.ok:
                    raise LoginRequestError(f"HTTP {response.status}")
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise LoginRequestError("non-object JSON response")
        return payload

    try:
        return await asyncio.wait_for(_perform(), timeout=max(0.1, timeout))
    except LoginRequestError:
        raise
    except (asyncio.TimeoutError, OSError, ValueError) as exc:
        raise LoginRequestError(type(exc).__name__) from None
    except Exception as exc:  # aiohttp.ClientError and friends
        raise LoginRequestError(type(exc).__name__) from None


def _remaining(sess: _LoginSession) -> float:
    return sess.deadline - time.monotonic()


async def _fetch_qr(sess: _LoginSession) -> None:
    payload: Dict[str, Any] = {"local_token_list": sess.local_token_list[:MAX_LOCAL_TOKENS]}
    if sess.verify_pin:
        payload["bot_spam_business_data"] = _VERIFY_PIN_BUSINESS_DATA
    body = json.dumps(payload, separators=(",", ":"))
    url = f"{_wx.ILINK_BASE_URL}/{EP_GET_BOT_QR}?{urlencode({'bot_type': sess.bot_type})}"
    response = await _request(
        "POST", url, headers=_wx._headers(None, body),
        timeout=min(QR_REQUEST_TIMEOUT_SECONDS, _remaining(sess)), data=body,
    )
    qrcode, qr_url = response.get("qrcode"), response.get("qrcode_img_content")
    if not isinstance(qrcode, str) or not qrcode:
        raise LoginRequestError("QR response missing qrcode")
    sess.qrcode = qrcode
    # WeChat must scan the liteapp URL; the bare hex token is only a fallback.
    sess.qr_payload = qr_url if isinstance(qr_url, str) and qr_url else qrcode
    sess.poll_base = _wx.ILINK_BASE_URL


def _state(sess: _LoginSession, status: str, *, error: Optional[str] = None,
           credentials: Optional[Dict[str, str]] = None, show_qr: bool = True) -> LoginState:
    state = LoginState(
        login_id=sess.login_id,
        status=status,
        qr_payload=sess.qr_payload if show_qr and status not in TERMINAL_STATUSES else None,
        refresh_count=sess.qr_count - 1,
        error=error,
        credentials=credentials,
    )
    sess.state = state
    return state


def _purge_expired() -> None:
    now = time.monotonic()
    for login_id in [k for k, s in _SESSIONS.items() if now > s.deadline + 60]:
        _SESSIONS.pop(login_id, None)


def _missing(login_id: str) -> LoginState:
    return LoginState(login_id=login_id, status=STATUS_FAILED, qr_payload=None,
                      refresh_count=0, error="unknown_login")


async def start_login(*, bot_type: str = "3", local_token_list: Optional[List[str]] = None,
                      verify_pin: bool = False) -> LoginState:
    """Request a bind QR code. Returns status ``wait`` with ``qr_payload``, or ``failed``."""
    _purge_expired()
    sess = _LoginSession(
        login_id=secrets.token_urlsafe(16),
        bot_type=str(bot_type),
        local_token_list=[t for t in (local_token_list or []) if isinstance(t, str) and t],
        verify_pin=bool(verify_pin),
        deadline=time.monotonic() + LOGIN_TTL_SECONDS,
    )
    try:
        await _fetch_qr(sess)
    except LoginRequestError as exc:
        logger.warning("weixin: failed to fetch bind QR code: %s", exc)
        return _state(sess, STATUS_FAILED, error="network")
    _SESSIONS[sess.login_id] = sess
    return _state(sess, STATUS_WAIT)


def _credentials(response: Dict[str, Any]) -> Optional[Dict[str, str]]:
    creds = {
        "account_id": response.get("ilink_bot_id"),
        "token": response.get("bot_token"),
        "base_url": response.get("baseurl") or _wx.ILINK_BASE_URL,
        "user_id": response.get("ilink_user_id") or "",
    }
    if not all(isinstance(v, str) for v in creds.values()) or not creds["account_id"] or not creds["token"]:
        return None
    return creds  # type: ignore[return-value]


async def poll_login(login_id: str, *, pin: Optional[str] = None) -> LoginState:
    """Run one QR status poll (long-polls up to 35 s) and return the new state."""
    sess = _SESSIONS.get(login_id)
    if sess is None:
        return _missing(login_id)
    async with sess.lock:
        if sess.state is not None and sess.state.status in TERMINAL_STATUSES:
            return sess.state
        if _remaining(sess) <= 0:
            return _state(sess, STATUS_TIMEOUT)

        verify_code = ""
        if pin is not None:
            pin = str(pin).strip()
            if not _PIN_RE.fullmatch(pin):
                return _state(sess, STATUS_NEED_PIN, error="invalid_pin", show_qr=False)
            verify_code = pin

        params = {"qrcode": sess.qrcode}
        if verify_code:
            params["verify_code"] = verify_code
        headers = {"iLink-App-Id": _wx.ILINK_APP_ID, "iLink-App-ClientVersion": str(_wx.ILINK_APP_CLIENT_VERSION)}
        try:
            response = await _request(
                "GET", f"{sess.poll_base}/{EP_GET_QR_STATUS}?{urlencode(params)}",
                headers=headers, timeout=min(QR_REQUEST_TIMEOUT_SECONDS, _remaining(sess)),
            )
        except LoginRequestError as exc:
            logger.debug("weixin: QR status poll failed: %s", exc)
            previous = sess.state.status if sess.state else STATUS_WAIT
            if _remaining(sess) <= 0:
                return _state(sess, STATUS_TIMEOUT)
            return _state(sess, previous, error="network", show_qr=previous != STATUS_NEED_PIN)

        status = response.get("status")
        if not isinstance(status, str) or not status:
            status = "wait"

        if "need_verifycode" in status:
            # Still asking after we sent digits means they did not match.
            return _state(sess, STATUS_NEED_PIN, error="pin_mismatch" if verify_code else None, show_qr=False)
        if status == "confirmed":
            creds = _credentials(response)
            if creds is None:
                logger.error("weixin: QR confirmed but credential payload was incomplete")
                return _state(sess, STATUS_FAILED, error="incomplete_credentials")
            return _state(sess, STATUS_CONFIRMED, credentials=creds)
        if status == "binded_redirect":
            return _state(sess, STATUS_FAILED, error="already_bound")
        if status in {"expired", "verify_code_blocked"}:
            sess.qr_count += 1
            if sess.qr_count > MAX_QR_COUNT:
                return _state(sess, STATUS_FAILED, error="qr_refresh_limit")
            try:
                await _fetch_qr(sess)
            except LoginRequestError as exc:
                logger.warning("weixin: bind QR refresh failed: %s", exc)
                return _state(sess, STATUS_FAILED, error="network")
            return _state(sess, STATUS_EXPIRED_REFRESHED,
                          error="pin_blocked" if status == "verify_code_blocked" else None)
        if status == "scaned_but_redirect":
            host = response.get("redirect_host")
            if isinstance(host, str) and host:
                if not _HOST_RE.fullmatch(host):
                    return _state(sess, STATUS_FAILED, error="bad_redirect")
                sess.poll_base = f"https://{host}"
            return _state(sess, STATUS_SCANNED, show_qr=False)
        if status == "scaned":
            return _state(sess, STATUS_SCANNED, show_qr=False)
        return _state(sess, STATUS_WAIT)


def cancel_login(login_id: str) -> None:
    sess = _SESSIONS.pop(login_id, None)
    if sess is not None:
        sess.state = replace(sess.state, status=STATUS_CANCELLED, qr_payload=None) if sess.state else None


def get_login_state(login_id: str) -> Optional[LoginState]:
    """Last state returned for ``login_id`` without polling iLink (None if unknown)."""
    sess = _SESSIONS.get(login_id)
    return sess.state if sess else None
