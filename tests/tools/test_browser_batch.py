"""Behavior-contract tests for browser_batch and AX diff / mutation outcome."""

import json
from unittest.mock import patch

import pytest

import tools.browser_tool as bt
from agent.display import build_tool_preview, redact_tool_args_for_display
from tools.browser_tool import (
    BROWSER_TOOL_SCHEMAS,
    MAX_BATCH_STEPS,
    browser_batch,
    browser_snapshot,
    cleanup_all_browsers,
    cleanup_browser,
)
from tools.delegate_tool import DELEGATE_BLOCKED_TOOLS
from toolsets import TOOLSETS


@pytest.fixture(autouse=True)
def _clean_browser_diff_state(monkeypatch):
    monkeypatch.delenv("CAMOFOX_URL", raising=False)
    monkeypatch.delenv("BROWSER_CDP_URL", raising=False)
    bt._clear_snapshot_state()
    yield
    bt._clear_snapshot_state()


def test_browser_batch_registered_and_available_to_subagents():
    schema_names = [s["name"] for s in BROWSER_TOOL_SCHEMAS]
    assert "browser_batch" in schema_names
    assert "browser_batch" in TOOLSETS["browser"]["tools"]
    assert "browser_batch" not in DELEGATE_BLOCKED_TOOLS


def test_browser_batch_chains_steps_and_returns_ax_diff_without_llm_summarizer():
    initial_snap = (
        '- heading "Login"\n'
        '- textbox "Email" [ref=e1]\n'
        '- textbox "Password" [ref=e2]\n'
        '- button "Sign in" [ref=e3]'
    )
    after_snap = (
        '- heading "Login"\n'
        '- textbox "Email" [ref=e10]\n'
        '- textbox "Password" [ref=e11]\n'
        '- button "Sign in" [ref=e12]\n'
        '- alert "Invalid password" [ref=e13]'
    )

    calls = []

    def fake_run(task_id, command, args=None, **kwargs):
        calls.append((command, list(args or [])))
        if command == "snapshot":
            text = initial_snap if len(calls) == 1 else after_snap
            return {"success": True, "data": {"snapshot": text, "refs": {"e1": {}, "e13": {}}}}
        return {"success": True, "data": {}}

    with (
        patch("tools.browser_tool._run_browser_command", side_effect=fake_run),
        patch("tools.browser_tool._is_local_backend", return_value=True),
        patch("tools.browser_tool._extract_relevant_content") as mock_llm_extract,
    ):
        # Seed baseline via browser_snapshot
        snap1 = json.loads(browser_snapshot(task_id="sub-1"))
        assert snap1["success"] is True

        res = json.loads(
            browser_batch(
                steps=[
                    {"action": "type", "ref": "@e1", "text": "alice@example.com"},
                    {"action": "type", "ref": "@e2", "text": "not-a-secret-pw"},
                    {"action": "click", "ref": "@e3"},
                    {"action": "wait_idle", "timeout_ms": 2000},
                ],
                return_snapshot="diff",
                task_id="sub-1",
                user_task="log in to portal",
            )
        )

    assert res["success"] is True
    assert res["steps_executed"] == 4
    assert res["steps_total"] == 4
    assert res["outcome"] == "page changed"
    assert res["added_lines"] == 1
    # Unchanged controls with renumbered refs must NOT get '*'
    assert '* - textbox "Email"' not in res["snapshot"]
    # Newly appeared alert MUST get '*'
    assert '* - alert "Invalid password" [ref=e13]' in res["snapshot"]
    # Fast diff path must never invoke auxiliary LLM summarizer
    mock_llm_extract.assert_not_called()


def test_browser_batch_detects_no_change_and_navigation_outcomes():
    page_a = '- heading "Home"\n- button "Next" [ref=e1]'
    page_b = '- heading "Step 2"\n- button "Finish" [ref=e2]'

    def fake_run(task_id, command, args=None, **kwargs):
        if command == "open":
            url = args[0]
            return {"success": True, "data": {"url": url, "title": "Page"}}
        if command == "snapshot":
            return {"success": True, "data": {"snapshot": fake_run.current_snap, "refs": {"e1": {}}}}
        return {"success": True, "data": {}}

    fake_run.current_snap = page_a

    with (
        patch("tools.browser_tool._run_browser_command", side_effect=fake_run),
        patch("tools.browser_tool._is_local_backend", return_value=True),
        patch("tools.browser_tool._get_session_info", return_value={"session_name": "s1", "bb_session_id": None}),
    ):
        # First navigation sets baseline URL + snapshot
        bt.browser_navigate("https://example.com/a", task_id="nav-test")

        # Click that produces no DOM change
        no_change = json.loads(
            browser_batch(
                steps=[{"action": "click", "ref": "@e1"}],
                return_snapshot="diff",
                task_id="nav-test",
            )
        )
        assert no_change["success"] is True
        assert no_change["outcome"] == "no change"
        assert no_change["added_lines"] == 0

        # Navigate to a different URL in a batch
        fake_run.current_snap = page_b
        nav_res = json.loads(
            browser_batch(
                steps=[{"action": "navigate", "url": "https://example.com/b"}],
                return_snapshot="diff",
                task_id="nav-test",
            )
        )
        assert nav_res["success"] is True
        assert nav_res["outcome"] == "navigated to https://example.com/b"
        assert nav_res["added_lines"] == 2
        assert '* - heading "Step 2"' in nav_res["snapshot"]


def test_browser_batch_stop_on_error_and_continue_modes():
    def fake_run(task_id, command, args=None, **kwargs):
        if command == "click" and args == ["@missing"]:
            return {"success": False, "error": "Element @missing not found"}
        if command == "snapshot":
            return {"success": True, "data": {"snapshot": "- heading \"OK\"", "refs": {}}}
        return {"success": True, "data": {}}

    with (
        patch("tools.browser_tool._run_browser_command", side_effect=fake_run),
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        stopped = json.loads(
            browser_batch(
                steps=[
                    {"action": "click", "ref": "@ok"},
                    {"action": "click", "ref": "@missing"},
                    {"action": "press", "key": "Enter"},
                ],
                stop_on_error=True,
                return_snapshot="none",
                task_id="err-test",
            )
        )
        assert stopped["success"] is False
        assert stopped["steps_executed"] == 2
        assert stopped["stopped_at"] == 1

        continued = json.loads(
            browser_batch(
                steps=[
                    {"action": "click", "ref": "@ok"},
                    {"action": "click", "ref": "@missing"},
                    {"action": "press", "key": "Enter"},
                ],
                stop_on_error=False,
                return_snapshot="none",
                task_id="err-test",
            )
        )
        assert continued["success"] is False
        assert continued["steps_executed"] == 3
        assert "stopped_at" not in continued
        assert continued["results"][2]["success"] is True


def test_browser_batch_validation_errors():
    assert json.loads(browser_batch(steps=[]))["success"] is False
    too_many = [{"action": "press", "key": "Tab"}] * (MAX_BATCH_STEPS + 1)
    assert json.loads(browser_batch(steps=too_many))["success"] is False
    assert json.loads(
        browser_batch(steps=[{"action": "press", "key": "Tab"}], return_snapshot="bogus")
    )["success"] is False
    bad_action = json.loads(browser_batch(steps=[{"action": "eval_evil"}], return_snapshot="none"))
    assert bad_action["success"] is False
    assert "Unsupported" in bad_action["results"][0]["error"]


def test_browser_batch_redacts_secrets_in_results_and_display_preview(monkeypatch):
    monkeypatch.setenv("HERMES_REDACT_SECRETS", "true")
    secret = "sk-proj-ABCD1234567890EFGH"

    with (
        patch("tools.browser_tool._run_browser_command", return_value={"success": True, "data": {}}) as mock_run,
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        raw_res = browser_batch(
            steps=[{"action": "type", "ref": "@e1", "text": secret}],
            return_snapshot="none",
            task_id="secret-batch",
        )
        res = json.loads(raw_res)

    assert res["success"] is True
    assert secret not in raw_res
    # Raw secret still sent to backend
    assert mock_run.call_args.args[2] == ["@e1", secret]

    # Display arg redaction + preview
    safe_args = redact_tool_args_for_display(
        "browser_batch",
        {"steps": [{"action": "type", "ref": "@e1", "text": secret}, {"action": "click", "ref": "@e2"}]},
    )
    assert secret not in json.dumps(safe_args)
    preview = build_tool_preview(
        "browser_batch",
        {"steps": [{"action": "type", "ref": "@e1", "text": secret}, {"action": "click", "ref": "@e2"}]},
    )
    assert preview == "2 steps (type, click)"


def test_browser_batch_blocks_private_url_in_cloud_mode():
    with patch("tools.browser_tool._is_local_backend", return_value=False):
        res = json.loads(
            browser_batch(
                steps=[{"action": "navigate", "url": "http://169.254.169.254/latest/meta-data/"}],
                return_snapshot="diff",
                task_id="ssrf-batch",
            )
        )
    assert res["success"] is False
    assert res["stopped_at"] == 0
    assert "snapshot" not in res


def test_snapshot_diff_state_isolated_per_subagent_and_cleared_on_cleanup():
    bt._record_snapshot_state("child-a", '- button "Alpha" [ref=e1]')
    bt._record_snapshot_state("child-b", '- button "Beta" [ref=e1]')

    text_a, out_a, added_a = bt._annotate_snapshot_diff("child-a", '- button "Alpha" [ref=e1]')
    text_b, out_b, added_b = bt._annotate_snapshot_diff("child-b", '- button "Alpha" [ref=e1]')

    assert out_a == "no change" and added_a == 0
    assert out_b == "page changed" and added_b == 1
    assert text_b.startswith("* ")

    cleanup_browser("child-a")
    assert "child-a" not in bt._last_snapshot_state
    assert "child-b" in bt._last_snapshot_state

    cleanup_all_browsers()
    assert bt._last_snapshot_state == {}


def test_browser_batch_aborts_on_interrupt_including_camofox(monkeypatch):
    monkeypatch.setenv("CAMOFOX_URL", "http://127.0.0.1:9377")
    calls = []

    def fake_camofox_click(ref, task_id=None):
        calls.append(ref)
        return json.dumps({"success": True, "clicked": ref})

    interrupt_states = iter([False, True])
    with (
        patch("tools.browser_camofox.camofox_click", side_effect=fake_camofox_click),
        patch("tools.interrupt.is_interrupted", side_effect=lambda: next(interrupt_states, True)),
    ):
        res = json.loads(
            browser_batch(
                steps=[
                    {"action": "click", "ref": "@e1"},
                    {"action": "click", "ref": "@submit"},
                ],
                return_snapshot="diff",
                task_id="camofox-cancel",
            )
        )

    assert res["success"] is False
    assert res["stopped_at"] == 1
    assert calls == ["@e1"]
    assert "Interrupted" in res["results"][1]["error"]


def test_browser_batch_full_mode_preserves_diff_baseline():
    before = '- heading "Form"\n- button "Submit" [ref=e1]'
    after = '- heading "Form"\n- button "Submit" [ref=e1]\n- alert "Saved!" [ref=e2]'
    bt._record_snapshot_state("full-diff-test", before)

    def fake_run(task_id, command, args=None, **kwargs):
        if command == "snapshot":
            return {"success": True, "data": {"snapshot": after, "refs": {"e1": {}, "e2": {}}}}
        return {"success": True, "data": {}}

    with (
        patch("tools.browser_tool._run_browser_command", side_effect=fake_run),
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        res = json.loads(
            browser_batch(
                steps=[{"action": "click", "ref": "@e1"}],
                return_snapshot="full",
                task_id="full-diff-test",
            )
        )

    assert res["success"] is True
    assert res["outcome"] == "page changed"
    assert res["added_lines"] == 1
    assert '- alert "Saved!" [ref=e2]' in res["snapshot"]


def test_browser_batch_camofox_wait_idle_reports_unsupported(monkeypatch):
    monkeypatch.setenv("CAMOFOX_URL", "http://127.0.0.1:9377")
    res = json.loads(
        browser_batch(
            steps=[{"action": "wait_idle", "timeout_ms": 1000}],
            return_snapshot="none",
            task_id="camofox-wait",
        )
    )
    assert res["success"] is False
    assert res["stopped_at"] == 0
    assert "not supported" in res["results"][0]["error"].lower()


def test_browser_batch_trailing_snapshot_step_preserves_diff_and_outcome():
    before = '- heading "Home"\n- button "Open" [ref=e1]'
    after = '- heading "Home"\n- button "Open" [ref=e1]\n- dialog "Details" [ref=e2]'
    bt._record_snapshot_state("trail-snap", before)

    def fake_run(task_id, command, args=None, **kwargs):
        if command == "snapshot":
            return {"success": True, "data": {"snapshot": after, "refs": {"e1": {}, "e2": {}}}}
        return {"success": True, "data": {}}

    with (
        patch("tools.browser_tool._run_browser_command", side_effect=fake_run),
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        res = json.loads(
            browser_batch(
                steps=[
                    {"action": "click", "ref": "@e1"},
                    {"action": "snapshot"},
                ],
                return_snapshot="diff",
                task_id="trail-snap",
            )
        )

    assert res["success"] is True
    assert res["outcome"] == "page changed"
    assert res["added_lines"] == 1
    assert '* - dialog "Details" [ref=e2]' in res["snapshot"]

