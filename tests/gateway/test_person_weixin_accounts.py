"""Per-person WeChat bots in the gateway (gateway/person_weixin_accounts.py):
which sources run, that a person's adapter never inherits the install's
WEIXIN_* bot, who may talk to it, which person a message is handled as, which
bot a reply leaves through, session isolation per (bot, peer), hot add/remove
and the ``send_to_owner`` delivery helper. Credentials live in the real file
credential store under the test HERMES_HOME; adapters are fakes except where
the real ``WeixinAdapter`` constructor is the thing under test."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from gateway import person_weixin_accounts as wx
from gateway.config import Platform
from gateway.session import SessionSource, build_session_key
from hermes_cli.access import Principal
from hermes_cli.credential_store import default_credential_store

ALICE = Principal(user_id="alice", display="Alice", role="member")
BOB = Principal(user_id="bob", display="Bob", role="admin")
ALICE_BOT, BOB_BOT = "a1b2c3d4e5@im.bot", "f6f7f8f9f0@im.bot"
ALICE_WX, BOB_WX = "o9alice@im.wechat", "o9bob@im.wechat"


def save(principal, bot, peer, token):
    asyncio.run(
        default_credential_store().put(
            principal, provider="weixin", name=bot, kind="weixin-bot",
            payload={"token": token, "account_id": bot, "user_id": peer},
            visibility=f"private:{principal.user_id}",
        )
    )


def source(source_id, bot, owner, *, enabled=True, profile="default"):
    return SimpleNamespace(
        source_id=source_id, channel="weixin", address=bot, owner_user_id=owner,
        enabled=enabled, credential_ref={"profile": profile, "kind": "weixin-bot",
                                         "provider": "weixin", "name": bot},
        routes=(SimpleNamespace(profile_slug=profile, enabled=True),),
    )


def creds():
    return {"default": asyncio.run(default_credential_store().resolve_by_kind("weixin-bot", provider="weixin"))}


class FakePrincipalStore:
    async def get(self, user_id):
        return {"alice": ALICE, "bob": BOB}.get(user_id)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for key in ("WEIXIN_TOKEN", "WEIXIN_ACCOUNT_ID", "WEIXIN_DM_POLICY", "WEIXIN_ALLOWED_USERS"):
        monkeypatch.delenv(key, raising=False)
    wx._LIVE.clear()
    yield tmp_path
    wx._LIVE.clear()


def make_runner(sources_box):
    from gateway.run import GatewayRunner

    runner = object.__new__(GatewayRunner)
    install = MagicMock(name="install-weixin")
    runner.adapters = {Platform.WEIXIN: install}
    runner.config = SimpleNamespace(platforms={})
    runner.session_store = None
    runner._busy_text_mode = None
    runner._running = True
    runner.created, runner.disconnected, runner.handled = [], [], []

    def create(platform, config):
        adapter = MagicMock(name=config.extra["account_id"])
        adapter.config = config
        adapter.health.return_value = {
            "state": "connected", "paused_until": None, "last_error": None, "last_inbound_at": None,
        }
        runner.created.append(adapter)
        return adapter

    async def connect(adapter, platform, **_):
        return True

    async def disconnect(adapter, platform):
        runner.disconnected.append(adapter)

    async def handle(event):
        runner.handled.append(event.source)
        return "ok"

    async def load():
        found = await default_credential_store().resolve_by_kind("weixin-bot", provider="weixin")
        return list(sources_box), {"default": found}

    runner._create_adapter = create
    runner._connect_adapter_with_timeout = connect
    runner._safe_adapter_disconnect = disconnect
    runner._handle_message = handle
    runner._get_principal_store = lambda: FakePrincipalStore()
    runner._handle_active_session_busy_message = MagicMock()
    runner._load_person_wx_state = load
    return runner, install


def test_only_enabled_sources_with_the_owners_own_credential_run(home):
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    save(BOB, BOB_BOT, BOB_WX, "tok-bob")
    sources = [
        source("s1", ALICE_BOT, "alice"),
        source("s2", BOB_BOT, "bob", enabled=False),
        # A source claiming Alice's bot for Bob never gets Alice's token.
        source("s3", "c0ffee@im.bot", "bob"),
        source("s4", ALICE_BOT, "alice", profile="cfo"),
    ]
    desired = wx.desired_weixin_accounts(sources, creds(), served={"default"})
    assert list(desired) == [f"weixin:{ALICE_BOT}"]
    spec = desired[f"weixin:{ALICE_BOT}"]
    assert (spec.owner_user_id, spec.peer_user_id, spec.token) == ("alice", ALICE_WX, "tok-alice")
    # The install's own bot is never run a second time as a person's bot.
    assert wx.desired_weixin_accounts(sources, creds(), served={"default"}, install_account_id=ALICE_BOT) == {}


def test_person_adapter_ignores_the_install_bot_env(home, monkeypatch):
    pytest.importorskip("aiohttp")
    from gateway.platforms.weixin import WeixinAdapter

    monkeypatch.setenv("WEIXIN_TOKEN", "install-token")
    monkeypatch.setenv("WEIXIN_ACCOUNT_ID", "install@im.bot")
    monkeypatch.setenv("WEIXIN_DM_POLICY", "open")
    monkeypatch.setenv("WEIXIN_ALLOWED_USERS", "stranger@im.wechat")
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    spec = wx.desired_weixin_accounts([source("s1", ALICE_BOT, "alice")], creds(), served={"default"})[
        f"weixin:{ALICE_BOT}"
    ]
    adapter = WeixinAdapter(wx.platform_config(spec))
    assert adapter._account_id == ALICE_BOT
    assert adapter._token == "tok-alice"
    assert adapter._dm_policy == "allowlist"
    assert adapter._allow_from == [ALICE_WX]
    assert adapter._group_policy == "disabled"


def test_hot_add_remove_leaves_other_bots_alone(home):
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    save(BOB, BOB_BOT, BOB_WX, "tok-bob")
    box = [source("s1", ALICE_BOT, "alice")]
    runner, _install = make_runner(box)
    asyncio.run(runner._reconcile_person_weixin_accounts())
    assert set(runner._person_wx_adapters()) == {f"weixin:{ALICE_BOT}"}
    alice_adapter = runner._person_wx_adapters()[f"weixin:{ALICE_BOT}"]
    cfg = alice_adapter.config
    assert cfg.extra["isolated"] is True and cfg.extra["allow_from"] == [ALICE_WX]
    assert wx.read_health(ALICE_BOT)["state"] == "connected"

    box.append(source("s2", BOB_BOT, "bob"))
    asyncio.run(runner._reconcile_person_weixin_accounts())
    assert set(runner._person_wx_adapters()) == {f"weixin:{ALICE_BOT}", f"weixin:{BOB_BOT}"}
    assert runner._person_wx_adapters()[f"weixin:{ALICE_BOT}"] is alice_adapter
    assert runner.disconnected == []

    box.pop(0)
    asyncio.run(runner._reconcile_person_weixin_accounts())
    assert set(runner._person_wx_adapters()) == {f"weixin:{BOB_BOT}"}
    assert runner.disconnected == [alice_adapter]
    assert wx.read_health(ALICE_BOT)["state"] == "disconnected"

    asyncio.run(runner._stop_all_person_wx())
    assert runner._person_wx_adapters() == {} and wx._LIVE == {}


def test_messages_are_handled_as_the_owner_and_reply_through_the_receiving_bot(home):
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    save(BOB, BOB_BOT, BOB_WX, "tok-bob")
    runner, install = make_runner([source("s1", ALICE_BOT, "alice"), source("s2", BOB_BOT, "bob")])
    asyncio.run(runner._reconcile_person_weixin_accounts())
    handler = runner._make_person_wx_handler(f"weixin:{ALICE_BOT}")

    def event(user):
        return SimpleNamespace(source=SessionSource(
            platform=Platform.WEIXIN, chat_id=user, chat_type="dm", user_id=user,
        ))

    ok = event(ALICE_WX)
    assert asyncio.run(handler(ok)) == "ok"
    assert ok.source.account_id == f"weixin:{ALICE_BOT}"
    assert (ok.source.internal_user_id, ok.source.internal_user_role) == ("alice", "member")
    # Bob writing to Alice's bot is dropped, never handled as anyone.
    assert asyncio.run(handler(event(BOB_WX))) is None
    assert len(runner.handled) == 1
    assert runner._is_user_authorized(ok.source) is True
    stranger = SessionSource(platform=Platform.WEIXIN, chat_id=BOB_WX, chat_type="dm",
                             user_id=BOB_WX, account_id=f"weixin:{ALICE_BOT}")
    assert runner._is_user_authorized(stranger) is False

    assert runner._source_adapter(ok.source) is runner._person_wx_adapters()[f"weixin:{ALICE_BOT}"]
    legacy = SessionSource(platform=Platform.WEIXIN, chat_id="x", chat_type="dm", user_id="x")
    assert runner._source_adapter(legacy) is install
    gone = SessionSource(platform=Platform.WEIXIN, chat_id="x", chat_type="dm", user_id="x",
                         account_id="weixin:removed@im.bot")
    assert runner._source_adapter(gone) is None


def test_session_key_isolates_each_bot_and_peer():
    def key(bot, peer):
        return build_session_key(SessionSource(
            platform=Platform.WEIXIN, chat_id=peer, chat_type="dm", user_id=peer,
            account_id=f"weixin:{bot}",
        ))

    keys = {key(ALICE_BOT, ALICE_WX), key(BOB_BOT, ALICE_WX), key(ALICE_BOT, BOB_WX)}
    assert len(keys) == 3
    assert all(ALICE_BOT in k for k in (key(ALICE_BOT, ALICE_WX), key(ALICE_BOT, BOB_WX)))


def test_send_to_owner_uses_the_owners_bot_and_bound_user(home, monkeypatch):
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    runner, _ = make_runner([source("s1", ALICE_BOT, "alice")])
    asyncio.run(runner._reconcile_person_weixin_accounts())
    sent = []

    async def fake_direct(*, extra, token, chat_id, message, media_files=None):
        sent.append((extra, token, chat_id, message, media_files))
        return {"success": True}

    import gateway.platforms.weixin as platform

    monkeypatch.setattr(platform, "send_weixin_direct", fake_direct)
    assert asyncio.run(wx.send_to_owner("alice", "hi", media_paths=["/tmp/a.png"])) is True
    extra, token, chat_id, message, media = sent[0]
    assert (token, chat_id, message, media) == ("tok-alice", ALICE_WX, "hi", [("/tmp/a.png", False)])
    assert extra["isolated"] is True and extra["account_id"] == ALICE_BOT

    # Nobody else's bot is used for Bob, who has none.
    assert asyncio.run(wx.send_to_owner("bob", "hi")) is False
    assert len(sent) == 1

    adapter = runner._person_wx_adapters()[f"weixin:{ALICE_BOT}"]
    adapter.health.return_value = {"state": "paused", "paused_until": time.time() + 3600,
                                   "last_error": "session expired", "last_inbound_at": None}
    assert asyncio.run(wx.send_to_owner("alice", "hi")) is False
    assert len(sent) == 1


def test_health_file_goes_stale_when_the_gateway_stops_reporting(home):
    wx.write_health(ALICE_BOT, {"state": "paused", "paused_until": time.time() + 600,
                                "last_error": "expired", "last_inbound_at": 1.0})
    assert wx.read_health(ALICE_BOT)["state"] == "paused"
    path = home / "weixin" / "runtime" / f"{ALICE_BOT}.json"
    data = json.loads(path.read_text())
    data["updated_at"] = time.time() - wx.HEALTH_STALE_SECONDS - 1
    path.write_text(json.dumps(data))
    assert wx.read_health(ALICE_BOT)["state"] == "disconnected"


# -- review follow-ups ------------------------------------------------------------


def test_repro_stored_base_url_outside_ilink_is_never_polled(home):
    for bad in ("http://169.254.169.254/latest", "https://evil.example.com",
                "https://ilinkai.weixin.qq.com.evil.io", "http://ilinkai.weixin.qq.com"):
        asyncio.run(default_credential_store().put(
            ALICE, provider="weixin", name=ALICE_BOT, kind="weixin-bot",
            payload={"token": "t", "account_id": ALICE_BOT, "user_id": ALICE_WX, "base_url": bad},
            visibility="private:alice",
        ))
        spec = wx.desired_weixin_accounts([source("s1", ALICE_BOT, "alice")], creds(), served={"default"})[
            f"weixin:{ALICE_BOT}"
        ]
        assert wx.platform_config(spec).extra.get("base_url") in (None, "https://ilinkai.weixin.qq.com"), bad


def test_repro_busy_follow_up_is_authorized_and_keyed_like_the_run(home):
    pytest.importorskip("aiohttp")
    from gateway.platforms.weixin import WeixinAdapter

    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    runner, _ = make_runner([source("s1", ALICE_BOT, "alice")])
    asyncio.run(runner._reconcile_person_weixin_accounts())
    spec = runner._person_wx_specs()[f"weixin:{ALICE_BOT}"]
    real = WeixinAdapter(wx.platform_config(spec))
    # What the adapter hands its busy-session guard, before any handler runs.
    raw = real.build_source(chat_id=ALICE_WX, chat_type="dm", user_id=ALICE_WX, user_name=ALICE_WX)
    assert raw.account_id == f"weixin:{ALICE_BOT}"
    assert runner._is_user_authorized(raw) is True


def test_repro_clarify_reply_is_keyed_like_the_run_that_asked(home):
    pytest.importorskip("aiohttp")
    from gateway.platforms.weixin import WeixinAdapter
    from tools import clarify_gateway

    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    runner, _ = make_runner([source("s1", ALICE_BOT, "alice")])
    asyncio.run(runner._reconcile_person_weixin_accounts())
    key = f"weixin:{ALICE_BOT}"
    real = WeixinAdapter(wx.platform_config(runner._person_wx_specs()[key]))

    def inbound(user):
        return real.build_source(chat_id=user, chat_type="dm", user_id=user, user_name=user)

    # The run registers its prompt under the key of the source it was handled as.
    assert asyncio.run(runner._make_person_wx_handler(key)(SimpleNamespace(source=inbound(ALICE_WX)))) == "ok"
    run_key = runner._session_key_for_source(runner.handled[-1])
    clarify_gateway.register(clarify_id="wx-clarify", session_key=run_key, question="Which one?", choices=None)
    try:
        # The adapter's guard looks the prompt up by its intake key, before any handler.
        intake_key = build_session_key(inbound(ALICE_WX))
        assert clarify_gateway.get_pending_for_session(intake_key, include_choice_prompts=True) is not None
    finally:
        clarify_gateway.clear_session(run_key)
    # Only the bound sender is taken as the owner at intake.
    assert inbound(BOB_WX).internal_user_id is None


def test_repro_disabled_route_stops_the_bot(home):
    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    off = source("s1", ALICE_BOT, "alice")
    off.routes = (SimpleNamespace(profile_slug="default", enabled=False),)
    assert wx.desired_weixin_accounts([off], creds(), served={"default"}) == {}
    # Rerouted to another profile: only the gateway serving that profile runs it.
    off.routes += (SimpleNamespace(profile_slug="cfo", enabled=True),)
    assert wx.desired_weixin_accounts([off], creds(), served={"default"}) == {}
    (spec,) = wx.desired_weixin_accounts([off], creds(), served={"default", "cfo"}).values()
    assert spec.profile == "cfo" and spec.token == "tok-alice"


def test_repro_busy_follow_up_from_a_suspended_owner_is_dropped(home):
    pytest.importorskip("aiohttp")
    import dataclasses
    from gateway.platforms.weixin import WeixinAdapter
    from gateway.platforms.base import MessageEvent
    from gateway.run import GatewayRunner

    save(ALICE, ALICE_BOT, ALICE_WX, "tok-alice")
    runner, _ = make_runner([source("s1", ALICE_BOT, "alice")])
    asyncio.run(runner._reconcile_person_weixin_accounts())
    key = f"weixin:{ALICE_BOT}"
    real = WeixinAdapter(wx.platform_config(runner._person_wx_specs()[key]))
    raw = real.build_source(chat_id=ALICE_WX, chat_type="dm", user_id=ALICE_WX, user_name=ALICE_WX)
    assert asyncio.run(runner._person_wx_owner_still_active(raw)) is True

    suspended = dataclasses.replace(ALICE, active=False)

    class SuspendedStore:
        async def get(self, user_id):
            return suspended if user_id == "alice" else None

    runner._get_principal_store = lambda: SuspendedStore()
    runner._draining = False
    runner._enqueue_fifo = MagicMock()
    event = MessageEvent(text="also do this", source=raw)
    handled = asyncio.run(GatewayRunner._handle_active_session_busy_message(runner, event, build_session_key(raw)))
    assert handled is True
    runner._enqueue_fifo.assert_not_called()


def test_repro_plain_text_approve_is_checked_as_approve(monkeypatch):
    from gateway.platforms.base import MessageEvent
    from gateway.run import GatewayRunner
    import tools.approval as approval

    runner = object.__new__(GatewayRunner)
    runner._draining = False
    runner._is_user_authorized = lambda source: True
    checked = []

    def check(source, verb):
        checked.append(verb)
        return "not allowed"

    runner._check_slash_access = check
    runner._source_adapter = lambda source: None
    monkeypatch.setattr(approval, "has_blocking_approval", lambda key: True)
    src = SessionSource(platform=Platform.WEIXIN, chat_id=ALICE_WX, chat_type="dm", user_id=ALICE_WX)
    for word, verb in (("yes", "approve"), ("always", "approve"), ("no", "deny")):
        asyncio.run(GatewayRunner._handle_active_session_busy_message(runner, MessageEvent(text=word, source=src), "k"))
        assert checked[-1] == verb
