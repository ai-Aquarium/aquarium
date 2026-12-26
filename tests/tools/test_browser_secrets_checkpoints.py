"""Behavior-contract tests for PR 3: domain-scoped secret typing, TOTP, checkpoints, and batch image pruning."""

import json
from unittest.mock import patch

import pytest

import tools.browser_tool as bt
from agent.context_compressor import (
    KEEP_TOOL_IMAGE_RESULTS,
    PRUNE_TOOL_IMAGES_AT,
    _content_has_images,
    prune_tool_images_batch,
)
from tools.browser_tool import (
    _generate_totp,
    _host_matches_allowed_domains,
    browser_batch,
    browser_type,
    clear_browser_checkpoint,
    read_browser_checkpoint,
    save_browser_checkpoint,
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch, tmp_path):
    monkeypatch.delenv("CAMOFOX_URL", raising=False)
    monkeypatch.delenv("BROWSER_CDP_URL", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    bt._clear_snapshot_state()
    yield
    bt._clear_snapshot_state()


def test_rfc6238_totp_matches_known_test_vector():
    # RFC 6238 / RFC 4226 standard ASCII seed "12345678901234567890" -> base32 GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
    # At T=59 (counter=1), 6-digit SHA1 TOTP is 287082.
    seed_b32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert _generate_totp(seed_b32, now=59) == "287082"


def test_host_matches_allowed_domains():
    assert _host_matches_allowed_domains("https://login.example.com/auth", ["example.com"]) is True
    assert _host_matches_allowed_domains("https://example.com/", ["example.com"]) is True
    assert _host_matches_allowed_domains("https://evil-example.com/", ["example.com"]) is False
    assert _host_matches_allowed_domains("javascript:alert(1)", ["example.com"]) is False


def test_browser_type_secret_enforces_domain_and_never_leaks_value():
    bt._record_snapshot_state("sec-1", '- textbox "Password" [ref=e2]', current_url="https://login.portal.example/sign-in")

    with (
        patch("tools.secret_list_tool.resolve_secret_env", return_value={"_BROWSER_SECRET": "super-secret-pass-999"}),
        patch("tools.browser_tool._run_browser_command", return_value={"success": True}) as mock_run,
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        # Allowed domain succeeds and masks secret from output
        ok_raw = browser_type(
            ref="@e2",
            task_id="sec-1",
            secret_name="portal.password",
            allowed_domains=["portal.example"],
        )
        ok = json.loads(ok_raw)
        assert ok["success"] is True
        assert ok["typed"] == "[secret:portal.password]"
        assert "super-secret-pass-999" not in ok_raw
        # Raw secret was passed to backend fill command
        assert mock_run.call_args.args[2] == ["@e2", "super-secret-pass-999"]

        # Mismatched domain is refused before typing
        mock_run.reset_mock()
        blocked = json.loads(
            browser_type(
                ref="@e2",
                task_id="sec-1",
                secret_name="portal.password",
                allowed_domains=["otherbank.example"],
            )
        )
        assert blocked["success"] is False
        assert "does not match allowed_domains" in blocked["error"]
        # Only URL probe may run; 'fill' must never be called with the secret
        assert not any(c.args[1] == "fill" for c in mock_run.call_args_list)


def test_browser_batch_secret_totp_and_atomic_checkpoint():
    seed_b32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    bt._record_snapshot_state("sec-batch", '- textbox "2FA" [ref=e5]', current_url="https://auth.example.com/2fa")

    with (
        patch("tools.secret_list_tool.resolve_secret_env", return_value={"_BROWSER_SECRET": seed_b32}),
        patch("tools.browser_tool._run_browser_command", return_value={"success": True}) as mock_run,
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        raw = browser_batch(
            steps=[
                {
                    "action": "type",
                    "ref": "@e5",
                    "secret_name": "portal-2fa",
                    "allowed_domains": ["example.com"],
                    "totp": True,
                },
                {
                    "action": "checkpoint",
                    "label": "page-1",
                    "data": {"items": [{"name": "Widget", "price": 42}]},
                },
            ],
            return_snapshot="none",
            task_id="sec-batch",
        )
        res = json.loads(raw)

    assert res["success"] is True
    assert seed_b32 not in raw
    assert res["results"][0]["typed"] == "[totp:portal-2fa]"
    # Backend received a 6-digit numeric TOTP code
    typed_code = mock_run.call_args.args[2][1]
    assert len(typed_code) == 6 and typed_code.isdigit()

    # Checkpoint persisted atomically and readable after exit/timeout
    ckpt = read_browser_checkpoint("sec-batch")
    assert ckpt is not None
    assert ckpt["label"] == "page-1"
    assert ckpt["data"] == {"items": [{"name": "Widget", "price": 42}]}
    clear_browser_checkpoint("sec-batch")
    assert read_browser_checkpoint("sec-batch") is None


def test_prune_tool_images_batch_preserves_cache_until_threshold():
    def _tool_img(idx: int):
        return {
            "role": "tool",
            "tool_call_id": f"tc-{idx}",
            "content": [
                {"type": "text", "text": f"shot {idx}"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,AAA{idx}"}},
            ],
        }

    # Below threshold (PRUNE_TOOL_IMAGES_AT - 1): untouched identity for prompt cache
    below = [_tool_img(i) for i in range(PRUNE_TOOL_IMAGES_AT - 1)]
    assert prune_tool_images_batch(below) is below

    # At threshold: strips all but newest KEEP_TOOL_IMAGE_RESULTS in one batch
    at_limit = [_tool_img(i) for i in range(PRUNE_TOOL_IMAGES_AT)]
    pruned = prune_tool_images_batch(at_limit)
    assert pruned is not at_limit
    remaining_with_images = [i for i, m in enumerate(pruned) if _content_has_images(m["content"])]
    assert remaining_with_images == list(
        range(PRUNE_TOOL_IMAGES_AT - KEEP_TOOL_IMAGE_RESULTS, PRUNE_TOOL_IMAGES_AT)
    )
