"""Protocol 3.x QR binding state machine (gateway/platforms/weixin_login.py)."""

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

import pytest

from gateway.platforms import weixin as wx
from gateway.platforms import weixin_login as wl


class FakeILink:
    """Scripted iLink: records requests, answers QR POSTs and status GETs in order."""

    def __init__(self, statuses: List[Dict[str, Any]], qr_count: int = 5):
        self.statuses = list(statuses)
        self.qr_n = 0
        self.qr_limit = qr_count
        self.requests: List[Dict[str, Any]] = []

    async def __call__(self, method, url, *, headers, timeout, data=None):
        parts = urlsplit(url)
        self.requests.append({
            "method": method, "path": parts.path, "query": parse_qs(parts.query),
            "host": parts.netloc, "headers": dict(headers), "body": json.loads(data) if data else None,
        })
        if parts.path.endswith(wl.EP_GET_BOT_QR):
            self.qr_n += 1
            if self.qr_n > self.qr_limit:
                raise wl.LoginRequestError("HTTP 500")
            return {"qrcode": f"qr-{self.qr_n}", "qrcode_img_content": f"https://liteapp.example/qr-{self.qr_n}"}
        if not self.statuses:
            return {"status": "wait"}
        item = self.statuses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def status_polls(self):
        return [r for r in self.requests if r["path"].endswith(wl.EP_GET_QR_STATUS)]


@pytest.fixture
def ilink(monkeypatch):
    def _make(statuses, **kw):
        fake = FakeILink(statuses, **kw)
        monkeypatch.setattr(wl, "_request", fake)
        return fake
    wl._SESSIONS.clear()
    yield _make
    wl._SESSIONS.clear()


CONFIRMED = {"status": "confirmed", "ilink_bot_id": "b1@im.bot", "bot_token": "secret-token",
             "baseurl": "https://ilinkai.weixin.qq.com", "ilink_user_id": "owner@im.wechat"}


def _version_triplet(value: str) -> Optional[tuple]:
    m = re.match(r"[vV]?(\d+)\.(\d+)\.(\d+)", value)
    return tuple(int(x) for x in m.groups()) if m else None


def test_base_info_reports_protocol_3_and_bot_agent():
    info = wx._base_info()
    assert _version_triplet(info["channel_version"]) >= (3, 0, 0)
    assert "/hermes-" in info["channel_version"]
    assert info["bot_agent"]
    # Header version is the same triplet encoded as 0x00MMNNPP.
    major, minor, patch_ = _version_triplet(info["channel_version"])
    assert wx.ILINK_APP_CLIENT_VERSION == (major << 16) | (minor << 8) | patch_


@pytest.mark.asyncio
async def test_start_posts_local_tokens_without_auth_or_base_info(ilink):
    fake = ilink([])
    state = await wl.start_login(local_token_list=["t1", "t2"])
    assert state.status == wl.STATUS_WAIT
    assert state.qr_payload == "https://liteapp.example/qr-1"
    req = fake.requests[0]
    assert req["method"] == "POST"
    assert req["query"]["bot_type"] == ["3"]
    assert req["body"] == {"local_token_list": ["t1", "t2"]}
    assert "Authorization" not in req["headers"]
    assert req["headers"]["X-WECHAT-UIN"]


@pytest.mark.asyncio
async def test_verify_pin_option_sends_business_data(ilink):
    fake = ilink([])
    await wl.start_login(verify_pin=True)
    assert fake.requests[0]["body"]["bot_spam_business_data"] == "eyJ2ZXJpZnlfcGluIjoxfQ=="


@pytest.mark.asyncio
async def test_happy_path_returns_credentials_without_persisting(ilink, tmp_path):
    ilink([{"status": "wait"}, {"status": "scaned"}, CONFIRMED])
    state = await wl.start_login()
    assert (await wl.poll_login(state.login_id)).status == wl.STATUS_WAIT
    scanned = await wl.poll_login(state.login_id)
    assert scanned.status == wl.STATUS_SCANNED and scanned.qr_payload is None
    done = await wl.poll_login(state.login_id)
    assert done.status == wl.STATUS_CONFIRMED
    assert done.credentials == {"account_id": "b1@im.bot", "token": "secret-token",
                                "base_url": "https://ilinkai.weixin.qq.com", "user_id": "owner@im.wechat"}
    # Terminal state is sticky and no further iLink calls are made.
    again = await wl.poll_login(state.login_id)
    assert again.status == wl.STATUS_CONFIRMED


@pytest.mark.asyncio
async def test_pin_is_sent_on_exactly_one_poll(ilink):
    fake = ilink([{"status": "need_verifycode"}, {"status": "need_verifycode"},
                  {"status": "scaned"}, CONFIRMED])
    state = await wl.start_login()
    need = await wl.poll_login(state.login_id)
    assert need.status == wl.STATUS_NEED_PIN and need.error is None and need.qr_payload is None
    mismatch = await wl.poll_login(state.login_id, pin="1111")
    assert mismatch.status == wl.STATUS_NEED_PIN and mismatch.error == "pin_mismatch"
    ok = await wl.poll_login(state.login_id, pin="2222")
    assert ok.status == wl.STATUS_SCANNED
    await wl.poll_login(state.login_id)
    codes = [p["query"].get("verify_code") for p in fake.status_polls()]
    assert codes == [None, ["1111"], ["2222"], None]


@pytest.mark.asyncio
async def test_confirmed_but_need_verifycode_asks_for_pin(ilink):
    ilink([{"status": "confirmed_but_need_verifycode"}])
    state = await wl.start_login()
    assert (await wl.poll_login(state.login_id)).status == wl.STATUS_NEED_PIN


@pytest.mark.asyncio
async def test_invalid_pin_is_rejected_locally(ilink):
    fake = ilink([{"status": "need_verifycode"}])
    state = await wl.start_login()
    await wl.poll_login(state.login_id)
    bad = await wl.poll_login(state.login_id, pin="12ab")
    assert bad.status == wl.STATUS_NEED_PIN and bad.error == "invalid_pin"
    assert len(fake.status_polls()) == 1


@pytest.mark.asyncio
async def test_expiry_and_pin_block_refresh_until_limit(ilink):
    fake = ilink([{"status": "expired"}, {"status": "verify_code_blocked"}, {"status": "expired"}])
    state = await wl.start_login()
    first = await wl.poll_login(state.login_id)
    assert first.status == wl.STATUS_EXPIRED_REFRESHED and first.qr_payload.endswith("qr-2")
    assert first.refresh_count == 1
    blocked = await wl.poll_login(state.login_id)
    assert blocked.status == wl.STATUS_EXPIRED_REFRESHED and blocked.error == "pin_blocked"
    assert blocked.qr_payload.endswith("qr-3")
    limit = await wl.poll_login(state.login_id)
    assert limit.status == wl.STATUS_FAILED and limit.error == "qr_refresh_limit"
    assert fake.qr_n == 3
    # Polls after a refresh use the new QR code.
    assert fake.status_polls()[1]["query"]["qrcode"] == ["qr-2"]


@pytest.mark.asyncio
async def test_binded_redirect_is_already_bound(ilink):
    ilink([{"status": "binded_redirect"}])
    state = await wl.start_login()
    done = await wl.poll_login(state.login_id)
    assert done.status == wl.STATUS_FAILED and done.error == "already_bound" and done.credentials is None


@pytest.mark.asyncio
async def test_redirect_host_moves_polling_and_is_validated(ilink):
    fake = ilink([{"status": "scaned_but_redirect", "redirect_host": "sh.ilinkai.weixin.qq.com"}, {"status": "wait"}])
    state = await wl.start_login()
    await wl.poll_login(state.login_id)
    await wl.poll_login(state.login_id)
    assert fake.status_polls()[1]["host"] == "sh.ilinkai.weixin.qq.com"

    ilink([{"status": "scaned_but_redirect", "redirect_host": "evil.com/x?y"}])
    state = await wl.start_login()
    bad = await wl.poll_login(state.login_id)
    assert bad.status == wl.STATUS_FAILED and bad.error == "bad_redirect"


@pytest.mark.asyncio
async def test_network_error_keeps_state_and_status_poll_headers(ilink):
    fake = ilink([wl.LoginRequestError("HTTP 502"), {"status": "wait"}])
    state = await wl.start_login()
    err = await wl.poll_login(state.login_id)
    assert err.status == wl.STATUS_WAIT and err.error == "network" and err.qr_payload
    headers = fake.status_polls()[0]["headers"]
    assert set(headers) == {"iLink-App-Id", "iLink-App-ClientVersion"}


@pytest.mark.asyncio
async def test_start_failure_and_unknown_and_cancel(ilink):
    ilink([], qr_count=0)
    failed = await wl.start_login()
    assert failed.status == wl.STATUS_FAILED and failed.error == "network"
    assert (await wl.poll_login(failed.login_id)).error == "unknown_login"

    ilink([])
    state = await wl.start_login()
    wl.cancel_login(state.login_id)
    assert (await wl.poll_login(state.login_id)).error == "unknown_login"


@pytest.mark.asyncio
async def test_deadline_gives_timeout(ilink, monkeypatch):
    ilink([])
    state = await wl.start_login()
    wl._SESSIONS[state.login_id].deadline = 0
    assert (await wl.poll_login(state.login_id)).status == wl.STATUS_TIMEOUT


def test_local_tokens_skips_state_files_and_caps_at_ten(tmp_path):
    accounts = tmp_path / "weixin" / "accounts"
    accounts.mkdir(parents=True)
    for i in range(12):
        (accounts / f"a{i}.json").write_text(json.dumps({"token": f"t{i}"}))
    (accounts / "a0.sync.json").write_text(json.dumps({"token": "nope"}))
    (accounts / "a0.context-tokens.json").write_text(json.dumps({"token": "nope"}))
    tokens = wl.local_tokens(str(tmp_path))
    assert len(tokens) == 10 and "nope" not in tokens
    assert wl.local_tokens(str(tmp_path / "missing")) == []


# ---------------------------------------------------------------------------
# Adapter: isolated per-person config, -14 pause + health, lifecycle notices
# ---------------------------------------------------------------------------

from unittest.mock import AsyncMock, MagicMock, patch  # noqa: E402

from gateway.config import PlatformConfig  # noqa: E402


def _adapter(**extra):
    return wx.WeixinAdapter(PlatformConfig(enabled=True, token=extra.pop("token", "tok"), extra=extra))


def test_isolated_adapter_ignores_box_level_env(monkeypatch):
    monkeypatch.setenv("WEIXIN_ACCOUNT_ID", "box-bot")
    monkeypatch.setenv("WEIXIN_ALLOWED_USERS", "box-owner")
    monkeypatch.setenv("WEIXIN_DM_POLICY", "open")
    monkeypatch.setenv("WEIXIN_BASE_URL", "https://box.example")

    shared = _adapter()
    assert shared._account_id == "box-bot"
    assert shared._allow_from == ["box-owner"]
    assert shared._dm_policy == "open"

    person = _adapter(isolated=True, account_id="p1@im.bot", allow_from=["p1-user"])
    assert person._account_id == "p1@im.bot"
    assert person._allow_from == ["p1-user"]
    assert person._dm_policy == "allowlist"
    assert person._base_url == wx.ILINK_BASE_URL


@pytest.mark.asyncio
async def test_session_expired_pauses_one_hour_and_reports_paused():
    adapter = _adapter(account_id="p1@im.bot", isolated=True)
    adapter._poll_session = object()
    adapter._running = True
    seen = {}

    async def fake_sleep(seconds):
        seen["seconds"] = seconds
        seen["health"] = adapter.health()
        adapter._running = False

    with patch.object(wx, "_get_updates", new=AsyncMock(return_value={"ret": -14, "errcode": -14})), \
         patch.object(wx, "_load_sync_buf", return_value=""), \
         patch.object(wx.asyncio, "sleep", new=fake_sleep):
        await adapter._poll_loop()

    assert seen["seconds"] == wx.SESSION_EXPIRED_PAUSE_SECONDS == 3600
    assert seen["health"]["state"] == "paused"
    assert seen["health"]["last_error"] == "session_expired"
    assert seen["health"]["paused_until"] is not None
    assert adapter.health()["state"] == "stopped"
    assert adapter.health()["paused_until"] is None


@pytest.mark.asyncio
async def test_notify_lifecycle_posts_and_swallows_errors():
    adapter = _adapter(account_id="p1@im.bot", isolated=True)
    adapter._send_session = MagicMock(closed=False)
    with patch.object(wx, "_api_post", new=AsyncMock(return_value={"ret": 0})) as post:
        await adapter._notify_lifecycle(wx.EP_NOTIFY_START)
    assert post.await_args.kwargs["endpoint"] == "ilink/bot/msg/notifystart"
    assert post.await_args.kwargs["payload"] == {}

    with patch.object(wx, "_api_post", new=AsyncMock(side_effect=RuntimeError("down"))):
        await adapter._notify_lifecycle(wx.EP_NOTIFY_STOP)  # must not raise

    adapter._send_session = None
    with patch.object(wx, "_api_post", new=AsyncMock()) as post:
        await adapter._notify_lifecycle(wx.EP_NOTIFY_STOP)
    post.assert_not_awaited()
