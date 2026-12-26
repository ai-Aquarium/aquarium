"""Behavior-contract tests for PR 2: anti-stall CDP guards, network-idle, and browser_model routing."""

import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tools.browser_cdp_tool import DIALOG_FREEZE_PROBE_S, browser_cdp
from tools.browser_supervisor import CDPSupervisor
from tools.delegate_tool import _is_browser_focused_task


def test_browser_cdp_fails_fast_when_js_dialog_freezes_page():
    fake_dialog = SimpleNamespace(
        to_dict=lambda: {"id": "d-1", "type": "confirm", "message": "Delete item?"}
    )
    fake_sup = MagicMock()
    fake_sup.snapshot.return_value = SimpleNamespace(pending_dialogs=(fake_dialog,))

    recorded_timeouts = []

    async def fake_cdp_call(endpoint, method, params, target_id, timeout):
        recorded_timeouts.append(timeout)
        raise TimeoutError(f"Timed out waiting for response to {method}")

    with (
        patch("tools.browser_cdp_tool._resolve_cdp_endpoint", return_value="ws://127.0.0.1:9222/devtools/browser/1"),
        patch("tools.browser_cdp_tool._cdp_call", side_effect=fake_cdp_call),
        patch("tools.browser_supervisor.SUPERVISOR_REGISTRY.get", return_value=fake_sup),
    ):
        res = json.loads(
            browser_cdp(
                method="Runtime.evaluate",
                params={"expression": "1+1"},
                target_id="tab-1",
                timeout=30.0,
                task_id="dlg-task",
            )
        )

    assert "error" in res
    assert recorded_timeouts == [DIALOG_FREEZE_PROBE_S]
    assert "browser_dialog" in res["error"]
    assert "Delete item?" in res["error"]
    assert res["pending_dialog"]["id"] == "d-1"


def test_browser_cdp_activates_hidden_tab_and_retries_capture_screenshot():
    calls = []

    async def fake_cdp_call(endpoint, method, params, target_id, timeout):
        calls.append((method, target_id))
        if method == "Page.captureScreenshot" and len(calls) == 1:
            raise TimeoutError("Timed out waiting for response to Page.captureScreenshot")
        if method == "Target.activateTarget":
            return {}
        return {"data": "iVBORw0KGgo="}

    with (
        patch("tools.browser_cdp_tool._resolve_cdp_endpoint", return_value="ws://127.0.0.1:9222/devtools/browser/1"),
        patch("tools.browser_cdp_tool._cdp_call", side_effect=fake_cdp_call),
        patch("tools.browser_supervisor.SUPERVISOR_REGISTRY.get", return_value=None),
    ):
        res = json.loads(
            browser_cdp(
                method="Page.captureScreenshot",
                params={},
                target_id="bg-tab-1",
                timeout=5.0,
                task_id="shot-task",
            )
        )

    assert res["success"] is True
    assert res["result"]["data"] == "iVBORw0KGgo="
    assert calls == [
        ("Page.captureScreenshot", "bg-tab-1"),
        ("Target.activateTarget", None),
        ("Page.captureScreenshot", "bg-tab-1"),
    ]


def test_supervisor_network_idle_ignores_workers_and_clears_swapped_oopif_frames():
    sup = CDPSupervisor(task_id="net-idle", cdp_url="ws://127.0.0.1:9222/devtools/browser/1")
    sup._network_enabled = True
    sup._last_network_activity = time.monotonic() - 1.0

    # Web Worker fetch (loaderId == "") must be ignored and never block idle
    sup._on_network_request({"requestId": "worker-1", "loaderId": "", "frameId": "f1"})
    assert sup.wait_for_network_idle(timeout=0.5, idle_ms=50) is True

    # Real frame request keeps network busy until OOPIF swap clears it
    sup._on_network_request({"requestId": "req-1", "loaderId": "ldr-1", "frameId": "oopif-1"})
    assert sup.wait_for_network_idle(timeout=0.12, idle_ms=50) is False

    # Page.frameDetached(reason="swap") drops stale in-flight request for oopif-1
    sup._on_frame_detached({"frameId": "oopif-1", "reason": "swap"}, None)
    assert sup.wait_for_network_idle(timeout=0.5, idle_ms=50) is True


def test_is_browser_focused_task_matches_only_browser_work_with_browser_tools():
    browser_tools = {"browser_navigate", "browser_batch", "read_file"}
    non_browser_tools = {"read_file", "terminal"}

    assert _is_browser_focused_task("Open https://example.com and extract pricing", None, browser_tools) is True
    assert _is_browser_focused_task("Fill the form on the checkout page", None, browser_tools) is True
    assert _is_browser_focused_task("Refactor unit tests in utils.py", None, browser_tools) is False
    assert _is_browser_focused_task("Open https://example.com", None, non_browser_tools) is False
