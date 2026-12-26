"""Tests for hermes_cli.work_queue (core, aging, limits, cleanup, multi-process)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List

import pytest
import yaml

from hermes_cli import work_queue as wq
from hermes_cli.config import DEFAULT_CONFIG


@pytest.fixture
def box_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated box root via HERMES_HOME."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    with wq._CONFIG_CACHE_LOCK:
        wq._CONFIG_CACHE.clear()
    with wq._INITIALIZED_DBS_LOCK:
        wq._INITIALIZED_DBS.clear()
    return tmp_path


def _write_box_config(box_home: Path, work_queue_cfg: dict, extra: dict | None = None) -> None:
    data = dict(extra or {})
    data["work_queue"] = work_queue_cfg
    (box_home / "config.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    with wq._CONFIG_CACHE_LOCK:
        wq._CONFIG_CACHE.clear()


def _spec(
    *,
    kind: str = "chat",
    profile: str = "default",
    title: str = "test unit",
    user_id: str | None = "u1",
    role: str | None = "member",
    watched: bool = False,
    priority: int | None = None,
    ref: dict | None = None,
    resource: str = wq.DEFAULT_RESOURCE,
) -> wq.WorkSpec:
    return wq.WorkSpec(
        kind=kind,
        profile=profile,
        title=title,
        ref=ref or {"type": kind, "session_id": "s1"},
        user_id=user_id,
        role=role,
        watched=watched,
        priority=priority,
        resource=resource,
    )


def test_default_config_and_priority_helpers(box_home: Path) -> None:
    assert DEFAULT_CONFIG["work_queue"] == {
        "enabled": True,
        "max_running": 4,
        "aging_minutes": 5,
        "role_priority": {"owner": 1, "admin": 2, "member": 3, "viewer": 4},
        "system_priority": 5,
        "resources": {
            "app-build": {"max_running": 1},
            "web-capture": {"max_running": 1},
        },
    }
    assert wq.enabled() is True
    assert wq.priority_for("owner") == 1
    assert wq.priority_for("admin") == 2
    assert wq.priority_for("member") == 3
    assert wq.priority_for("viewer") == 4
    assert wq.priority_for(None) == 5
    assert wq.priority_for("unknown") == 5

    custom = {"work_queue": {"enabled": False, "role_priority": {"member": 2}, "system_priority": 4}}
    assert wq.enabled(custom) is False
    assert wq.priority_for("member", custom) == 2
    assert wq.priority_for(None, custom) == 4


def test_disabled_queue_returns_noop_without_creating_db(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": False})
    with wq.acquire(_spec()) as slot:
        assert slot._noop is True
        assert wq.current_slot() is None
    assert not wq.queue_db_path().exists()


def test_acquire_release_and_nested_slot_reuse(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    assert wq.current_slot() is None

    with wq.acquire(_spec(title="outer", role="owner")) as outer:
        assert wq.current_slot() is outer
        snap = wq.snapshot()
        assert snap["counts"]["running"] == 1
        assert snap["running"][0]["id"] == outer.id

        # Nested acquire must reuse parent's slot without deadlocking (capacity == 1).
        with wq.acquire(_spec(title="inner", kind="system", user_id=None, role=None)) as inner:
            assert inner._noop is True
            assert inner.id == outer.id
            assert wq.current_slot() is outer
            assert wq.snapshot()["counts"]["running"] == 1

        # Releasing inner must not release outer.
        assert wq.current_slot() is outer
        assert wq.snapshot()["counts"]["running"] == 1

        # slot_context carries the slot into another thread so it also reuses without deadlock.
        thread_result: list[str] = []

        def _worker() -> None:
            with wq.slot_context(outer):
                assert wq.current_slot() is outer
                with wq.acquire(_spec(title="thread-child")) as child:
                    assert child._noop is True
                    thread_result.append(child.id)

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=5)
        assert thread_result == [outer.id]

    assert wq.current_slot() is None
    # Idempotent release
    outer.release()
    assert wq.snapshot()["counts"]["running"] == 0


def test_on_wait_and_caller_cancel_event(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    holder = wq.acquire(_spec(title="holder", role="owner"))
    positions: List[wq.QueuePosition] = []
    cancel_ev = threading.Event()
    got_cancel: List[wq.QueueCancelled] = []

    def _waiter() -> None:
        try:
            wq.acquire(
                _spec(title="waiter", role="member"),
                on_wait=positions.append,
                cancel_event=cancel_ev,
            )
        except wq.QueueCancelled as exc:
            got_cancel.append(exc)

    try:
        t = threading.Thread(target=_waiter)
        t.start()
        deadline = time.monotonic() + 5.0
        while not positions and time.monotonic() < deadline:
            time.sleep(0.02)
        assert positions
        assert positions[0].position == 1
        assert positions[0].ahead == 0
        assert positions[0].running == 1
        assert positions[0].capacity == 1

        cancel_ev.set()
        t.join(timeout=5.0)
        assert not t.is_alive()
        assert len(got_cancel) == 1
        assert got_cancel[0].by_user is None
        assert wq.snapshot()["counts"]["waiting"] == 0
    finally:
        holder.release()


def test_admin_cancel_and_set_priority_and_errors(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    holder = wq.acquire(_spec(title="holder", role="owner"))
    got_cancel: List[wq.QueueCancelled] = []
    started_order: List[str] = []

    def _run_waiter(name: str, role: str) -> None:
        try:
            with wq.acquire(_spec(title=name, role=role)):
                started_order.append(name)
        except wq.QueueCancelled as exc:
            got_cancel.append(exc)

    try:
        t_cancel = threading.Thread(target=_run_waiter, args=("to-cancel", "viewer"))
        t_boost = threading.Thread(target=_run_waiter, args=("to-boost", "viewer"))
        t_member = threading.Thread(target=_run_waiter, args=("member-job", "member"))
        t_cancel.start()
        t_boost.start()
        t_member.start()

        deadline = time.monotonic() + 5.0
        while len(wq.snapshot()["waiting"]) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        snap = wq.snapshot()
        assert len(snap["waiting"]) == 3
        by_title = {u["title"]: u for u in snap["waiting"]}

        # Running unit cannot be cancelled or reprioritized -> NotWaiting
        with pytest.raises(wq.NotWaiting):
            wq.set_priority(holder.id, 1, "admin-1")
        with pytest.raises(wq.NotWaiting):
            wq.cancel(holder.id, "admin-1")
        with pytest.raises(KeyError):
            wq.set_priority("does-not-exist", 1, "admin-1")
        with pytest.raises(KeyError):
            wq.cancel("does-not-exist", "admin-1")

        # Cancel one waiting unit
        cancelled = wq.cancel(by_title["to-cancel"]["id"], "admin-1")
        assert cancelled["state"] == "cancelled"
        assert cancelled["cancelled_by"] == "admin-1"
        t_cancel.join(timeout=5.0)
        assert len(got_cancel) == 1
        assert got_cancel[0].by_user == "admin-1"

        # Boost viewer unit to priority 1 so it beats member (priority 3)
        boosted = wq.set_priority(by_title["to-boost"]["id"], 1, "admin-2")
        assert boosted["priority"] == 1
        assert boosted["priority_set_by"] == "admin-2"
        assert boosted["position"] == 1

        holder.release()
        t_boost.join(timeout=5.0)
        t_member.join(timeout=5.0)
        assert started_order == ["to-boost", "member-job"]
    finally:
        holder.release()


def test_aging_raises_effective_priority(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1, "aging_minutes": 5})
    holder = wq.acquire(_spec(title="holder", role="owner"))
    try:
        db = wq.queue_db_path()
        now = time.time()
        pid = os.getpid()
        pid_start = wq._process_start_time(pid)
        conn = sqlite3.connect(str(db))
        # Insert an old viewer unit (priority 4, waited 11 min -> aged 2 -> effective 2)
        # and a fresh member unit (priority 3, waited 0 min -> effective 3)
        # and an old owner unit (priority 1, waited 20 min -> effective 1, aged 0).
        conn.execute(
            "INSERT INTO work_units "
            "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
            " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
            " resume_boost, cancelled_by) VALUES "
            "('u-viewer', 'waiting', 'card', 0, 'default', 'v1', 'viewer', 4, NULL, 'old viewer', '{}', ?, NULL, NULL, ?, ?, ?, 0, NULL), "
            "('u-member', 'waiting', 'chat', 1, 'default', 'm1', 'member', 3, NULL, 'fresh member', '{}', ?, NULL, NULL, ?, ?, ?, 0, NULL), "
            "('u-owner', 'waiting', 'chat', 0, 'default', 'o1', 'owner', 1, NULL, 'old owner', '{}', ?, NULL, NULL, ?, ?, ?, 0, NULL)",
            (now - 660, pid, pid_start, now, now - 5, pid, pid_start, now, now - 1200, pid, pid_start, now),
        )
        conn.commit()
        conn.close()

        snap = wq.snapshot()
        ids = [u["id"] for u in snap["waiting"]]
        assert ids == ["u-owner", "u-viewer", "u-member"]
        by_id = {u["id"]: u for u in snap["waiting"]}
        assert by_id["u-owner"]["effective_priority"] == 1
        assert by_id["u-owner"]["aged_levels"] == 0
        assert by_id["u-viewer"]["priority"] == 4
        assert by_id["u-viewer"]["effective_priority"] == 2
        assert by_id["u-viewer"]["aged_levels"] == 2
        assert by_id["u-member"]["effective_priority"] == 3
        assert by_id["u-member"]["aged_levels"] == 0
    finally:
        holder.release()


def test_max_waiting_limit_raises_queue_full(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    holder = wq.acquire(_spec(title="holder", role="owner"))
    try:
        db = wq.queue_db_path()
        now = time.time()
        pid = os.getpid()
        pid_start = wq._process_start_time(pid)
        conn = sqlite3.connect(str(db))
        conn.executemany(
            "INSERT INTO work_units "
            "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
            " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
            " resume_boost, cancelled_by) VALUES "
            "(?, 'waiting', 'system', 0, 'default', NULL, NULL, 5, NULL, 'fill', '{}', ?, NULL, NULL, ?, ?, ?, 0, NULL)",
            [(f"w-{i}", now - (200 - i), pid, pid_start, now) for i in range(wq.MAX_WAITING)],
        )
        conn.commit()
        conn.close()

        with wq.slot_context(None):
            with pytest.raises(wq.QueueFull):
                wq.acquire(_spec(title="overflow", role="owner"))
    finally:
        holder.release()


def test_dead_process_and_stale_heartbeat_cleanup(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    # Initialize DB via a quick acquire/release.
    with wq.acquire(_spec(title="init")):
        pass

    db = wq.queue_db_path()
    now = time.time()
    pid = os.getpid()
    pid_start = wq._process_start_time(pid)

    # 1. Dead PID frees slot immediately.
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO work_units "
        "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
        " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
        " resume_boost, cancelled_by) VALUES "
        "('dead-pid', 'running', 'card', 0, 'default', NULL, NULL, 5, NULL, 'dead', '{}', ?, ?, NULL, 99999999, 1.0, ?, 0, NULL)",
        (now - 10, now - 10, now),
    )
    conn.commit()
    conn.close()

    with wq.acquire(_spec(title="after-dead")) as slot:
        snap = wq.snapshot()
        assert [u["id"] for u in snap["running"]] == [slot.id]

    # 2. Stale heartbeat (> 2 min) on an alive PID also frees slot.
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO work_units "
        "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
        " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
        " resume_boost, cancelled_by) VALUES "
        "('stale-hb', 'running', 'card', 0, 'default', NULL, NULL, 5, NULL, 'stale', '{}', ?, ?, NULL, ?, ?, ?, 0, NULL)",
        (now - 300, now - 300, pid, pid_start, now - 180),
    )
    conn.commit()
    conn.close()

    with wq.acquire(_spec(title="after-stale")) as slot:
        snap = wq.snapshot()
        assert [u["id"] for u in snap["running"]] == [slot.id]

    # 3. Recycled PID (mismatched pid_start) frees slot when start time is observable.
    if pid_start is not None:
        conn = sqlite3.connect(str(db))
        conn.execute(
            "INSERT INTO work_units "
            "(id, state, kind, watched, profile, user_id, role, priority, priority_set_by, "
            " title, ref, enqueued_at, started_at, ended_at, pid, pid_start, heartbeat_at, "
            " resume_boost, cancelled_by) VALUES "
            "('recycled-pid', 'running', 'card', 0, 'default', NULL, NULL, 5, NULL, 'recycled', '{}', ?, ?, NULL, ?, ?, ?, 0, NULL)",
            (now - 10, now - 10, pid, pid_start - 99999.0, now),
        )
        conn.commit()
        conn.close()

        with wq.acquire(_spec(title="after-recycled")) as slot:
            snap = wq.snapshot()
            assert [u["id"] for u in snap["running"]] == [slot.id]


def test_suspend_and_resume_reenters_at_head_of_level(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 1})
    slot_a = wq.acquire(_spec(title="turn-A", role="member", watched=True))
    order: List[str] = []
    b_acquired = threading.Event()
    b_release = threading.Event()

    def _run_b() -> None:
        with wq.acquire(_spec(title="turn-B", role="member", watched=True)):
            order.append("B")
            b_acquired.set()
            b_release.wait(timeout=5.0)

    def _run_c() -> None:
        with wq.acquire(_spec(title="turn-C", role="member", watched=True)):
            order.append("C")

    t_b = threading.Thread(target=_run_b)
    t_b.start()
    time.sleep(0.1)

    # Suspending A frees the slot so B immediately starts.
    slot_a.suspend()
    assert b_acquired.wait(timeout=5.0)

    # Enqueue C at the same priority level while B is running.
    t_c = threading.Thread(target=_run_c)
    t_c.start()
    deadline = time.monotonic() + 5.0
    while len(wq.snapshot()["waiting"]) < 1 and time.monotonic() < deadline:
        time.sleep(0.02)

    # Resume A while B is still running -> A should go to the head of member level (ahead of C).
    def _resume_a() -> None:
        slot_a.resume()
        order.append("A-resumed")
        slot_a.release()

    t_a = threading.Thread(target=_resume_a)
    t_a.start()
    deadline = time.monotonic() + 5.0
    while len(wq.snapshot()["waiting"]) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)

    waiting_titles = [u["title"] for u in wq.snapshot()["waiting"]]
    assert waiting_titles == ["turn-A", "turn-C"]

    b_release.set()
    t_b.join(timeout=5.0)
    t_a.join(timeout=5.0)
    t_c.join(timeout=5.0)
    assert order == ["B", "A-resumed", "C"]


def test_acquire_async_and_update_settings_wakes_waiter(box_home: Path) -> None:
    _write_box_config(
        box_home,
        {"enabled": True, "max_running": 1},
        extra={"model": {"default": "test-model"}},
    )

    async def _run() -> None:
        holder = await wq.acquire_async(_spec(title="async-holder", role="owner"))
        assert wq.current_slot() is holder

        waited: List[wq.QueuePosition] = []

        async def _waiter() -> str:
            # New task copies context; clear current_slot so it competes for a real slot.
            with wq.slot_context(None):
                async_slot = await wq.acquire_async(
                    _spec(title="async-waiter", role="member"),
                    on_wait=waited.append,
                )
                try:
                    assert wq.current_slot() is async_slot
                    return async_slot.id
                finally:
                    async_slot.release()

        task = asyncio.create_task(_waiter())
        deadline = time.monotonic() + 5.0
        while not waited and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert waited and waited[0].position == 1

        # Increasing capacity from 1 -> 2 via update_settings wakes the waiter immediately
        # even while holder is still running!
        updated = wq.update_settings(max_running=2, by_user="owner-1")
        assert updated["capacity"] == 2
        waiter_id = await asyncio.wait_for(task, timeout=5.0)
        assert waiter_id
        holder.release()

        # Other keys in box-root config.yaml are preserved.
        raw = yaml.safe_load((box_home / "config.yaml").read_text(encoding="utf-8"))
        assert raw["model"]["default"] == "test-model"
        assert raw["work_queue"]["max_running"] == 2

    asyncio.run(_run())


def test_multiprocess_priority_ordering_and_capacity(box_home: Path) -> None:
    """Real OS processes compete for slots across processes.

    Asserts:
    1. Strict priority start order (owner -> admin -> member watched -> member bg -> viewer -> system).
    2. Running count never exceeds capacity (tested at max_running=1 for deterministic
       order and max_running=2 for concurrent capacity enforcement).
    """
    repo_root = Path(__file__).resolve().parents[2]
    worker_script = box_home / "_wq_worker.py"
    worker_script.write_text(
        """
import json, os, sys, time
from pathlib import Path
from hermes_cli import work_queue as wq

label, role, watched_s, hold_s, log_path = sys.argv[1:6]
spec = wq.WorkSpec(
    kind="chat" if watched_s == "1" else "card",
    profile="default",
    title=label,
    ref={"type": "card", "card_id": label},
    user_id=None if role == "none" else f"user-{label}",
    role=None if role == "none" else role,
    watched=(watched_s == "1"),
)
with wq.acquire(spec) as slot:
    t_start = time.time()
    snap = wq.snapshot()
    running_now = snap["counts"]["running"]
    time.sleep(float(hold_s))
    t_end = time.time()
with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "label": label,
        "pid": os.getpid(),
        "start": t_start,
        "end": t_end,
        "running_now": running_now,
    }) + "\\n")
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["HERMES_HOME"] = str(box_home)
    env["PYTHONPATH"] = str(repo_root) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )

    # Part 1: max_running=1 -> deterministic strict start order across 6 OS processes.
    _write_box_config(box_home, {"enabled": True, "max_running": 1, "aging_minutes": 60})
    log1 = box_home / "run1.jsonl"
    holder = wq.acquire(_spec(title="parent-holder", role="owner"))

    # Deliberately spawn in reverse priority order!
    jobs = [
        ("system-5", "none", "0"),
        ("viewer-4", "viewer", "0"),
        ("member-bg-3", "member", "0"),
        ("member-watched-3", "member", "1"),
        ("admin-2", "admin", "0"),
        ("owner-1", "owner", "0"),
    ]
    procs: List[subprocess.Popen] = []
    try:
        for label, role, watched_s in jobs:
            procs.append(
                subprocess.Popen(
                    [sys.executable, str(worker_script), label, role, watched_s, "0.08", str(log1)],
                    env=env,
                )
            )
        # Wait until all 6 child processes are queued in SQLite before releasing holder.
        deadline = time.monotonic() + 15.0
        while len(wq.snapshot()["waiting"]) < len(jobs) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(wq.snapshot()["waiting"]) == len(jobs)

        holder.release()
        for p in procs:
            assert p.wait(timeout=20.0) == 0
    finally:
        holder.release()
        for p in procs:
            if p.poll() is None:
                p.kill()

    records1 = [json.loads(line) for line in log1.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(records1) == len(jobs)
    records1.sort(key=lambda r: r["start"])
    assert [r["label"] for r in records1] == [
        "owner-1",
        "admin-2",
        "member-watched-3",
        "member-bg-3",
        "viewer-4",
        "system-5",
    ]
    assert all(r["running_now"] <= 1 for r in records1)
    # No overlapping intervals when capacity == 1.
    for prev, nxt in zip(records1, records1[1:]):
        assert prev["end"] <= nxt["start"] + 0.01

    # Part 2: max_running=2 -> 6 OS processes compete; running never exceeds 2.
    _write_box_config(box_home, {"enabled": True, "max_running": 2, "aging_minutes": 60})
    log2 = box_home / "run2.jsonl"
    procs2: List[subprocess.Popen] = []
    try:
        for i, (label, role, watched_s) in enumerate(jobs):
            procs2.append(
                subprocess.Popen(
                    [sys.executable, str(worker_script), f"{label}-{i}", role, watched_s, "0.15", str(log2)],
                    env=env,
                )
            )
        for p in procs2:
            assert p.wait(timeout=20.0) == 0
    finally:
        for p in procs2:
            if p.poll() is None:
                p.kill()

    records2 = [json.loads(line) for line in log2.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(records2) == len(jobs)
    assert all(r["running_now"] <= 2 for r in records2)
    # Sweep-line check on recorded intervals: at no point did > 2 processes overlap.
    events = []
    for r in records2:
        events.append((r["start"], 1))
        events.append((r["end"], -1))
    events.sort(key=lambda e: (e[0], e[1]))
    active = 0
    peak = 0
    for _, delta in events:
        active += delta
        peak = max(peak, active)
    assert peak <= 2

    final_snap = wq.snapshot()
    assert final_snap["counts"]["running"] == 0
    assert final_snap["counts"]["waiting"] == 0


def test_per_resource_admission_and_nested_cross_resource(box_home: Path) -> None:
    _write_box_config(
        box_home,
        {
            "enabled": True,
            "max_running": 1,
            "resources": {
                "app-build": {"max_running": 1},
                "web-capture": {"max_running": 1},
            },
        },
    )
    assert wq.resource_capacity("model") == 1
    assert wq.resource_capacity("app-build") == 1
    assert wq.resource_capacity("web-capture") == 1

    # Filling model (1/1) must NOT block web-capture or app-build, and acquiring
    # web-capture while holding a model slot acquires a real web-capture slot.
    with wq.acquire(_spec(title="model-turn", resource="model")) as m_slot:
        assert m_slot.resource == "model"
        with wq.acquire(
            _spec(kind="capture", title="capture-1", resource="web-capture")
        ) as cap_slot:
            assert cap_slot._noop is False
            assert cap_slot.resource == "web-capture"
            assert wq.current_slot("model") is m_slot
            assert wq.current_slot("web-capture") is cap_slot

            # A second web-capture from another context must wait in web-capture's queue.
            positions: List[wq.QueuePosition] = []
            cancel_ev = threading.Event()
            got_cancel: List[wq.QueueCancelled] = []

            def _second_capture() -> None:
                try:
                    wq.acquire(
                        _spec(kind="capture", title="capture-2", resource="web-capture"),
                        on_wait=positions.append,
                        cancel_event=cancel_ev,
                    )
                except wq.QueueCancelled as exc:
                    got_cancel.append(exc)

            t = threading.Thread(target=_second_capture)
            t.start()
            deadline = time.monotonic() + 5.0
            while not positions and time.monotonic() < deadline:
                time.sleep(0.02)
            assert positions
            assert positions[0].resource == "web-capture"
            assert positions[0].position == 1
            assert positions[0].capacity == 1

            snap = wq.snapshot()
            by_name = {r["name"]: r for r in snap["resources"]}
            assert by_name["model"]["counts"]["running"] == 1
            assert by_name["model"]["counts"]["waiting"] == 0
            assert by_name["web-capture"]["counts"]["running"] == 1
            assert by_name["web-capture"]["counts"]["waiting"] == 1
            assert by_name["app-build"]["counts"]["running"] == 0

            cancel_ev.set()
            t.join(timeout=5.0)
            assert len(got_cancel) == 1

        # Releasing web-capture leaves model slot active.
        assert wq.current_slot("model") is m_slot
        assert wq.current_slot("web-capture") is None


def test_schema_migration_backfills_existing_rows_to_model(box_home: Path) -> None:
    db = wq.queue_db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    pid = os.getpid()
    pid_start = wq._process_start_time(pid)

    # Create a legacy pre-resource work_units table and insert a running row.
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE work_units (
            id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            kind TEXT NOT NULL,
            watched INTEGER NOT NULL DEFAULT 0,
            profile TEXT NOT NULL DEFAULT 'default',
            user_id TEXT,
            role TEXT,
            priority INTEGER NOT NULL,
            priority_set_by TEXT,
            title TEXT NOT NULL DEFAULT '',
            ref TEXT NOT NULL DEFAULT '{}',
            enqueued_at REAL NOT NULL,
            started_at REAL,
            ended_at REAL,
            pid INTEGER,
            pid_start REAL,
            heartbeat_at REAL NOT NULL,
            resume_boost INTEGER NOT NULL DEFAULT 0,
            cancelled_by TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO work_units VALUES "
        "('legacy-1', 'running', 'chat', 1, 'default', 'u1', 'owner', 1, NULL, 'Old chat', '{}', ?, ?, NULL, ?, ?, ?, 0, NULL)",
        (now - 20, now - 15, pid, pid_start, now),
    )
    conn.commit()
    conn.close()

    snap = wq.snapshot()
    assert snap["counts"]["running"] == 1
    assert snap["running"][0]["id"] == "legacy-1"
    assert snap["running"][0]["resource"] == "model"
    by_name = {r["name"]: r for r in snap["resources"]}
    assert by_name["model"]["running"][0]["id"] == "legacy-1"
    assert by_name["app-build"]["running"] == []
    assert by_name["web-capture"]["running"] == []


def test_register_custom_resource_and_unknown_resource_rejected(box_home: Path) -> None:
    wq.register_resource(
        "gpu-render",
        label_key="queue.resource.gpuRender",
        default_max_running=2,
        label="GPU render",
    )
    try:
        assert wq.resource_capacity("gpu-render") == 2
        with wq.acquire(_spec(kind="system", title="render-1", resource="gpu-render")) as slot:
            assert slot.resource == "gpu-render"
            snap = wq.snapshot()
            by_name = {r["name"]: r for r in snap["resources"]}
            assert "gpu-render" in by_name
            assert by_name["gpu-render"]["capacity"] == 2
            assert by_name["gpu-render"]["counts"]["running"] == 1

        with pytest.raises(ValueError, match="unknown work queue resource"):
            wq.acquire(_spec(resource="does-not-exist"))
    finally:
        with wq._RESOURCE_LOCK:
            wq._RESOURCES.pop("gpu-render", None)


def test_redact_snapshot_for_viewer_and_my_positions(box_home: Path) -> None:
    _write_box_config(
        box_home,
        {
            "enabled": True,
            "max_running": 1,
            "resources": {
                "model": {"max_running": 1},
                "app-build": {"max_running": 1},
                "web-capture": {"max_running": 1},
            },
        },
    )
    started = threading.Event()
    release = threading.Event()
    build_started = threading.Event()

    def _hold_model() -> None:
        with wq.acquire(
            _spec(
                resource="model",
                title="Owner secret chat",
                ref={"type": "chat", "session_id": "s-secret"},
                user_id="owner-1",
                role="owner",
            )
        ):
            started.set()
            release.wait(timeout=5.0)

    def _hold_build() -> None:
        with wq.acquire(
            _spec(
                resource="app-build",
                kind="build",
                title="Build secret-app",
                ref={"type": "build", "tool": "secret-app"},
                user_id="owner-1",
                role="owner",
            )
        ):
            build_started.set()
            release.wait(timeout=5.0)

    t1 = threading.Thread(target=_hold_model, daemon=True)
    t2 = threading.Thread(target=_hold_build, daemon=True)
    t1.start()
    t2.start()
    assert started.wait(timeout=5.0)
    assert build_started.wait(timeout=5.0)

    def _wait_for_slot(spec: wq.WorkSpec) -> None:
        try:
            with wq.acquire(spec):
                pass
        except wq.QueueCancelled:
            pass

    # Enqueue member's own item and another user's item waiting on app-build.
    t_member = threading.Thread(
        target=_wait_for_slot,
        args=(
            _spec(
                resource="app-build",
                kind="build",
                title="My app build",
                ref={"type": "build", "tool": "my-app"},
                user_id="member-1",
                role="member",
            ),
        ),
        daemon=True,
    )
    t_other = threading.Thread(
        target=_wait_for_slot,
        args=(
            _spec(
                resource="app-build",
                kind="build",
                title="Other user build",
                ref={"type": "build", "tool": "other-app"},
                user_id="member-2",
                role="member",
            ),
        ),
        daemon=True,
    )
    t_member.start()
    t_other.start()

    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = wq.snapshot()
            by_name = {r["name"]: r for r in snap["resources"]}
            if len(by_name["app-build"]["waiting"]) == 2:
                break
            time.sleep(0.02)

        # my_positions returns member-1's waiting build with position and resource info.
        mine = wq.my_positions("member-1")
        assert len(mine) == 1
        assert mine[0]["resource"] == "app-build"
        assert mine[0]["resource_label"] == "App builds"
        assert mine[0]["title"] == "My app build"
        assert mine[0]["position"] in (1, 2)
        assert mine[0]["capacity"] == 1
        assert wq.my_positions("member-1", resource="model") == []

        # Redacting for member-1 keeps own title/ref and nulls everyone else's.
        snap = wq.snapshot()
        redacted = wq.redact_snapshot_for_viewer(snap, viewer_user_id="member-1")
        by_name = {r["name"]: r for r in redacted["resources"]}

        # Model running belongs to owner-1 -> redacted.
        assert by_name["model"]["running"][0]["title"] is None
        assert by_name["model"]["running"][0]["ref"] is None
        assert by_name["model"]["running"][0]["user"]["id"] == "owner-1"
        assert by_name["model"]["running"][0]["role"] == "owner"

        # App-build running belongs to owner-1 -> redacted.
        assert by_name["app-build"]["running"][0]["title"] is None
        assert by_name["app-build"]["running"][0]["ref"] is None

        # App-build waiting: member-1's own is visible, member-2's is redacted.
        waiting_by_uid = {u["user"]["id"]: u for u in by_name["app-build"]["waiting"]}
        assert waiting_by_uid["member-1"]["title"] == "My app build"
        assert waiting_by_uid["member-1"]["ref"] == {"type": "build", "tool": "my-app"}
        assert waiting_by_uid["member-2"]["title"] is None
        assert waiting_by_uid["member-2"]["ref"] is None
        assert waiting_by_uid["member-2"]["position"] in (1, 2)
        assert waiting_by_uid["member-2"]["kind"] == "build"
    finally:
        # Cancel waiting threads so cleanup is instant.
        for res in wq.snapshot()["resources"]:
            for u in res["waiting"]:
                try:
                    wq.cancel(u["id"], by_user="test")
                except Exception:
                    pass
        release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        t_member.join(timeout=5.0)
        t_other.join(timeout=5.0)


def test_update_settings_per_resource_capacity(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 4})
    updated = wq.update_settings(
        resources={"app-build": {"max_running": 2}, "web-capture": {"max_running": 3}},
        by_user="owner",
    )
    assert updated["resources"]["app-build"]["max_running"] == 2
    assert updated["resources"]["web-capture"]["max_running"] == 3
    assert wq.resource_capacity("app-build") == 2
    assert wq.resource_capacity("web-capture") == 3
    assert wq.resource_capacity("model") == 4


def test_diagnose_stuck_slots_per_resource(box_home: Path) -> None:
    _write_box_config(box_home, {"enabled": True, "max_running": 2})
    # Empty queue is healthy across all built-in resources.
    clean = wq.diagnose_stuck_slots()
    assert clean["healthy"] is True
    assert clean["issues"] == []
    assert {r["name"] for r in clean["resources"]} >= {"model", "app-build", "web-capture"}

    # Insert a dead-PID running slot on app-build and a stale waiting item on web-capture.
    now = time.time()
    db_path = wq.queue_db_path()
    conn = wq._connect(db_path)
    try:
        conn.execute(
            "INSERT INTO work_units "
            "(id, state, kind, resource, priority, profile, user_id, role, watched, title, ref, "
            " enqueued_at, started_at, pid, pid_start, heartbeat_at) "
            "VALUES (?, 'running', 'build', 'app-build', 2, 'default', 'u1', 'owner', 1, 'Stuck build', '{}', ?, ?, ?, 0, ?)",
            ("dead-build-1", now - 300, now - 290, 99999999, now - 290),
        )
        conn.execute(
            "INSERT INTO work_units "
            "(id, state, kind, resource, priority, profile, user_id, role, watched, title, ref, "
            " enqueued_at, pid, pid_start, heartbeat_at) "
            "VALUES (?, 'waiting', 'capture', 'web-capture', 3, 'default', 'u2', 'member', 1, 'Old capture', '{}', ?, ?, 0, ?)",
            ("stale-cap-1", now - 900, os.getpid(), now),
        )
        conn.commit()
    finally:
        conn.close()

    report = wq.diagnose_stuck_slots(max_wait_s=600, now=now)
    assert report["healthy"] is False
    by_name = {r["name"]: r for r in report["resources"]}
    assert by_name["model"]["dead_running"] == []
    assert by_name["model"]["stuck_waiting"] == []
    assert len(by_name["app-build"]["dead_running"]) == 1
    assert by_name["app-build"]["dead_running"][0]["reason"] == "dead_pid"
    assert len(by_name["web-capture"]["stuck_waiting"]) == 1
    assert by_name["web-capture"]["stuck_waiting"][0]["waited_s"] >= 900
    assert any("work-queue[app-build]" in msg for msg in report["issues"])
    assert any("work-queue[web-capture]" in msg for msg in report["issues"])

    # Doctor --fix reaps the dead running slot on app-build.
    from hermes_cli import doctor

    doc_issues: list[str] = []
    fixed = doctor._check_work_queue_health(doc_issues, fix=True)
    assert fixed >= 1
    after = wq.diagnose_stuck_slots(max_wait_s=600, now=now)
    after_by_name = {r["name"]: r for r in after["resources"]}
    assert after_by_name["app-build"]["dead_running"] == []


def test_legacy_and_explicit_model_max_running_precedence(box_home: Path):
    """Editing work_queue.max_running on a default config (which omits resources.model)
    updates model capacity, while an explicit resources.model.max_running always wins."""
    _write_box_config(
        box_home,
        {
            "enabled": True,
            "max_running": 8,
            "resources": {
                "app-build": {"max_running": 1},
                "web-capture": {"max_running": 1},
            },
        },
    )
    assert wq.resource_capacity("model") == 8

    _write_box_config(
        box_home,
        {
            "enabled": True,
            "max_running": 8,
            "resources": {
                "model": {"max_running": 4},
                "app-build": {"max_running": 1},
                "web-capture": {"max_running": 1},
            },
        },
    )
    assert wq.resource_capacity("model") == 4


def test_migrate_schema_tolerates_concurrent_duplicate_column(box_home: Path):
    """Two connections racing on ALTER TABLE work_units ADD COLUMN resource both succeed."""
    from types import SimpleNamespace

    db_path = wq.queue_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE work_units (id TEXT PRIMARY KEY, state TEXT NOT NULL, resource TEXT NOT NULL DEFAULT 'model')"
        )
        # Force the migration branch by simulating a stale PRAGMA view that already has the column.
        class _RacyConn:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, sql, *args, **kwargs):
                if "PRAGMA table_info(work_units)" in sql:
                    return SimpleNamespace(fetchall=lambda: [(0, "id"), (1, "state")])
                return self._inner.execute(sql, *args, **kwargs)

        wq._migrate_schema(_RacyConn(conn))
    finally:
        conn.close()


def test_concurrent_threads_acquire_on_fresh_db_without_wal_lock_error(
    box_home: Path, monkeypatch: pytest.MonkeyPatch
):
    """N threads acquiring simultaneously on a brand-new work_queue.db survive
    WAL/schema initialization without sqlite3.OperationalError: database is locked,
    and _init_db retries transient locked errors from concurrent processes."""
    _write_box_config(box_home, {"enabled": True, "max_running": 4})

    # Part 1: 12 threads hit a brand-new DB simultaneously via a Barrier.
    n_threads = 12
    barrier = threading.Barrier(n_threads)
    errors: List[BaseException] = []
    completed: List[int] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            with wq.acquire(_spec(title=f"fresh-{idx}", user_id=f"u-{idx}")):
                time.sleep(0.01)
            with lock:
                completed.append(idx)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)

    assert not errors, f"Unexpected errors on fresh DB concurrent acquire: {errors!r}"
    assert len(completed) == n_threads

    # Part 2: simulate cross-process SQLITE_BUSY during PRAGMA journal_mode=WAL.
    import hermes_state

    fresh_db = box_home / "state" / "cross_proc_fresh.db"
    real_apply_wal = hermes_state.apply_wal_with_fallback
    calls = {"n": 0}

    def _flaky_wal(conn, *, db_label="state.db"):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise sqlite3.OperationalError("database is locked")
        return real_apply_wal(conn, db_label=db_label)

    monkeypatch.setattr(hermes_state, "apply_wal_with_fallback", _flaky_wal)
    conn = wq._connect(fresh_db)
    try:
        assert calls["n"] == 3
        row = conn.execute("PRAGMA journal_mode").fetchone()
        assert row is not None and str(row[0]).lower() in ("wal", "delete")
    finally:
        conn.close()


