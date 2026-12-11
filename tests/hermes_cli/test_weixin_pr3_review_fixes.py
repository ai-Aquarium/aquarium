"""Real-import regression tests for the 6 PR3 review findings against PR2 on develop."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


# ---------------------------------------------------------------------------
# Finding 1 [security]: cron must not allow weixin:owner:<other> cross-user send
# ---------------------------------------------------------------------------


def test_finding1_cron_rejects_cross_user_weixin_owner_target():
    from cron import scheduler

    job = {
        "id": "job-cross-1",
        "name": "Cross-user attempt",
        "deliver": "weixin:owner:victim",
        "owner_user_id": "attacker",
    }
    target = scheduler._resolve_single_delivery_target(job, "weixin:owner:victim")
    assert target is None

    # Job with no owner at all must also be refused.
    anon_job = {"id": "job-anon", "name": "Anon", "deliver": "weixin:owner:victim"}
    assert scheduler._resolve_single_delivery_target(anon_job, "weixin:owner:victim") is None

    # Same owner is allowed.
    own_job = {
        "id": "job-own",
        "name": "Own",
        "deliver": "weixin:owner:leo",
        "owner_user_id": "leo",
    }
    own_target = scheduler._resolve_single_delivery_target(own_job, "weixin:owner:leo")
    assert own_target is not None
    assert own_target["owner_user_id"] == "leo"


# ---------------------------------------------------------------------------
# Finding 2 [bug]: list_weixin_accounts must use real async source_registry + read_health
# ---------------------------------------------------------------------------


def test_finding2_list_weixin_accounts_uses_real_registry_and_read_health(
    monkeypatch, tmp_path
):
    from gateway import person_weixin_accounts as runtime
    from hermes_cli import get_ready, source_registry as registry, weixin_delivery

    # Write a real health file using PR2's real write_health() into tmp_path.
    runtime.write_health(
        "bot-leo-1",
        {
            "state": "connected",
            "paused_until": None,
            "last_error": None,
            "last_inbound_at": 1796950000.0,
        },
        hermes_home=tmp_path,
    )

    fake_conn = SimpleNamespace(close=AsyncMock())
    fake_source = registry.Source(
        source_id="src-wx-1",
        channel="weixin",
        address="bot-leo-1",
        owner_user_id="leo",
        display="Leo WeChat",
        enabled=True,
        credential_ref={"profile": "default"},
    )

    monkeypatch.setattr(registry, "connect_box", AsyncMock(return_value=fake_conn))
    monkeypatch.setattr(
        registry,
        "list_sources",
        AsyncMock(return_value=[fake_source]),
    )
    monkeypatch.setattr(
        registry,
        "_registry_entry",
        lambda _profile: SimpleNamespace(hermes_home=tmp_path),
    )

    accounts = weixin_delivery.list_weixin_accounts("leo")
    assert len(accounts) == 1
    assert accounts[0]["source_id"] == "src-wx-1"
    assert accounts[0]["status"] == "connected"
    assert weixin_delivery.has_connected_weixin("leo") is True

    # And get_ready.status_wechat sees it as DONE without mocking get_ready.weixin_accounts.
    principal = SimpleNamespace(user_id="leo", role="owner", is_owner=True)
    ctx = get_ready.Context(
        principal=principal,
        config={"platforms": {"weixin": {"enabled_in_ui": True}}},
        env={},
    )
    status = asyncio.run(get_ready.status_wechat(ctx))
    assert status.status == get_ready.DONE
    assert status.detail == "wechat.done"


# ---------------------------------------------------------------------------
# Finding 4 [bug]: deliver="weixin" jobs created in WeChat must route via send_to_owner
# ---------------------------------------------------------------------------


def test_finding4_cron_deliver_weixin_job_created_in_wechat_uses_send_to_owner(
    monkeypatch,
):
    from cron import scheduler
    from gateway import person_weixin_accounts as runtime

    send_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(runtime, "send_to_owner", send_mock)
    monkeypatch.delenv("WEIXIN_HOME_CHANNEL", raising=False)
    monkeypatch.delenv("WEIXIN_TOKEN", raising=False)
    monkeypatch.setattr(scheduler, "load_config", lambda: {"cron": {"wrap_response": False}})

    job = {
        "id": "job-wx-origin-1",
        "name": "Daily summary",
        "deliver": "weixin",
        "owner_user_id": "leo",
        "origin": {
            "platform": "weixin",
            "chat_id": "ilink-peer-123",
            "user_id": "leo",
            "account_id": "weixin:bot-leo-1",
        },
    }
    err = scheduler._deliver_result(job, "Daily summary text")
    assert err is None
    send_mock.assert_awaited_once_with("leo", "Daily summary text", media_paths=None)


# ---------------------------------------------------------------------------
# Finding 5 [bug]: non-admin members must receive Needs-you WeChat alerts
# ---------------------------------------------------------------------------


def test_finding5_member_gets_wechat_alert_without_instance_web_push(
    monkeypatch, tmp_path
):
    from gateway import person_weixin_accounts as runtime
    from hermes_cli import needs_you, web_server
    from plugins.platforms.app import push as app_push

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    web_push_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(app_push, "send_push", web_push_mock)
    wx_send_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(runtime, "send_to_owner", wx_send_mock)

    items = [
        {
            "id": "notif:member-1",
            "source": "notification",
            "severity": "approval",
            "title": "Confirm schedule",
            "detail": "Tomorrow 9 AM",
            "href": "/needs-you",
            "context": {},
            "actions": [{"kind": "approve"}],
        }
    ]
    # Seed ledger, then push via the member path (push_new_wechat).
    assert asyncio.run(needs_you.push_new_wechat("mia", [])) == 0
    sent = asyncio.run(needs_you.push_new_wechat("mia", items))
    assert sent == 1
    web_push_mock.assert_not_awaited()
    wx_send_mock.assert_awaited_once_with(
        "mia", "Confirm schedule\nTomorrow 9 AM", media_paths=None
    )

    # Verify web_server's /api/needs-you route schedules push_new_wechat for members.
    import inspect

    src = inspect.getsource(web_server.needs_you)
    assert "push_new_wechat" in src


# ---------------------------------------------------------------------------
# Finding 6 [bug]: weekly digest must respect deliver_now (quiet hours) and created (dedupe)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("created_flag", "deliver_now_flag", "should_send"),
    [
        (True, True, True),
        (True, False, False),   # quiet hours: deliver_now=False
        (False, True, False),   # duplicate pending digest for same week: created=False
        (False, False, False),
    ],
)
def test_finding6_weekly_digest_respects_created_and_deliver_now(
    monkeypatch, created_flag, deliver_now_flag, should_send
):
    from gateway import person_weixin_accounts as runtime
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
    monkeypatch.setattr(runtime, "send_to_owner", wx_send)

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
            return_value=human_comms.CreateResult(
                notification=SimpleNamespace(id="n-digest-1"),
                created=created_flag,
                auto_answered=False,
                deliver_now=deliver_now_flag,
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
        AsyncMock(return_value=("Weekly digest", ["Line 1"])),
    )
    monkeypatch.setattr(goal_suggestions, "run_suggestion_pass", AsyncMock(return_value=0))

    asyncio.run(
        review_pass.run_review_pass(
            deliver=True,
            now=datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc),
        )
    )
    if should_send:
        wx_send.assert_awaited_once_with("leo", "Weekly digest\n\nLine 1", media_paths=None)
    else:
        wx_send.assert_not_awaited()
