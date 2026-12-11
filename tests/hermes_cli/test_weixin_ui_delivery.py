"""Tests for PR3 backend pieces: Get ready WeChat item + Needs-you/digest/cron delivery."""

from __future__ import annotations

import asyncio
import sys
import types
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


def _install_fake_person_weixin(monkeypatch, send_mock: AsyncMock):
    """Inject a fake ``gateway.person_weixin_accounts`` module with ``send_to_owner``."""
    mod = types.ModuleType("gateway.person_weixin_accounts")
    mod.send_to_owner = send_mock  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gateway.person_weixin_accounts", mod)
    return mod


# ---------------------------------------------------------------------------
# Get ready: WeChat item gated on platforms.weixin.enabled_in_ui
# ---------------------------------------------------------------------------


def test_get_ready_hides_wechat_when_flag_off():
    from hermes_cli import get_ready

    principal = SimpleNamespace(user_id="leo", role="owner", is_owner=True)
    ctx = get_ready.Context(principal=principal, config={}, env={})
    ids = [item.id for item in get_ready.visible_items(ctx)]
    assert "wechat" not in ids
    assert not get_ready.can_see(ctx, "wechat")


def test_get_ready_shows_wechat_in_connections_when_flag_on():
    from hermes_cli import get_ready

    principal = SimpleNamespace(user_id="mia", role="member", is_owner=False)
    cfg = {"platforms": {"weixin": {"enabled_in_ui": True}}}
    ctx = get_ready.Context(principal=principal, config=cfg, env={})
    items = get_ready.visible_items(ctx)
    ids = [item.id for item in items]
    assert "wechat" in ids
    assert ids.index("wechat") == ids.index("whatsapp") + 1
    wechat_item = next(i for i in items if i.id == "wechat")
    assert wechat_item.group == get_ready.CONNECTIONS
    assert wechat_item.required is False


@pytest.mark.parametrize(
    ("accounts", "expected_status", "expected_detail"),
    [
        ([], "not_started", "wechat.none"),
        ([{"source_id": "s1", "status": "connected"}], "done", "wechat.done"),
        ([{"source_id": "s1", "status": "paused"}], "attention", "wechat.paused"),
        ([{"source_id": "s1", "status": "stopped"}], "attention", "wechat.stopped"),
    ],
)
def test_get_ready_status_wechat(monkeypatch, accounts, expected_status, expected_detail):
    from hermes_cli import get_ready

    monkeypatch.setattr(get_ready, "weixin_accounts", lambda user_id=None: accounts)
    principal = SimpleNamespace(user_id="leo", role="owner", is_owner=True)
    cfg = {"platforms": {"weixin": {"enabled_in_ui": True}}}
    ctx = get_ready.Context(principal=principal, config=cfg, env={})
    status = asyncio.run(get_ready.status_wechat(ctx))
    assert status.status == expected_status
    assert status.detail == expected_detail


# ---------------------------------------------------------------------------
# Delivery: Needs-you, digest, owner_routing, and cron
# ---------------------------------------------------------------------------


def test_needs_you_push_delivers_to_wechat(monkeypatch, tmp_path):
    from hermes_cli import needs_you
    from plugins.platforms.app import push as app_push

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(app_push, "send_push", AsyncMock(return_value=0))
    wx_send = AsyncMock(return_value=True)
    _install_fake_person_weixin(monkeypatch, wx_send)

    items = [
        {
            "id": "notif:1",
            "source": "notification",
            "severity": "approval",
            "title": "Approve invoice",
            "detail": "Vendor ABC — $500",
            "href": "/needs-you",
            "context": {},
            "actions": [{"kind": "approve"}],
        }
    ]
    # First call seeds the push ledger; second call sees notif:1 as newly appeared.
    assert asyncio.run(needs_you.push_new("leo", [])) == 0
    sent = asyncio.run(needs_you.push_new("leo", items))
    assert sent == 1
    wx_send.assert_awaited_once_with("leo", "Approve invoice\nVendor ABC — $500", media_paths=None)


def test_review_pass_weekly_digest_delivers_to_wechat(monkeypatch):
    from hermes_cli import (
        access,
        goal_conflicts,
        goal_purpose,
        goal_suggestions,
        human_comms,
        profile_suggestion,
        review_pass,
        skill_promotion,
    )

    wx_send = AsyncMock(return_value=True)
    _install_fake_person_weixin(monkeypatch, wx_send)

    principal = SimpleNamespace(user_id="leo", role="owner", is_owner=True)
    fake_store = SimpleNamespace()
    fake_tree = SimpleNamespace(
        registry=SimpleNamespace(
            _store=fake_store,
            initialize=AsyncMock(),
            list_goals=AsyncMock(return_value=[]),
        )
    )
    fake_notifications = SimpleNamespace(
        create=AsyncMock(
            return_value=SimpleNamespace(
                notification=SimpleNamespace(id="n-digest-1"),
                created=True,
                deliver_now=True,
            )
        )
    )

    monkeypatch.setattr(goal_purpose, "default_tree_store", lambda: fake_tree)
    monkeypatch.setattr(
        access,
        "PrincipalStore",
        lambda _s: SimpleNamespace(get_owner=AsyncMock(return_value=principal)),
    )
    monkeypatch.setattr(human_comms, "NotificationStore", lambda _s: fake_notifications)
    monkeypatch.setattr(
        skill_promotion,
        "SkillPromotionStore",
        lambda _s: SimpleNamespace(initialize=AsyncMock()),
    )
    monkeypatch.setattr(
        profile_suggestion, "generate_suggestion", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(goal_conflicts, "detect_conflicts", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        goal_conflicts,
        "weekly_digest",
        AsyncMock(return_value=("Weekly digest", ["Line 1", "Line 2"])),
    )
    monkeypatch.setattr(goal_suggestions, "run_suggestion_pass", AsyncMock(return_value=0))

    result = asyncio.run(
        review_pass.run_review_pass(
            deliver=True,
            now=datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc),
        )
    )
    assert result.digest_notification_id == "n-digest-1"
    wx_send.assert_awaited_once_with("leo", "Weekly digest\n\nLine 1\nLine 2", media_paths=None)


def test_owner_routing_deliver_falls_back_to_wechat(monkeypatch):
    from custom.shared import owner_routing

    wx_send = AsyncMock(return_value=True)
    _install_fake_person_weixin(monkeypatch, wx_send)
    in_app = AsyncMock(return_value=True)
    monkeypatch.setattr(owner_routing, "notify_in_app", in_app)

    person = SimpleNamespace(user_id="mia", channels=())
    owner = SimpleNamespace(user_id="leo")
    ok = owner_routing.deliver(
        person,
        owner,
        "<b>Hourly Digest</b>\nAll clear",
        send=lambda *a, **kw: False,
        title="Hourly Digest",
        dedupe_key="digest:1",
    )
    assert ok is True
    wx_send.assert_awaited_once_with("mia", "Hourly Digest\nAll clear", media_paths=None)
    assert not in_app.called


def test_cron_delivery_targets_includes_wechat_when_connected(monkeypatch):
    from cron import scheduler
    from hermes_cli import weixin_delivery

    monkeypatch.setattr(weixin_delivery, "has_connected_weixin", lambda user_id=None: True)
    targets = scheduler.cron_delivery_targets()
    wx = next((t for t in targets if t["id"] == "weixin"), None)
    assert wx is not None
    assert wx["name"] == "WeChat"
    assert wx["home_target_set"] is True


def test_cron_deliver_result_targets_owner_wechat(monkeypatch):
    from cron import scheduler

    wx_send = AsyncMock(return_value=True)
    _install_fake_person_weixin(monkeypatch, wx_send)
    monkeypatch.delenv("WEIXIN_HOME_CHANNEL", raising=False)
    monkeypatch.setattr(scheduler, "load_config", lambda: {"cron": {"wrap_response": False}})

    job = {
        "id": "job-wx-1",
        "name": "Morning brief",
        "deliver": "weixin",
        "owner_user_id": "leo",
    }
    err = scheduler._deliver_result(job, "Good morning from Aquarium")
    assert err is None
    wx_send.assert_awaited_once_with("leo", "Good morning from Aquarium", media_paths=None)


def test_cron_deliver_result_reports_error_when_owner_wechat_unavailable(monkeypatch):
    from cron import scheduler

    wx_send = AsyncMock(return_value=False)
    _install_fake_person_weixin(monkeypatch, wx_send)
    monkeypatch.delenv("WEIXIN_HOME_CHANNEL", raising=False)
    monkeypatch.setattr(scheduler, "load_config", lambda: {"cron": {"wrap_response": False}})

    job = {
        "id": "job-wx-2",
        "name": "Morning brief",
        "deliver": "weixin:owner:mia",
        "owner_user_id": "mia",
    }
    err = scheduler._deliver_result(job, "Hello Mia")
    assert err is not None
    assert "mia" in err
    wx_send.assert_awaited_once_with("mia", "Hello Mia", media_paths=None)
