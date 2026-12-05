"""Chain-of-thought accounting in compression (thinking-mode providers).

DeepSeek / Kimi / MiMo get ``reasoning_content`` replayed on every assistant
turn. The tail budget walk ignored it, so a long tool loop kept a "~25K" tail
that was really several times bigger, and every pass shrank the request by
<5% — compaction ran again on every turn.
"""

from unittest.mock import patch

import pytest

from agent.context_compressor import (
    ContextCompressor,
    _CHARS_PER_TOKEN,
    _estimate_msg_budget_tokens,
)
from agent.model_metadata import estimate_messages_tokens_rough

THOUGHT = "t" * 8000


def _thinking_turn(i: int) -> dict:
    return {
        "role": "assistant",
        "content": "checking",
        "reasoning": THOUGHT,
        "reasoning_content": THOUGHT,
        "tool_calls": [{"id": f"c{i}", "type": "function",
                        "function": {"name": "terminal", "arguments": "{}"}}],
    }


def _tool(i: int) -> dict:
    return {"role": "tool", "tool_call_id": f"c{i}", "content": "ok"}


def _long_tool_loop(n: int) -> list:
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "go"}]
    for i in range(n):
        msgs += [_thinking_turn(i), _tool(i)]
    return msgs


@pytest.fixture()
def compressor():
    with patch("agent.context_compressor.get_model_context_length", return_value=100_000):
        return ContextCompressor(model="test/model", threshold_percent=0.5, quiet_mode=True)


def test_budget_counts_reasoning_once():
    plain = _estimate_msg_budget_tokens({**_thinking_turn(0), "reasoning": None, "reasoning_content": None})
    assert _estimate_msg_budget_tokens(_thinking_turn(0)) == plain + len(THOUGHT) // _CHARS_PER_TOKEN


def test_budget_counts_internal_reasoning_without_echo_field():
    msg = {k: v for k, v in _thinking_turn(0).items() if k != "reasoning_content"}
    assert _estimate_msg_budget_tokens(msg) >= len(THOUGHT) // _CHARS_PER_TOKEN


def test_rough_estimate_does_not_double_count_mirrored_reasoning():
    both = estimate_messages_tokens_rough([_thinking_turn(0)])
    one = estimate_messages_tokens_rough([{k: v for k, v in _thinking_turn(0).items() if k != "reasoning"}])
    assert both - one < 50


def test_prune_drops_reasoning_outside_tail_only(compressor):
    msgs = _long_tool_loop(40)
    pruned, count = compressor._prune_old_tool_results(
        msgs, protect_tail_count=compressor.protect_last_n,
        protect_tail_tokens=compressor.tail_token_budget,
    )
    assert count > 0
    assert "reasoning_content" not in pruned[2] and "reasoning" not in pruned[2]
    assert pruned[-2]["reasoning_content"] == THOUGHT
    assert all(m.get("tool_calls") == o.get("tool_calls") for m, o in zip(pruned, msgs))


def test_short_reasoning_pad_is_kept(compressor):
    msgs = _long_tool_loop(40)
    msgs[2] = {**msgs[2], "reasoning": None, "reasoning_content": " "}
    pruned, _ = compressor._prune_old_tool_results(
        msgs, protect_tail_count=compressor.protect_last_n,
        protect_tail_tokens=compressor.tail_token_budget,
    )
    assert pruned[2]["reasoning_content"] == " "


def test_single_long_turn_compresses_below_threshold(compressor):
    """One user ask followed by a long thinking tool loop: the recent-user
    anchor protects the whole loop, so only dropping old reasoning helps."""
    msgs = _long_tool_loop(40)
    before = estimate_messages_tokens_rough(msgs)
    assert before >= compressor.threshold_tokens
    with patch.object(compressor, "_generate_summary", return_value="summary"):
        out = compressor.compress(msgs, current_tokens=before)
    assert estimate_messages_tokens_rough(out) < compressor.threshold_tokens
    assert any(m.get("role") == "user" and m.get("content") == "go" for m in out)
