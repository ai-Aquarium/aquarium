"""AppRuntime.wake: a visit starts an idle-stopped dev preview (FG-33 decision 7).

The helper and the app store are faked at the ``_call`` / ``_store_for``
seams; ``resolve`` is the real C2 check against a stub registry.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from hermes_cli import app_runtime as rt
from hermes_cli.access import Principal

VISITOR = Principal(user_id="vic", display="Vic", role="viewer")
SHA = "6521184d6ce3d21eefc9b120fc67be96ca790796"


class Box:
    def __init__(self, status):
        self.status = status
        self.calls = []
        self.start_error = None

    async def call(self, verb, **spec):
        self.calls.append((verb, spec))
        if verb == "status":
            return self.status
        if self.start_error:
            raise self.start_error
        return {"port": 4500, "active_state": "active", "listening": False}


class Store:
    def __init__(self):
        self.runtime = []

    async def initialize(self):
        return None

    async def set_runtime(self, tool_id, **fields):
        self.runtime.append((tool_id, fields))
        return fields


def _wake(box, *, mode="dev", release=SHA, monkeypatch):
    tool = SimpleNamespace(id="t1", name="notes", release_sha=release)
    runtime = rt.AppRuntime.__new__(rt.AppRuntime)
    store = Store()
    seen = {}

    async def resolve(registry, principal, name, *, write):
        seen["write"] = write
        return tool

    monkeypatch.setattr(runtime, "resolve", resolve, raising=False)
    monkeypatch.setattr(runtime, "require_local", lambda t: "notes", raising=False)
    monkeypatch.setattr(runtime, "_call", box.call, raising=False)
    monkeypatch.setattr(runtime, "_store_for", lambda reg: store, raising=False)

    async def no_limits(t):
        return {"memory_high_mb": 384}

    monkeypatch.setattr(rt, "unit_limits", no_limits)
    out = asyncio.run(runtime.wake(SimpleNamespace(mode=mode), VISITOR, "notes"))
    return out, store, seen


def test_idle_stopped_preview_starts_for_a_reader(monkeypatch):
    box = Box({"active_state": "inactive", "stopped_by_owner": False})
    out, store, seen = _wake(box, monkeypatch=monkeypatch)
    assert out["state"] == "starting" and seen["write"] is False
    assert [v for v, _ in box.calls] == ["status", "start"]
    assert box.calls[1][1]["limits"] == {"memory_high_mb": 384}
    assert store.runtime[0][1]["runtime_state"] == "running"


def test_running_preview_is_left_alone(monkeypatch):
    for listening, state in ((True, "running"), (False, "starting")):
        box = Box({"active_state": "active", "listening": listening})
        out, store, _ = _wake(box, monkeypatch=monkeypatch)
        assert out["state"] == state
        assert [v for v, _ in box.calls] == ["status"] and not store.runtime


def test_a_persons_stop_holds_and_an_unbuilt_app_is_not_started(monkeypatch):
    box = Box({"active_state": "inactive", "stopped_by_owner": True})
    assert _wake(box, monkeypatch=monkeypatch)[0]["state"] == "stopped"
    assert [v for v, _ in box.calls] == ["status"]
    box = Box({"active_state": "inactive"})
    assert _wake(box, release=None, monkeypatch=monkeypatch)[0]["state"] == "no_release"
    assert box.calls == []


def test_box_memory_refusal_is_an_admission_refusal(monkeypatch):
    box = Box({"active_state": "inactive"})
    box.start_error = rt.HelperError("aquarium-app-helper start failed: cannot start: local apps would use more than the 6 GB aquarium.slice")
    with pytest.raises(rt.AdmissionRefused):
        _wake(box, monkeypatch=monkeypatch)
    box.start_error = rt.HelperError("aquarium-app-helper start failed: unit failed")
    with pytest.raises(rt.HelperError):
        _wake(box, monkeypatch=monkeypatch)


def test_prod_is_never_woken(monkeypatch):
    with pytest.raises(ValueError):
        _wake(Box({}), mode="prod", monkeypatch=monkeypatch)


def test_a_crashing_preview_is_not_restarted_by_visits(monkeypatch):
    box = Box({"active_state": "activating", "sub_state": "auto-restart"})
    assert _wake(box, monkeypatch=monkeypatch)[0]["state"] == "starting"
    box2 = Box({"active_state": "failed", "sub_state": "failed"})
    assert _wake(box2, monkeypatch=monkeypatch)[0]["state"] == "failed"
    assert [v for v, _ in box.calls + box2.calls] == ["status", "status"]
