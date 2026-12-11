"""End-to-end and unit tests for PR 2 work-queue entry-point wiring."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from hermes_cli import work_queue as wq


@pytest.fixture
def isolated_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point work_queue at an isolated temp HERMES_HOME with max_running=1."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    cfg = {
        "work_queue": {
            "enabled": True,
            "max_running": 1,
            "aging_minutes": 5,
            "system_priority": 5,
            "role_priorities": {
                "owner": 1,
                "admin": 2,
                "member": 3,
                "viewer": 4,
            },
        }
    }
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with wq._CONFIG_CACHE_LOCK:
        wq._CONFIG_CACHE.clear()
    with wq._INITIALIZED_DBS_LOCK:
        wq._INITIALIZED_DBS.clear()
    return tmp_path


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


# ── 1. Agent-home streaming chat E2E (capacity 1) ────────────────────────────


def test_agent_home_chat_stream_e2e_capacity_1(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """Real queue at capacity 1: second chat waits, gets queued/queue_started events, then runs."""
    from hermes_cli import web_server as ws

    chat1_started = threading.Event()
    chat1_release = threading.Event()
    chat2_started = threading.Event()
    seen_slots: dict[str, object] = {}

    def fake_run_session_turn_sync(*, user_message, session_db=None, **kwargs):
        seen_slots[user_message] = wq.current_slot()
        if user_message == "first message":
            chat1_started.set()
            assert chat1_release.wait(timeout=5.0), "chat 1 release timed out"
            return {"final_response": "reply 1"}, {}
        chat2_started.set()
        return {"final_response": "reply 2"}, {}

    monkeypatch.setattr("gateway.session_chat.run_session_turn_sync", fake_run_session_turn_sync)
    monkeypatch.setattr(ws, "_open_session_db_for_profile", lambda _profile: MagicMock())

    async def _noop_flush(*_a, **_kw):
        return None

    monkeypatch.setattr(ws, "_flush_agent_home_trace", _noop_flush)

    principal_owner = SimpleNamespace(user_id="root", display="Owner", role="owner", is_owner=True)
    principal_member = SimpleNamespace(user_id="mia", display="Member", role="member", is_owner=False)

    async def _run_e2e():
        def _make_entry(sid: str):
            return {
                "session_id": sid,
                "buffer": [],
                "subs": [],
                "done": False,
                "agent": None,
                "cancel_requested": False,
                "queue_cancel_event": threading.Event(),
                "profile": "default",
                "started_at": time.time(),
                "input_lock": threading.Lock(),
                "inputs_closed": False,
                "interrupt_requested": False,
                "steer_held": [],
                "steer_inflight": [],
                "queued": [],
                "next_run_id": None,
            }

        loop = asyncio.get_running_loop()
        entry1 = _make_entry("sess-1")
        entry2 = _make_entry("sess-2")

        ws._start_chat_run(
            "run-1",
            entry1,
            loop,
            principal_owner,
            "default",
            "sess-1",
            "first message",
            None,
            None,
        )

        # Wait until chat 1 is actively running inside the 1 available slot.
        deadline = time.monotonic() + 5.0
        while not chat1_started.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert chat1_started.is_set(), "chat 1 did not start"

        # Now start chat 2 while capacity=1 is occupied.
        ws._start_chat_run(
            "run-2",
            entry2,
            loop,
            principal_member,
            "default",
            "sess-2",
            "second message",
            None,
            None,
        )

        # Wait for chat 2 to emit a `queued` event.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if any(ev == "queued" for ev, _ in entry2["buffer"]):
                break
            await asyncio.sleep(0.02)

        queued_events = [data for ev, data in entry2["buffer"] if ev == "queued"]
        assert queued_events, f"Expected queued event, got: {entry2['buffer']}"
        assert queued_events[0]["position"] == 1
        assert queued_events[0]["ahead"] == 0
        assert queued_events[0]["waiting"] == 1
        assert queued_events[0]["capacity"] == 1
        assert not chat2_started.is_set(), "chat 2 should still be waiting"

        # Release chat 1 and wait for both runs to finish.
        chat1_release.set()
        deadline = time.monotonic() + 5.0
        while not (entry1["done"] and entry2["done"]) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)

        assert entry1["done"] and entry2["done"]
        assert chat2_started.is_set()

        ev_names_2 = [ev for ev, _ in entry2["buffer"]]
        assert "queued" in ev_names_2
        assert "queue_started" in ev_names_2
        assert "done" in ev_names_2
        assert ev_names_2.index("queued") < ev_names_2.index("queue_started")

        # Both worker threads received their active WorkSlot via slot_context.
        assert seen_slots["first message"] is not None
        assert seen_slots["second message"] is not None

        # Queue is clean after both finish.
        snap = wq.snapshot()
        assert snap["running"] == []
        assert snap["waiting"] == []

    asyncio.run(_run_e2e())


def test_agent_home_chat_stream_admin_and_user_cancel_while_waiting(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch
):
    """Admin cancel and user cancel emit queue_cancelled with the right `by` and never run the agent."""
    from hermes_cli import web_server as ws

    called = []
    monkeypatch.setattr(
        "gateway.session_chat.run_session_turn_sync",
        lambda **kw: (called.append(kw), ({"final_response": "should not run"}, {}))[1],
    )
    monkeypatch.setattr(ws, "_open_session_db_for_profile", lambda _profile: MagicMock())

    principal = SimpleNamespace(user_id="mia", display="Member", role="member", is_owner=False)

    async def _run():
        loop = asyncio.get_running_loop()

        # Hold the single slot on a background thread so we don't bind our asyncio task's contextvar.
        holder_ready = threading.Event()
        holder_release = threading.Event()

        def _hold():
            with wq.acquire(
                wq.WorkSpec(kind="chat", profile="default", title="blocker", ref={"type": "chat", "session_id": "s0"})
            ):
                holder_ready.set()
                holder_release.wait(timeout=10.0)

        t = threading.Thread(target=_hold, daemon=True)
        t.start()
        assert holder_ready.wait(timeout=5.0)
        try:
            def _make_entry(sid: str):
                return {
                    "session_id": sid,
                    "buffer": [],
                    "subs": [],
                    "done": False,
                    "agent": None,
                    "cancel_requested": False,
                    "queue_cancel_event": threading.Event(),
                    "profile": "default",
                    "started_at": time.time(),
                    "input_lock": threading.Lock(),
                    "inputs_closed": False,
                    "interrupt_requested": False,
                    "steer_held": [],
                    "steer_inflight": [],
                    "queued": [],
                    "next_run_id": None,
                }

            # 1) User cancel via queue_cancel_event
            entry_user = _make_entry("su")
            ws._start_chat_run("run-u", entry_user, loop, principal, "default", "su", "hi", None, None)
            deadline = time.monotonic() + 5.0
            while not any(ev == "queued" for ev, _ in entry_user["buffer"]) and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            entry_user["queue_cancel_event"].set()
            while not entry_user["done"] and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            assert entry_user["done"]
            qc_user = [data for ev, data in entry_user["buffer"] if ev == "queue_cancelled"]
            assert len(qc_user) == 1
            assert qc_user[0]["by"] == "user"

            # 2) Admin cancel via wq.cancel(...)
            entry_admin = _make_entry("sa")
            ws._start_chat_run("run-a", entry_admin, loop, principal, "default", "sa", "hi admin", None, None)
            deadline = time.monotonic() + 5.0
            while not any(ev == "queued" for ev, _ in entry_admin["buffer"]) and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            waiting = wq.snapshot()["waiting"]
            assert len(waiting) == 1
            wq.cancel(waiting[0]["id"], by_user="root")
            while not entry_admin["done"] and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            assert entry_admin["done"]
            qc_admin = [data for ev, data in entry_admin["buffer"] if ev == "queue_cancelled"]
            assert len(qc_admin) == 1
            assert qc_admin[0]["by"] == "admin"
            assert "admin cancelled" in qc_admin[0]["message"].lower()

            # Neither cancelled run ever called the agent or emitted a message event.
            assert called == []
            assert not any(ev == "message" for ev, _ in entry_user["buffer"])
            assert not any(ev == "message" for ev, _ in entry_admin["buffer"])
        finally:
            holder_release.set()
            t.join(timeout=5.0)

    asyncio.run(_run())


# ── 2. Gateway chat wiring & delayed queue notice ────────────────────────────


def test_gateway_queue_notice_and_cancel(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """Gateway sends one '#N in the queue' notice after delay, and handles admin cancel."""
    import gateway.run as gw_run
    from gateway.run import GatewayRunner

    monkeypatch.setattr(gw_run, "_WORK_QUEUE_NOTICE_DELAY_S", 0.05)

    runner = GatewayRunner.__new__(GatewayRunner)
    runner._queue_cancel_events = {}
    runner.config = SimpleNamespace(profile="default")

    sent_messages: list[str] = []
    adapter = SimpleNamespace(send=AsyncMock(side_effect=lambda _chat_id, text, **_kw: sent_messages.append(text)))
    source = SimpleNamespace(
        platform=SimpleNamespace(value="telegram"),
        user_id="tg-123",
        user_name="Mia",
        chat_id="chat-1",
        thread_id=None,
    )
    event = SimpleNamespace(text="hello from telegram", source=source, is_internal=False)

    async def _resolve_actor(_src):
        return ("mia", "member")

    monkeypatch.setattr(runner, "_resolve_work_queue_actor", _resolve_actor)
    monkeypatch.setattr(runner, "_source_adapter", lambda _src: adapter)
    monkeypatch.setattr(runner, "_thread_metadata_for_source", lambda _src: {})

    async def _run():
        holder_ready = threading.Event()
        holder_release = threading.Event()

        def _hold():
            with wq.acquire(
                wq.WorkSpec(kind="chat", profile="default", title="busy", ref={"type": "chat", "session_id": "s0"})
            ):
                holder_ready.set()
                holder_release.wait(timeout=10.0)

        t = threading.Thread(target=_hold, daemon=True)
        t.start()
        assert holder_ready.wait(timeout=5.0)
        try:
            # Start gateway acquire; wait long enough for the delayed notice to fire.
            cancel_ev = threading.Event()
            task = asyncio.create_task(
                runner._acquire_work_queue_slot(
                    event=event,
                    source=source,
                    session_key="sess-gw-1",
                    watched=True,
                    cancel_event=cancel_ev,
                )
            )
            deadline = time.monotonic() + 5.0
            while not sent_messages and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            assert len(sent_messages) == 1
            assert "#1 in the queue" in sent_messages[0]

            # Release blocker -> gateway turn is admitted!
            holder_release.set()
            t.join(timeout=5.0)
            slot, reply, cancelled = await asyncio.wait_for(task, timeout=5.0)
            assert not cancelled
            assert reply is None
            assert slot is not None
            slot.release()
            # Notice was sent only once.
            assert len(sent_messages) == 1
        finally:
            holder_release.set()
            if t.is_alive():
                t.join(timeout=5.0)

        # Now test admin cancellation while waiting.
        sent_messages.clear()
        holder_ready.clear()
        holder_release.clear()
        t2 = threading.Thread(target=_hold, daemon=True)
        t2.start()
        assert holder_ready.wait(timeout=5.0)
        try:
            cancel_ev2 = threading.Event()
            task2 = asyncio.create_task(
                runner._acquire_work_queue_slot(
                    event=event,
                    source=source,
                    session_key="sess-gw-2",
                    watched=True,
                    cancel_event=cancel_ev2,
                )
            )
            deadline = time.monotonic() + 5.0
            while not wq.snapshot()["waiting"] and time.monotonic() < deadline:
                await asyncio.sleep(0.02)
            waiting = wq.snapshot()["waiting"]
            assert len(waiting) == 1
            assert waiting[0]["role"] == "member"
            assert waiting[0]["watched"] is True
            wq.cancel(waiting[0]["id"], by_user="root")
            slot2, reply2, cancelled2 = await asyncio.wait_for(task2, timeout=5.0)
            assert slot2 is None
            assert cancelled2 is True
            assert reply2 and "admin cancelled" in reply2.lower()
        finally:
            holder_release.set()
            t2.join(timeout=5.0)

    asyncio.run(_run())


# ── 3. Kanban card worker wiring ─────────────────────────────────────────────


def test_kanban_card_queue_admin_cancel_blocks_card(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """Admin-cancelled waiting kanban card calls block_task with the required reason."""
    import contextlib

    import cli
    import hermes_cli.cli_agent_setup_mixin as setup_mixin
    import hermes_cli.kanban_db as kdb

    blocked_calls: list[tuple] = []
    monkeypatch.setattr(
        setup_mixin,
        "_kanban_card_person",
        lambda: SimpleNamespace(user_id="mia", role="member"),
    )

    @contextlib.contextmanager
    def _fake_connect():
        yield MagicMock()

    monkeypatch.setattr(kdb, "connect_closing", _fake_connect)
    monkeypatch.setattr(
        kdb,
        "block_task",
        lambda _conn, task_id, reason="", expected_run_id=None: blocked_calls.append(
            (task_id, reason, expected_run_id)
        ),
    )

    holder_ready = threading.Event()
    holder_release = threading.Event()

    def _hold():
        with wq.acquire(
            wq.WorkSpec(kind="chat", profile="default", title="busy", ref={"type": "chat", "session_id": "s0"})
        ):
            holder_ready.set()
            holder_release.wait(timeout=10.0)

    t = threading.Thread(target=_hold, daemon=True)
    t.start()
    assert holder_ready.wait(timeout=5.0)
    result_box: list[tuple] = []
    fake_task = SimpleNamespace(
        id="card-9",
        title="Fix login",
        project_id="proj-1",
        owner_user_id="mia",
        assignee="default",
    )

    def _worker():
        result_box.append(cli._acquire_kanban_work_queue_slot("card-9", fake_task))

    wt = threading.Thread(target=_worker, daemon=True)
    wt.start()
    try:
        assert _wait_until(lambda: len(wq.snapshot()["waiting"]) == 1)
        unit = wq.snapshot()["waiting"][0]
        assert unit["kind"] == "card"
        assert unit["role"] == "member"
        assert unit["watched"] is False
        assert unit["ref"] == {"type": "card", "project_id": "proj-1", "card_id": "card-9"}
        wq.cancel(unit["id"], by_user="root")
        wt.join(timeout=5.0)
        assert not wt.is_alive()
        assert result_box == [(None, 0)]
        assert blocked_calls == [
            ("card-9", "An admin cancelled this request while it was waiting.", None)
        ]
    finally:
        holder_release.set()
        t.join(timeout=5.0)


def test_kanban_card_queue_full_defers(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """QueueFull returns the kanban rate-limit/defer exit code without blocking the card."""
    import cli
    import hermes_cli.cli_agent_setup_mixin as setup_mixin
    from hermes_cli.kanban_db import KANBAN_RATE_LIMIT_EXIT_CODE

    monkeypatch.setattr(
        setup_mixin,
        "_kanban_card_person",
        lambda: SimpleNamespace(user_id="mia", role="member"),
    )
    monkeypatch.setattr(wq, "acquire", MagicMock(side_effect=wq.QueueFull("full")))

    fake_task = SimpleNamespace(id="card-10", title="Deferred", project_id="proj-1", owner_user_id="mia")
    slot, exit_code = cli._acquire_kanban_work_queue_slot("card-10", fake_task)
    assert slot is None
    assert exit_code == KANBAN_RATE_LIMIT_EXIT_CODE


# ── 4. Cron LLM-only gating & cancel handling ────────────────────────────────


def test_cron_no_agent_and_wake_gate_false_skip_queue(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """no_agent jobs and script wake-gate=false jobs never touch work_queue.acquire."""
    from cron import scheduler

    acquire_spy = MagicMock(side_effect=AssertionError("work_queue.acquire should not be called"))
    monkeypatch.setattr(wq, "acquire", acquire_spy)
    monkeypatch.setattr(scheduler, "_deliver_result", lambda *_a, **_kw: None)

    # 1) no_agent job
    monkeypatch.setattr(
        scheduler,
        "_run_job_script",
        lambda *_a, **_kw: (True, "script ok"),
    )
    res1 = scheduler.run_job(
        {"id": "job-no-agent", "name": "Ping", "script": "ping.py", "prompt": "echo hi", "no_agent": True}
    )
    assert res1[0] is True
    assert acquire_spy.call_count == 0

    # 2) script wake-gate returns wakeAgent=False
    monkeypatch.setattr(
        scheduler,
        "_run_job_script",
        lambda *_a, **_kw: (True, '{"wakeAgent": false}'),
    )
    res2 = scheduler.run_job(
        {"id": "job-gate", "name": "Check inbox", "script": "check.py", "prompt": "handle it"}
    )
    assert res2[0] is True
    assert acquire_spy.call_count == 0


def test_cron_llm_job_enters_queue_and_admin_cancel_marks_skipped(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch
):
    """LLM cron job enters the queue with kind='cron' and marks skipped on admin cancel."""
    from cron import scheduler

    holder_ready = threading.Event()
    holder_release = threading.Event()

    def _hold():
        with wq.acquire(
            wq.WorkSpec(kind="chat", profile="default", title="busy", ref={"type": "chat", "session_id": "s0"})
        ):
            holder_ready.set()
            holder_release.wait(timeout=10.0)

    t = threading.Thread(target=_hold, daemon=True)
    t.start()
    assert holder_ready.wait(timeout=5.0)

    result_box: list[tuple] = []

    def _run_cron():
        result_box.append(
            scheduler.run_job(
                {"id": "job-llm-1", "name": "Daily digest", "prompt": "Summarize today"}
            )
        )

    ct = threading.Thread(target=_run_cron, daemon=True)
    ct.start()
    try:
        assert _wait_until(lambda: len(wq.snapshot()["waiting"]) == 1)
        unit = wq.snapshot()["waiting"][0]
        assert unit["kind"] == "cron"
        assert unit["watched"] is False
        assert unit["ref"] == {"type": "cron", "job_id": "job-llm-1"}
        wq.cancel(unit["id"], by_user="root")
        ct.join(timeout=5.0)
        assert not ct.is_alive()
        ok, _doc, _final, err = result_box[0]
        assert ok is True
        assert err and err.startswith("skipped:")
    finally:
        holder_release.set()
        t.join(timeout=5.0)


# ── 5. Triage runner wiring ──────────────────────────────────────────────────


def test_triage_enters_queue_and_handles_admin_cancel(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """run_profile_triage enters queue with kind='triage' and returns cancelled ProfileTriage."""
    from hermes_cli import triage_agent

    holder_ready = threading.Event()
    holder_release = threading.Event()

    def _hold():
        with wq.acquire(
            wq.WorkSpec(kind="chat", profile="default", title="busy", ref={"type": "chat", "session_id": "s0"})
        ):
            holder_ready.set()
            holder_release.wait(timeout=10.0)

    t = threading.Thread(target=_hold, daemon=True)
    t.start()
    assert holder_ready.wait(timeout=5.0)

    result_box: list = []

    monkeypatch.setattr(triage_agent, "_resolve_owner", lambda _home, _owner: None)
    monkeypatch.setattr(triage_agent, "_owner_role", lambda _home, _owner: "owner")
    monkeypatch.setattr(
        triage_agent,
        "build_triage_prompt",
        lambda *_a, **_kw: "triage prompt",
    )

    def _run_triage():
        result_box.append(
            triage_agent.run_profile_triage(
                "email",
                {"batch_id": "b-1", "messages": [{"id": "m1", "subject": "Hello"}]},
                profile="default",
                owner_user_id="root",
            )
        )

    tt = threading.Thread(target=_run_triage, daemon=True)
    tt.start()
    try:
        assert _wait_until(lambda: len(wq.snapshot()["waiting"]) == 1)
        unit = wq.snapshot()["waiting"][0]
        assert unit["kind"] == "triage"
        assert unit["watched"] is False
        assert unit["ref"]["type"] == "triage"
        assert unit["ref"]["batch_id"]
        wq.cancel(unit["id"], by_user="root")
        tt.join(timeout=5.0)
        assert not tt.is_alive()
        assert result_box[0].error is not None
        assert result_box[0].error.startswith("cancelled:")
    finally:
        holder_release.set()
        t.join(timeout=5.0)


# ── 6. Standalone auxiliary_client.call_llm + parent slot reuse ──────────────


def test_auxiliary_call_llm_standalone_vs_nested(isolated_queue: Path, monkeypatch: pytest.MonkeyPatch):
    """Standalone call_llm acquires a system slot; nested call_llm reuses parent slot without deadlocking."""
    from agent import auxiliary_client

    seen_in_impl: list[tuple[object, list]] = []

    def _fake_impl(task, **kwargs):
        seen_in_impl.append((wq.current_slot(), wq.snapshot()["running"]))
        return "ok"

    monkeypatch.setattr(auxiliary_client, "_call_llm_impl", _fake_impl)

    # 1) Standalone call (no active slot) -> acquires a system slot, then releases it.
    res = auxiliary_client.call_llm(task="session_search", messages=[])
    assert res == "ok"
    slot_seen, running_seen = seen_in_impl[-1]
    assert slot_seen is not None
    assert len(running_seen) == 1
    assert running_seen[0]["kind"] == "system"
    assert running_seen[0]["role"] is None
    assert running_seen[0]["watched"] is False
    assert wq.snapshot()["running"] == []

    # 2) Nested inside an existing slot at capacity=1 -> reuses parent slot (no deadlock!).
    with wq.acquire(
        wq.WorkSpec(
            kind="chat",
            profile="default",
            title="parent chat",
            ref={"type": "chat", "session_id": "s-parent"},
            role="owner",
            watched=True,
        )
    ) as parent_slot:
        res2 = auxiliary_client.call_llm(task="compression", messages=[])
        assert res2 == "ok"
        slot_seen2, running_seen2 = seen_in_impl[-1]
        assert slot_seen2 is parent_slot
        assert len(running_seen2) == 1
        assert running_seen2[0]["id"] == parent_slot.id


# ── 7. Suspend/resume on human waits & thread slot propagation ───────────────


def test_clarify_wait_suspends_and_resumes_slot(isolated_queue: Path):
    """While a unit is blocked in clarify_tool, its slot is freed for another unit, then resumed."""
    from tools.clarify_tool import clarify_tool

    clarify_entered = threading.Event()
    clarify_answer = threading.Event()
    second_ran = threading.Event()

    def _callback(question, choices):
        clarify_entered.set()
        assert clarify_answer.wait(timeout=5.0)
        return "Yes, proceed"

    def _unit1():
        with wq.acquire(
            wq.WorkSpec(
                kind="chat",
                profile="default",
                title="needs clarify",
                ref={"type": "chat", "session_id": "s-clarify"},
                role="owner",
                watched=True,
            )
        ):
            out = json.loads(clarify_tool(question="Continue?", callback=_callback))
            assert out["user_response"] == "Yes, proceed"

    t1 = threading.Thread(target=_unit1, daemon=True)
    t1.start()
    assert clarify_entered.wait(timeout=5.0)

    # While unit 1 is waiting on the human, capacity=1 slot MUST be free so unit 2 runs immediately!
    with wq.acquire(
        wq.WorkSpec(
            kind="card",
            profile="default",
            title="runs during clarify",
            ref={"type": "card", "project_id": "p", "card_id": "c"},
            role="member",
        )
    ):
        second_ran.set()

    assert second_ran.is_set()
    clarify_answer.set()
    t1.join(timeout=5.0)
    assert not t1.is_alive()
    assert wq.snapshot()["running"] == []


def test_delegate_slot_context_propagates_across_threads(isolated_queue: Path):
    """Worker thread entered with slot_context sees the parent slot and does not deadlock at capacity=1."""
    from concurrent.futures import ThreadPoolExecutor

    with wq.acquire(
        wq.WorkSpec(
            kind="chat",
            profile="default",
            title="parent",
            ref={"type": "chat", "session_id": "s-del"},
            role="owner",
            watched=True,
        )
    ) as parent_slot:
        captured = []

        def _child_worker():
            with wq.slot_context(parent_slot):
                captured.append(wq.current_slot())
                # Nested acquire in child thread reuses parent slot at capacity=1.
                with wq.acquire(
                    wq.WorkSpec(kind="system", profile="default", title="nested", ref={"type": "system", "name": "x"})
                ) as child_slot:
                    assert child_slot._noop is True

        with ThreadPoolExecutor(max_workers=1) as ex:
            ex.submit(_child_worker).result(timeout=5.0)

        assert captured == [parent_slot]
