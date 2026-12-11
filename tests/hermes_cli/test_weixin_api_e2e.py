"""WeChat (iLink) per-person bots end to end over a real Postgres box registry,
the real Supabase-backed credential store and the real web app: the feature
flag, the QR/PIN login bound to its starter, the source + credential + channel
binding made on ``confirmed``, who sees what in the list, the test send and
disconnect. iLink itself is a fake behind ``weixin_login._request``."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import yaml

import hermes_cli.datastore as datastore
from gateway import person_weixin_accounts as runtime
from gateway.platforms import weixin_login
from hermes_cli import reply_accounts
from hermes_cli import source_registry as registry
from hermes_cli.access import PrincipalStore
from hermes_cli.credential_store import default_credential_store
from tests.hermes_cli._pg_fixture import hermes_root, pg_config, postgres_dsn  # noqa: F401
from tests.hermes_cli.test_source_registry_e2e import (  # noqa: F401 — pytest fixture
    _box,
    _client,
    _session_as,
    box,
)

BOT = "b0t1d2e3f4a5@im.bot"
PEER = "o9john-wx@im.wechat"
TOKEN = "ilink-secret-token-value"
QR_URL = "https://liteapp.weixin.qq.com/q/raw-scan-payload-1"
QR_URL_2 = "https://liteapp.weixin.qq.com/q/raw-scan-payload-2"


class FakeILink:
    """Scripted iLink: one QR per fetch, then the queued status replies."""

    def __init__(self):
        self.statuses: list[dict] = []
        self.qr_urls = [QR_URL, QR_URL_2, QR_URL_2]
        self.fetches: list[dict] = []
        self.polls: list[str] = []

    async def __call__(self, method, url, *, headers, timeout, data=None):
        if weixin_login.EP_GET_BOT_QR in url:
            self.fetches.append(json.loads(data or "{}"))
            return {"qrcode": f"qr-{len(self.fetches)}", "qrcode_img_content": self.qr_urls[len(self.fetches) - 1]}
        assert weixin_login.EP_GET_QR_STATUS in url
        self.polls.append(url)
        return self.statuses.pop(0) if self.statuses else {"status": "wait"}


@pytest.fixture
def wx(box, monkeypatch):  # noqa: F811
    fake = FakeILink()
    monkeypatch.setattr(weixin_login, "_request", fake)
    weixin_login._SESSIONS.clear()
    runtime._LIVE.clear()
    monkeypatch.delenv("WEIXIN_ACCOUNT_ID", raising=False)
    from hermes_cli import weixin_api

    weixin_api._LOGINS.clear()
    datastore._verified_schemas.clear()
    asyncio.run(default_credential_store().initialize())
    return fake


def set_flag(root, on: bool):
    cfg = yaml.safe_load((root / "config.yaml").read_text()) or {}
    cfg.setdefault("platforms", {})["weixin"] = {"enabled_in_ui": on}
    (root / "config.yaml").write_text(yaml.safe_dump(cfg))
    from hermes_cli import config as config_mod

    for name in ("_LOAD_CONFIG_CACHE", "_RAW_CONFIG_CACHE"):
        if hasattr(config_mod, name):
            getattr(config_mod, name).clear()


def as_user(monkeypatch, user):
    _session_as(monkeypatch, user)
    return _client(user)


def test_flag_off_hides_everything(box, wx, hermes_root, monkeypatch):  # noqa: F811
    john = as_user(monkeypatch, "john")
    assert john.get("/api/weixin-accounts").json() == {"enabled": False, "accounts": []}
    assert john.post("/api/weixin-accounts/login").status_code == 404
    assert john.get("/api/weixin-accounts/login/x").status_code == 404
    assert john.post("/api/weixin-accounts/x/test").status_code == 404
    assert john.delete("/api/weixin-accounts/x").status_code == 404
    assert wx.fetches == []


def test_login_bind_list_test_and_disconnect(box, wx, hermes_root, monkeypatch):  # noqa: F811
    set_flag(hermes_root, True)
    john = as_user(monkeypatch, "john")
    r = john.post("/api/weixin-accounts/login")
    assert r.status_code == 200, r.text
    start = r.json()
    assert set(start) == {"login_id", "status", "qr_svg"}
    assert start["status"] == "wait" and "<svg" in start["qr_svg"]
    assert QR_URL not in r.text and "qr-1" not in r.text
    assert wx.fetches[-1]["bot_spam_business_data"] == weixin_login._VERIFY_PIN_BUSINESS_DATA
    login_id = start["login_id"]

    # Another person can't see, poll, answer or cancel John's login.
    mary = as_user(monkeypatch, "mary")
    assert mary.get(f"/api/weixin-accounts/login/{login_id}").status_code == 404
    assert mary.post(f"/api/weixin-accounts/login/{login_id}/pin", json={"pin": "123456"}).status_code == 404
    assert mary.delete(f"/api/weixin-accounts/login/{login_id}").status_code == 404

    john = as_user(monkeypatch, "john")
    wx.statuses = [
        {"status": "scaned"},
        {"status": "need_verifycode"},
        {"status": "verify_code_blocked"},
        {"status": "confirmed", "ilink_bot_id": BOT, "bot_token": TOKEN,
         "baseurl": "https://ilinkai.weixin.qq.com", "ilink_user_id": PEER},
    ]
    keys = {"login_id", "status", "qr_svg", "error", "source_id"}
    scanned = john.get(f"/api/weixin-accounts/login/{login_id}").json()
    assert set(scanned) == keys and scanned["status"] == "scanned" and scanned["qr_svg"] is None
    assert john.get(f"/api/weixin-accounts/login/{login_id}").json()["status"] == "need_pin"
    r = john.post(f"/api/weixin-accounts/login/{login_id}/pin", json={"pin": "123456"})
    blocked = r.json()
    assert blocked["status"] == "expired_refreshed" and blocked["error"] == "pin_blocked"
    assert "<svg" in blocked["qr_svg"] and blocked["qr_svg"] != start["qr_svg"]
    assert QR_URL_2 not in r.text
    assert "verify_code=123456" in wx.polls[-1]

    r = john.get(f"/api/weixin-accounts/login/{login_id}")
    done = r.json()
    assert done["status"] == "confirmed" and done["error"] is None and done["source_id"]
    assert TOKEN not in r.text and PEER not in r.text
    # Polling again does not bind twice.
    assert john.get(f"/api/weixin-accounts/login/{login_id}").json()["source_id"] == done["source_id"]
    source_id = done["source_id"]

    source = _box(box["dsn"], lambda c: registry.get_source(c, source_id))
    assert (source.channel, source.address, source.owner_user_id) == ("weixin", BOT, "john")
    assert [(r.profile_slug, r.enabled) for r in source.routes] == [("default", True)]
    assert TOKEN not in json.dumps(source.credential_ref)
    assert source.credential_ref["kind"] == "weixin-bot" and source.credential_ref["profile"] == "default"
    creds = asyncio.run(default_credential_store().resolve_by_kind("weixin-bot", provider="weixin"))
    assert [(c.owner_user_id, c.payload["token"], c.payload["user_id"]) for c in creds] == [("john", TOKEN, PEER)]
    from hermes_cli.web_server import _comms_app_store

    datastore._verified_schemas.clear()
    bound = asyncio.run(PrincipalStore(_comms_app_store()).resolve_by_channel("weixin", PEER))
    assert bound is not None and bound.user_id == "john"
    assert (hermes_root / runtime.CHANGE_MARKER).exists()
    assert TOKEN not in (hermes_root / ".env").read_text() if (hermes_root / ".env").exists() else True

    # A reply from John's arrival leaves through John's bot only.
    found, pconfig = reply_accounts.resolve_send_account("weixin", f"weixin:{BOT}", user_id="john")
    assert found.source_id == source_id
    assert pconfig.token == TOKEN and pconfig.extra["isolated"] is True and pconfig.extra["account_id"] == BOT
    with pytest.raises(reply_accounts.ReplyRefused):
        reply_accounts.resolve_send_account("weixin", f"weixin:{BOT}", user_id="mary")

    # List: John in full, Leo (box owner) status only, Mary nothing.
    mine = john.get("/api/weixin-accounts").json()
    assert mine["enabled"] is True
    (acct,) = mine["accounts"]
    assert set(acct) == {"source_id", "account_label", "owner_user_id", "owner_name", "is_mine", "profile",
                         "status", "paused_until", "last_error", "last_inbound_at"}
    assert acct["is_mine"] is True and acct["status"] == "disconnected" and acct["profile"] == "default"
    assert BOT not in acct["account_label"] and acct["account_label"].endswith("@im.bot")
    leo = as_user(monkeypatch, "leo")
    (other,) = leo.get("/api/weixin-accounts").json()["accounts"]
    assert other["is_mine"] is False and other["owner_name"] == "John"
    assert leo.post(f"/api/weixin-accounts/{source_id}/test").status_code == 403
    assert leo.delete(f"/api/weixin-accounts/{source_id}").status_code == 403
    mary = as_user(monkeypatch, "mary")
    assert mary.get("/api/weixin-accounts").json() == {"enabled": True, "accounts": []}

    # Test send: refused while the gateway does not run the bot, sent to John's
    # own WeChat user once it does, refused again while iLink has it paused.
    john = as_user(monkeypatch, "john")
    assert john.post(f"/api/weixin-accounts/{source_id}/test").json() == {"ok": False, "error": "not_connected"}
    sent = []

    async def fake_direct(*, extra, token, chat_id, message, media_files=None):
        sent.append((extra["account_id"], token, chat_id))
        return {"success": True}

    import gateway.platforms.weixin as platform

    monkeypatch.setattr(platform, "send_weixin_direct", fake_direct)
    health = {"state": "connected", "paused_until": None, "last_error": None, "last_inbound_at": 5.0}
    runtime.write_health(BOT, health, hermes_root)
    assert john.post(f"/api/weixin-accounts/{source_id}/test").json() == {"ok": True, "error": None}
    assert sent == [(BOT, TOKEN, PEER)]
    (acct,) = john.get("/api/weixin-accounts").json()["accounts"]
    assert acct["status"] == "connected" and acct["last_inbound_at"] == 5.0
    runtime.write_health(BOT, {**health, "state": "paused", "paused_until": time.time() + 3600}, hermes_root)
    assert john.post(f"/api/weixin-accounts/{source_id}/test").json() == {"ok": False, "error": "paused"}
    (acct,) = john.get("/api/weixin-accounts").json()["accounts"]
    assert acct["status"] == "paused" and acct["paused_until"] > time.time()

    # Mary scanning John's bot cannot take it over.
    mary = as_user(monkeypatch, "mary")
    login = mary.post("/api/weixin-accounts/login").json()["login_id"]
    wx.statuses = [{"status": "confirmed", "ilink_bot_id": BOT, "bot_token": "other",
                    "ilink_user_id": "o9mary@im.wechat"}]
    taken = mary.get(f"/api/weixin-accounts/login/{login}").json()
    assert taken["status"] == "failed" and taken["error"] == "already_bound" and taken["source_id"] is None
    assert len(asyncio.run(default_credential_store().resolve_by_kind("weixin-bot", provider="weixin"))) == 1

    # Disconnect removes the source, the credential and the channel binding.
    john = as_user(monkeypatch, "john")
    assert john.delete(f"/api/weixin-accounts/{source_id}").json() == {"ok": True}
    assert _box(box["dsn"], lambda c: registry.get_source(c, source_id)) is None
    assert asyncio.run(default_credential_store().resolve_by_kind("weixin-bot", provider="weixin")) == []
    datastore._verified_schemas.clear()
    assert asyncio.run(PrincipalStore(_comms_app_store()).resolve_by_channel("weixin", PEER)) is None
    assert john.get("/api/weixin-accounts").json()["accounts"] == []


def test_cancel_login(box, wx, hermes_root, monkeypatch):  # noqa: F811
    set_flag(hermes_root, True)
    john = as_user(monkeypatch, "john")
    login_id = john.post("/api/weixin-accounts/login").json()["login_id"]
    assert john.delete(f"/api/weixin-accounts/login/{login_id}").json() == {"ok": True}
    assert john.get(f"/api/weixin-accounts/login/{login_id}").status_code == 404


def test_old_box_gets_the_weixin_channel(box):  # noqa: F811
    async def scenario(c):
        await c.execute(f"ALTER TABLE {registry.BOX_SCHEMA}.sources DROP CONSTRAINT sources_channel_check")
        await c.execute(
            f"ALTER TABLE {registry.BOX_SCHEMA}.sources ADD CONSTRAINT sources_channel_check "
            "CHECK (channel IN ('email', 'whatsapp', 'telegram'))"
        )
        await registry.initialize_box(c)
        await registry.initialize_box(c)
        made = await registry.register_source(c, channel="weixin", address=f"weixin:{BOT}", owner_user_id="john")
        assert made.address == BOT
        with pytest.raises(Exception):
            await c.execute(
                f"INSERT INTO {registry.BOX_SCHEMA}.sources (source_id, channel, address, owner_user_id) "
                "VALUES (gen_random_uuid(), 'sms', '1', 'john')"
            )

    _box(box["dsn"], scenario)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(BOT, BOT), (f"weixin:{BOT}", BOT), ("  abc123@im.bot ", "abc123@im.bot")],
)
def test_normalize_weixin(raw, expected):
    assert registry.normalize_address("weixin", raw) == expected


@pytest.mark.parametrize("raw", ["", "has space@im.bot", "../etc@im.bot", "a/b"])
def test_normalize_weixin_refuses_garbage(raw):
    with pytest.raises(registry.SourceRegistryError):
        registry.normalize_address("weixin", raw)


def test_public_views_mask_the_bot_id():
    assert BOT not in registry.public_address("weixin", BOT)
    assert BOT not in registry.public_text(f"bot {BOT} failed", "weixin", BOT)
    # Telegram/WhatsApp masking is unchanged by the new channel.
    assert registry.normalize_address("telegram", "123456789:AAF-secret") == "123456789"
