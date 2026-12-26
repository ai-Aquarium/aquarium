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


# ── 8. Review-requested hardening tests ──────────────────────────────────────


def test_kanban_card_queue_wait_keeps_claim_heartbeat_and_runtime_budget_fresh(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch
):
    """A kanban card waiting in the queue keeps claim/heartbeat fresh and does not consume max_runtime_seconds."""
    import contextlib
    import os

    import cli
    import hermes_cli.cli_agent_setup_mixin as setup_mixin
    from hermes_cli import kanban_db as kdb

    db_path = isolated_queue / "kanban.db"
    conn = kdb.connect(db_path)
    try:
        task_id = kdb.create_task(
            conn,
            title="Long queued card",
            assignee="default",
            max_runtime_seconds=2,
        )
        claimed = kdb.claim_task(conn, task_id)
        assert claimed is not None and claimed.id == task_id
        run_id = kdb._current_run_id(conn, task_id)
        assert run_id is not None

        # Simulate the claim having aged before queue wait heartbeat ticks.
        old_ts = int(time.time()) - 7200
        with kdb.write_txn(conn):
            conn.execute(
                "UPDATE tasks SET worker_pid = ?, claim_expires = ?, last_heartbeat_at = ?, started_at = ? WHERE id = ?",
                (os.getpid(), old_ts, old_ts, old_ts, task_id),
            )
            conn.execute(
                "UPDATE task_runs SET worker_pid = ?, claim_expires = ?, last_heartbeat_at = ?, started_at = ? WHERE id = ?",
                (os.getpid(), old_ts, old_ts, old_ts, run_id),
            )
    finally:
        conn.close()

    @contextlib.contextmanager
    def _connect_temp():
        c = kdb.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    monkeypatch.setattr(kdb, "connect_closing", _connect_temp)
    monkeypatch.setattr(cli, "_KANBAN_QUEUE_HEARTBEAT_INTERVAL_S", 0.05)
    monkeypatch.setattr(
        setup_mixin,
        "_kanban_card_person",
        lambda: SimpleNamespace(user_id="mia", role="member"),
    )
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run_id))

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

    slot_box: list[tuple] = []

    def _worker():
        slot_box.append(cli._acquire_kanban_work_queue_slot(task_id, claimed))

    wt = threading.Thread(target=_worker, daemon=True)
    wt.start()
    try:
        assert _wait_until(lambda: len(wq.snapshot()["waiting"]) == 1)
        # Wait for at least one queue-wait heartbeat tick to refresh the DB.
        def _refreshed() -> bool:
            c = kdb.connect(db_path)
            try:
                row = c.execute(
                    "SELECT t.last_heartbeat_at, t.claim_expires, r.started_at "
                    "FROM tasks t JOIN task_runs r ON r.id = t.current_run_id WHERE t.id = ?",
                    (task_id,),
                ).fetchone()
                now_i = int(time.time())
                return (
                    row is not None
                    and int(row["last_heartbeat_at"] or 0) >= now_i - 5
                    and int(row["claim_expires"] or 0) > now_i + 60
                    and int(row["started_at"] or 0) >= now_i - 5
                )
            finally:
                c.close()

        assert _wait_until(_refreshed, timeout=5.0), "queue wait did not refresh kanban heartbeat/claim/started_at"

        # None of the kanban liveness/timeout sweeps reclaim or kill the waiting card.
        killed: list[tuple] = []
        c = kdb.connect(db_path)
        try:
            assert kdb.release_stale_claims(c, signal_fn=lambda p, s: killed.append((p, s))) == 0
            assert kdb.detect_stale_running(c, stale_timeout_seconds=1, signal_fn=lambda p, s: killed.append((p, s))) == []
            assert kdb.enforce_max_runtime(c, signal_fn=lambda p, s: killed.append((p, s))) == []
            assert killed == []
        finally:
            c.close()

        # Release blocker -> card is admitted and releases its slot cleanly.
        holder_release.set()
        wt.join(timeout=5.0)
        assert not wt.is_alive()
        slot, exit_code = slot_box[0]
        assert exit_code is None
        assert slot is not None
        slot.release()
    finally:
        holder_release.set()
        t.join(timeout=5.0)
        wt.join(timeout=5.0)


@pytest.mark.parametrize("busy_mode", ["interrupt", "queue", "steer"])
def test_gateway_followup_during_queue_wait_preserves_messages(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch, busy_mode: str
):
    """Follow-up messages while a gateway turn waits in the queue are queued safely in interrupt/queue/steer modes."""
    import gateway.run as gw_run
    from gateway.config import Platform
    from gateway.platforms.base import MessageType
    from gateway.run import GatewayRunner, _AGENT_PENDING_SENTINEL

    runner = GatewayRunner.__new__(GatewayRunner)
    runner._busy_input_mode = busy_mode
    runner._running_agents = {"sess-1": _AGENT_PENDING_SENTINEL}
    runner._running_agents_ts = {"sess-1": time.time()}
    cancel_ev = threading.Event()
    runner._queue_cancel_events = {"sess-1": cancel_ev}
    runner._busy_ack_ts = {}
    runner._pending_queue_lock = threading.Lock()
    runner._pending_message_queues = {}
    runner._draining = False

    sent_acks: list[str] = []
    adapter = SimpleNamespace(
        _pending_messages={},
        _send_with_retry=AsyncMock(side_effect=lambda chat_id, content, **_kw: sent_acks.append(content)),
    )
    runner.adapters = {Platform.WHATSAPP: adapter}
    source = SimpleNamespace(
        platform=Platform.WHATSAPP,
        user_id="wa-1",
        chat_id="chat-wa-1",
        thread_id=None,
    )
    followup = SimpleNamespace(
        text="second message while waiting",
        source=source,
        message_type=MessageType.TEXT,
        is_internal=False,
        media_urls=[],
        media_types=[],
        message_id="msg-2",
        raw_message=None,
        get_command=lambda: None,
    )

    monkeypatch.setattr(runner, "_is_user_authorized", lambda _src: True)
    monkeypatch.setattr(runner, "_source_adapter", lambda _src: adapter)
    monkeypatch.setattr(runner, "_agent_has_active_subagents", lambda _a: False)
    monkeypatch.setattr(runner, "_session_has_compression_in_flight", lambda _k: False)
    monkeypatch.setattr(runner, "_reply_anchor_for_event", lambda _e: None)
    monkeypatch.setattr(runner, "_thread_metadata_for_source", lambda *_a, **_kw: {})
    monkeypatch.setattr(gw_run, "_load_gateway_config", lambda: {})
    monkeypatch.setenv("HERMES_GATEWAY_BUSY_ACK_ENABLED", "true")

    async def _run():
        handled = await runner._handle_active_session_busy_message(followup, "sess-1")
        assert handled is True

    asyncio.run(_run())

    # Follow-up was preserved in adapter._pending_messages (not lost), Turn 1's queue wait
    # was not cancelled, and in default interrupt mode the ack truthfully reports queued.
    assert "sess-1" in adapter._pending_messages
    assert adapter._pending_messages["sess-1"].text == "second message while waiting"
    assert not cancel_ev.is_set()
    assert sent_acks
    assert "queued" in sent_acks[0].lower()


def test_agent_home_stream_cancel_endpoint_sets_queue_cancel_and_persists_no_transcript(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch
):
    """POST /api/sessions/{sid}/chat/stream/cancel sets queue_cancel_event and leaves 0 messages in SessionDB."""
    from fastapi.testclient import TestClient

    from hermes_cli import web_server as ws
    from hermes_state import SessionDB

    db_path = isolated_queue / "state.db"
    db = SessionDB(db_path=db_path)
    db.create_session(session_id="sess-cancel-1", source="agent_home", user_id="mia")
    db.close()

    monkeypatch.setattr(ws.app.state, "auth_required", False, raising=False)
    monkeypatch.setattr(ws.app.state, "bound_host", None, raising=False)
    monkeypatch.setattr(ws, "_open_session_db_for_profile", lambda _profile: SessionDB(db_path=db_path))
    monkeypatch.setattr(ws, "_require_chat_access_by_id", lambda *_a, **_kw: None)

    principal = SimpleNamespace(user_id="mia", display="Mia", role="member", is_owner=False)

    async def _fake_principal(_req, _profile=None):
        return principal

    monkeypatch.setattr(ws, "_chat_principal", _fake_principal)

    agent_called = []
    monkeypatch.setattr(
        "gateway.session_chat.run_session_turn_sync",
        lambda **kw: (agent_called.append(kw), ({"final_response": "nope"}, {}))[1],
    )

    tc = TestClient(ws.app)
    tc.headers[ws._SESSION_HEADER_NAME] = ws._SESSION_TOKEN

    # Hold the single box slot on a background thread.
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
        async def _drive_and_cancel():
            loop = asyncio.get_running_loop()
            run_id, entry = ws._launch_chat_run(
                principal=principal,
                profile="default",
                sid="sess-cancel-1",
                user_message="please do not persist me",
                history=[],
                primary_queue=None,
            )
            try:
                deadline = time.monotonic() + 5.0
                while not any(ev == "queued" for ev, _ in entry["buffer"]) and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                assert any(ev == "queued" for ev, _ in entry["buffer"])

                # Call the real HTTP cancel endpoint in a thread so the event loop stays responsive.
                resp = await asyncio.to_thread(
                    tc.post,
                    "/api/sessions/sess-cancel-1/chat/stream/cancel",
                    json={"run_id": run_id, "profile": "default"},
                )
                assert resp.status_code == 200
                assert resp.json()["cancelled"] is True
                assert entry["queue_cancel_event"].is_set()

                while not entry["done"] and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                assert entry["done"]
                qc = [data for ev, data in entry["buffer"] if ev == "queue_cancelled"]
                assert len(qc) == 1
                assert qc[0]["by"] == "user"
            finally:
                ws._CHAT_RUNS.pop(run_id, None)

        asyncio.run(_drive_and_cancel())
    finally:
        holder_release.set()
        t.join(timeout=5.0)

    # Agent never ran and SessionDB transcript has zero user or assistant messages.
    assert agent_called == []
    check_db = SessionDB(db_path=db_path)
    try:
        assert check_db.get_messages_as_conversation("sess-cancel-1") == []
    finally:
        check_db.close()


# ── 6. Multi-resource API, member redaction, my-position & app-build waiting ─


def test_api_work_queue_member_redaction_and_my_position(
    isolated_queue: Path, monkeypatch: pytest.MonkeyPatch
):
    """GET /api/work-queue returns all resources, redacts other users for members,
    and GET /api/work-queue/my-position reports the caller's place in line."""
    from fastapi.testclient import TestClient
    from hermes_cli import web_server as ws

    # Stub user display names and caller role resolution.
    async def _fake_names(units):
        return {"owner-1": "Yan", "member-1": "Alice", "member-2": "Bob"}

    current_caller = {"uid": "owner-1", "is_admin": True}

    async def _fake_caller(_request):
        return current_caller["uid"], current_caller["is_admin"]

    monkeypatch.setattr(ws, "_work_queue_user_names", _fake_names)
    monkeypatch.setattr(ws, "_work_queue_caller", _fake_caller)

    tc = TestClient(ws.app)
    tc.headers[ws._SESSION_HEADER_NAME] = ws._SESSION_TOKEN

    holder_ready = threading.Event()
    holder_release = threading.Event()

    def _hold_build():
        with wq.acquire(
            wq.WorkSpec(
                resource="app-build",
                kind="build",
                profile="default",
                title="Build secret-crm",
                ref={"type": "build", "tool": "secret-crm"},
                user_id="owner-1",
                role="owner",
                watched=True,
            )
        ):
            holder_ready.set()
            holder_release.wait(timeout=10.0)

    t_hold = threading.Thread(target=_hold_build, daemon=True)
    t_hold.start()
    assert holder_ready.wait(timeout=5.0)

    def _wait_build():
        try:
            with wq.acquire(
                wq.WorkSpec(
                    resource="app-build",
                    kind="build",
                    profile="default",
                    title="Build alice-app",
                    ref={"type": "build", "tool": "alice-app"},
                    user_id="member-1",
                    role="member",
                    watched=True,
                )
            ):
                pass
        except wq.QueueCancelled:
            pass

    t_wait = threading.Thread(target=_wait_build, daemon=True)
    t_wait.start()

    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            by_name = {r["name"]: r for r in wq.snapshot()["resources"]}
            if len(by_name["app-build"]["waiting"]) == 1:
                break
            time.sleep(0.02)

        # 1. Owner sees everything unredacted across all resources.
        current_caller.update(uid="owner-1", is_admin=True)
        resp = tc.get("/api/work-queue")
        assert resp.status_code == 200
        body = resp.json()
        assert body["read_only"] is False
        by_name = {r["name"]: r for r in body["resources"]}
        assert set(by_name.keys()) >= {"model", "app-build", "web-capture"}
        assert by_name["app-build"]["label"] == "App builds"
        assert by_name["app-build"]["capacity"] == 1
        assert by_name["app-build"]["running"][0]["title"] == "Build secret-crm"
        assert by_name["app-build"]["running"][0]["user"] == {"id": "owner-1", "name": "Yan"}
        assert by_name["app-build"]["waiting"][0]["title"] == "Build alice-app"
        assert by_name["app-build"]["waiting"][0]["user"] == {"id": "member-1", "name": "Alice"}

        # 2. Member sees own waiting title/ref, but owner's running title/ref are null.
        current_caller.update(uid="member-1", is_admin=False)
        resp_m = tc.get("/api/work-queue")
        assert resp_m.status_code == 200
        body_m = resp_m.json()
        assert body_m["read_only"] is True
        by_name_m = {r["name"]: r for r in body_m["resources"]}
        assert by_name_m["app-build"]["running"][0]["title"] is None
        assert by_name_m["app-build"]["running"][0]["ref"] is None
        assert by_name_m["app-build"]["running"][0]["user"] == {"id": "owner-1", "name": "Yan"}
        assert by_name_m["app-build"]["running"][0]["role"] == "owner"
        assert by_name_m["app-build"]["waiting"][0]["title"] == "Build alice-app"
        assert by_name_m["app-build"]["waiting"][0]["ref"] == {"type": "build", "tool": "alice-app"}
        assert len(body_m["my_waiting"]) == 1
        assert body_m["my_waiting"][0]["position"] == 1
        assert body_m["my_waiting"][0]["resource"] == "app-build"

        # 3. /api/work-queue/my-position returns Alice's place in line.
        pos_resp = tc.get("/api/work-queue/my-position?resource=app-build")
        assert pos_resp.status_code == 200
        pos_body = pos_resp.json()
        assert len(pos_body["waiting"]) == 1
        assert pos_body["waiting"][0]["position"] == 1
        assert pos_body["waiting"][0]["resource_label"] == "App builds"
        assert pos_body["waiting"][0]["title"] == "Build alice-app"

        # 4. Viewer who has no items sees everyone's title/ref redacted to null.
        current_caller.update(uid="member-2", is_admin=False)
        resp_v = tc.get("/api/work-queue")
        assert resp_v.status_code == 200
        by_name_v = {r["name"]: r for r in resp_v.json()["resources"]}
        assert by_name_v["app-build"]["running"][0]["title"] is None
        assert by_name_v["app-build"]["waiting"][0]["title"] is None
        assert tc.get("/api/work-queue/my-position").json()["waiting"] == []
    finally:
        for res in wq.snapshot()["resources"]:
            for u in res["waiting"]:
                try:
                    wq.cancel(u["id"], by_user="test")
                except Exception:
                    pass
        holder_release.set()
        t_hold.join(timeout=5.0)
        t_wait.join(timeout=5.0)


def test_app_runtime_build_waits_on_app_build_slot_instead_of_refusing(
    isolated_queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """AppRuntime.build() queues on resource='app-build', reports position via on_wait,
    and completes once the active build finishes instead of refusing."""
    from hermes_cli import app_runtime as ar

    repo_dir = tmp_path / "demo-app"
    repo_dir.mkdir()
    (repo_dir / "package.json").write_text('{"name":"demo-app"}')

    fake_tool = SimpleNamespace(
        id="tool-1",
        slug="demo-app",
        name="demo-app",
        hosting="local",
        owner_user_id="member-1",
        repo_path=str(repo_dir),
    )
    fake_store = SimpleNamespace(
        initialize=AsyncMock(),
        set_tool_build=AsyncMock(),
        set_runtime=AsyncMock(),
        record_deployment=AsyncMock(return_value={"id": "dep-1"}),
    )
    fake_registry = SimpleNamespace(
        mode="dev",
        get_for_principal=AsyncMock(return_value=fake_tool),
        store=SimpleNamespace(),
    )
    helper_calls: list[tuple[str, dict]] = []
    fake_helper = SimpleNamespace(
        call=lambda verb, **spec: (helper_calls.append((verb, spec)), {"port": 18080, "output": "ok"})[1],
        db=lambda verb, slug, mode, **kw: {"applied": []},
    )

    runtime = ar.AppRuntime(helper=fake_helper, tools_root=tmp_path)
    monkeypatch.setattr(ar, "_git", lambda _repo, *args: "abcdef1234567890" if args[0] == "rev-parse" else "")
    monkeypatch.setattr(ar, "admit", AsyncMock())
    monkeypatch.setattr(ar, "unit_limits", AsyncMock(return_value={}))
    monkeypatch.setattr(ar.AppRuntime, "_store_for", staticmethod(lambda _reg: fake_store))
    monkeypatch.setattr(runtime, "repo_for", lambda _tool: repo_dir)
    monkeypatch.setattr(runtime, "migrations", lambda _repo, _sha: [])
    monkeypatch.setattr(runtime, "publish_source", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime, "_record", AsyncMock())
    monkeypatch.setattr(runtime, "_maybe_raise_review_notification", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime, "_maybe_deliver_to_project", AsyncMock(return_value=None))

    principal = SimpleNamespace(user_id="member-1", role="member", is_owner=False, display_name="Alice")

    holder_ready = threading.Event()
    holder_release = threading.Event()

    def _hold_existing_build():
        with wq.acquire(
            wq.WorkSpec(
                resource="app-build",
                kind="build",
                profile="default",
                title="Build other-app",
                ref={"type": "build", "tool": "other-app"},
                user_id="owner-1",
                role="owner",
                watched=True,
            )
        ):
            holder_ready.set()
            holder_release.wait(timeout=10.0)

    t_hold = threading.Thread(target=_hold_existing_build, daemon=True)
    t_hold.start()
    assert holder_ready.wait(timeout=5.0)

    wait_events: list[wq.QueuePosition] = []

    async def _run_build():
        def _on_wait(pos: wq.QueuePosition) -> None:
            wait_events.append(pos)
            # Release the active build once we've observed our queued position.
            holder_release.set()

        return await runtime.build(fake_registry, principal, "demo-app", on_wait=_on_wait)

    try:
        result = asyncio.run(_run_build())
    finally:
        holder_release.set()
        t_hold.join(timeout=5.0)

    assert len(wait_events) >= 1
    assert wait_events[0].resource == "app-build"
    assert wait_events[0].position == 1
    assert result["queue_waited"] is True
    assert result["queue_wait_positions"][0]["resource"] == "app-build"
    assert result["queue_wait_positions"][0]["position"] == 1
    assert result["release_sha"] == "abcdef1234567890"
    assert any(v == "build" for v, _ in helper_calls)


def test_app_runtime_build_and_promote_wait_for_external_build_lock(
    isolated_queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """If an external holder still owns build.lock after the app-build slot is acquired,
    build() and promote_local() wait and retry while holding the queue slot instead of failing."""
    from hermes_cli import app_runtime as ar

    repo_dir = tmp_path / "demo-app"
    repo_dir.mkdir()
    monkeypatch.setattr(ar, "BUILD_LOCK_POLL_S", 0.01)

    build_attempts = {"count": 0}

    def _helper_call(verb: str, **spec):
        if verb == "build":
            build_attempts["count"] += 1
            if build_attempts["count"] <= 2:
                raise ar.HelperError(
                    "aquarium-app-helper build failed: another build or live-edit session is running (one slot box-wide)"
                )
            # While waiting/retrying, our app-build slot must still be active in the queue.
            snap = wq.snapshot()
            by_name = {r["name"]: r for r in snap["resources"]}
            assert by_name["app-build"]["counts"]["running"] == 1
        return {"port": 18080, "output": "ok"}

    fake_helper = SimpleNamespace(
        call=_helper_call,
        db=lambda verb, slug, mode, **kw: {"applied": [], "database": f"lapp_{slug}_{mode}"},
    )
    fake_tool = SimpleNamespace(
        id="tool-1",
        slug="demo-app",
        name="demo-app",
        hosting="local",
        owner_user_id="member-1",
        repo_path=str(repo_dir),
    )
    fake_store = SimpleNamespace(
        initialize=AsyncMock(),
        set_tool_build=AsyncMock(),
        set_runtime=AsyncMock(),
        record_deployment=AsyncMock(return_value={"id": "dep-1"}),
    )
    fake_registry = SimpleNamespace(
        mode="dev",
        get_for_principal=AsyncMock(return_value=fake_tool),
        store=SimpleNamespace(),
    )

    runtime = ar.AppRuntime(helper=fake_helper, tools_root=tmp_path)
    monkeypatch.setattr(ar, "_git", lambda _repo, *args: "abcdef1234567890" if args[0] == "rev-parse" else "")
    monkeypatch.setattr(ar, "admit", AsyncMock())
    monkeypatch.setattr(ar, "unit_limits", AsyncMock(return_value={}))
    monkeypatch.setattr(ar.AppRuntime, "_store_for", staticmethod(lambda _reg: fake_store))
    monkeypatch.setattr(runtime, "repo_for", lambda _tool: repo_dir)
    monkeypatch.setattr(runtime, "migrations", lambda _repo, _sha: [])
    monkeypatch.setattr(runtime, "publish_source", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime, "_record", AsyncMock())
    monkeypatch.setattr(runtime, "_maybe_raise_review_notification", AsyncMock(return_value=None))
    monkeypatch.setattr(runtime, "_maybe_deliver_to_project", AsyncMock(return_value=None))

    principal = SimpleNamespace(user_id="member-1", role="member", is_owner=False, display_name="Alice")
    result = asyncio.run(runtime.build(fake_registry, principal, "demo-app"))
    assert build_attempts["count"] == 3
    assert result["release_sha"] == "abcdef1234567890"

    # Now verify promote_local() also retries on build.lock contention while holding app-build.
    build_attempts["count"] = 0
    monkeypatch.setattr(runtime, "allocate", lambda slug, mode: (18081, "la-demo-app-prod"))
    monkeypatch.setattr(ar.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=""))
    plan = runtime.promote_local(
        fake_tool,
        approval_ref="apr_test",
        has_prod_db=True,
        principal=principal,
    )
    assert build_attempts["count"] == 3
    assert plan.release_sha == "abcdef1234567890"


def test_promote_local_computes_tag_inside_slot_and_honors_cancel(
    isolated_queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Queued promotions pick their vN tag inside the app-build slot (no duplicate tags),
    and setting cancel_event aborts a waiting promotion before deploying."""
    from hermes_cli import app_runtime as ar

    repo_dir = tmp_path / "tag-app"
    repo_dir.mkdir()
    created_tags: list[str] = []

    def _fake_git(_repo, *args):
        if args[0] == "rev-parse":
            return "1111111111111111"
        if args[0] == "tag" and "--list" in args:
            return "\n".join(created_tags)
        if args[0] == "tag":
            assert args[1] not in created_tags, f"duplicate tag {args[1]}"
            created_tags.append(args[1])
            return ""
        return ""

    fake_helper = SimpleNamespace(
        call=lambda verb, **spec: {"port": 18082, "output": "ok"},
        db=lambda verb, slug, mode, **kw: {"applied": [], "database": f"lapp_{slug}_{mode}"},
    )
    fake_tool = SimpleNamespace(
        id="tool-tag",
        slug="tag-app",
        name="tag-app",
        hosting="local",
        owner_user_id="owner-1",
        repo_path=str(repo_dir),
    )
    runtime = ar.AppRuntime(helper=fake_helper, tools_root=tmp_path)
    monkeypatch.setattr(ar, "_git", _fake_git)
    monkeypatch.setattr(runtime, "repo_for", lambda _tool: repo_dir)
    monkeypatch.setattr(runtime, "migrations", lambda _repo, _sha: [])
    monkeypatch.setattr(runtime, "allocate", lambda slug, mode: (18082, "la-tag-app-prod"))
    monkeypatch.setattr(ar.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=""))

    principal = SimpleNamespace(user_id="owner-1", role="owner", is_owner=True, display_name="Yan")

    # Hold the app-build slot so the waiting promotion queues first.
    holder = wq.acquire(
        wq.WorkSpec(
            resource="app-build",
            kind="build",
            profile="default",
            title="Promote tag-app (first)",
            ref={"type": "build", "tool": "tag-app"},
            user_id="owner-1",
            role="owner",
            watched=True,
        )
    )
    waited = threading.Event()
    result_box: dict = {}

    def _run_second():
        result_box["plan"] = runtime.promote_local(
            fake_tool,
            approval_ref="apr_2",
            has_prod_db=True,
            principal=principal,
            on_wait=lambda _pos: waited.set(),
        )

    t = threading.Thread(target=_run_second)
    t.start()
    try:
        assert waited.wait(timeout=5.0)
        # First promotion tags v1 before releasing the slot.
        created_tags.append("v1")
    finally:
        holder.release()
    t.join(timeout=5.0)
    assert result_box["plan"].tag == "v2"
    assert created_tags == ["v1", "v2"]

    # Now verify cancel_event aborts a queued promotion without deploying.
    deployed = {"called": False}
    runtime.helper = SimpleNamespace(
        call=lambda verb, **spec: deployed.__setitem__("called", True) or {},
        db=lambda verb, slug, mode, **kw: {"applied": []},
    )
    holder2 = wq.acquire(
        wq.WorkSpec(
            resource="app-build",
            kind="build",
            profile="default",
            title="Blocker",
            ref={"type": "build"},
            user_id="owner-1",
            role="owner",
            watched=True,
        )
    )
    cancel_ev = threading.Event()
    waited2 = threading.Event()
    err_box: dict = {}

    def _run_cancelled():
        try:
            runtime.promote_local(
                fake_tool,
                approval_ref="apr_cancel",
                has_prod_db=True,
                principal=principal,
                on_wait=lambda _pos: waited2.set(),
                cancel_event=cancel_ev,
            )
        except BaseException as exc:  # noqa: BLE001
            err_box["exc"] = exc

    t2 = threading.Thread(target=_run_cancelled)
    t2.start()
    try:
        assert waited2.wait(timeout=5.0)
        cancel_ev.set()
        t2.join(timeout=5.0)
    finally:
        holder2.release()
    assert isinstance(err_box.get("exc"), wq.QueueCancelled)
    assert deployed["called"] is False


def test_work_queue_caller_allows_profile_only_member_readonly(monkeypatch: pytest.MonkeyPatch):
    """A signed-in member enrolled only in a non-serving profile (409 from _comms_resolve_principal)
    still gets a redacted read-only queue view keyed by their session subject."""
    from fastapi import HTTPException
    from hermes_cli import web_server as ws

    monkeypatch.setattr(ws, "_comms_session_subject", lambda _req: "profile-only-member")

    async def _raise_409(_req):
        raise HTTPException(status_code=409, detail="not enrolled in serving profile")

    monkeypatch.setattr(ws, "_comms_resolve_principal", _raise_409)
    uid, is_admin = asyncio.run(ws._work_queue_caller(SimpleNamespace()))
    assert uid == "profile-only-member"
    assert is_admin is False




