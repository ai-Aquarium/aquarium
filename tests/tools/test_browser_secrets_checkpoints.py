"""Behavior-contract & E2E tests for domain-scoped secret typing, TOTP, checkpoints, and batch image pruning."""

import asyncio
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
from hermes_cli.access import Principal, Role
from hermes_cli.credential_store import FileCredentialStore
from tools.browser_tool import (
    _generate_totp,
    _host_matches_allowed_domains,
    browser_batch,
    browser_type,
    clear_browser_checkpoint,
    read_browser_checkpoint,
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch, tmp_path):
    monkeypatch.delenv("CAMOFOX_URL", raising=False)
    monkeypatch.delenv("BROWSER_CDP_URL", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    bt._clear_snapshot_state()
    yield
    bt._clear_snapshot_state()


def _fake_browser_cmd(live_url: str, snapshot_text: str = '- textbox "Password" [ref=e2]'):
    def _runner(task_id, cmd, args=None, **kwargs):
        if cmd == "eval" and args == ["window.location.href"]:
            return {"success": True, "data": {"result": live_url}}
        if cmd == "snapshot":
            return {"success": True, "data": {"snapshot": snapshot_text, "refs": {"e2": {}}}}
        return {"success": True, "data": {}}
    return _runner


def test_rfc6238_totp_matches_known_test_vector():
    # RFC 6238 / RFC 4226 standard ASCII seed "12345678901234567890" -> base32 GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
    # At T=59 (counter=1), 6-digit SHA1 TOTP is 287082.
    seed_b32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert _generate_totp(seed_b32, now=59) == "287082"


def test_host_matches_allowed_domains():
    assert _host_matches_allowed_domains("https://login.example.com/auth", ["example.com"]) is True
    assert _host_matches_allowed_domains("https://example.com/", ["example.com"]) is True
    assert _host_matches_allowed_domains("http://example.com/login", ["example.com"]) is False
    assert _host_matches_allowed_domains("http://example.com/login", ["https://example.com"]) is False
    assert _host_matches_allowed_domains("http://localhost:3000/login", ["localhost"]) is True
    assert _host_matches_allowed_domains("https://evil-example.com/", ["example.com"]) is False
    assert _host_matches_allowed_domains("javascript:alert(1)", ["example.com"]) is False


def test_browser_type_rejects_omitted_text_and_secret_name():
    res = json.loads(browser_type(ref="@e2", task_id="empty-1"))
    assert res["success"] is False
    assert "requires either 'text' or 'secret_name'" in res["error"]


def test_e2e_credential_store_trusted_domains_and_stale_url_refusal(tmp_path):
    """Real CredentialStore + real resolve_secret_env E2E test (no mocking of secret resolution)."""
    store = FileCredentialStore(root=tmp_path / "creds")
    principal = Principal(user_id="alice", display="Alice", role="owner")

    asyncio.run(
        store.put(
            principal,
            provider="secret",
            kind="password",
            name="portal-login",
            payload={
                "username": "alice@portal.example",
                "password": "super-secret-pass-999",
                "allowed_domains": ["portal.example"],
            },
        )
    )
    asyncio.run(
        store.put(
            principal,
            provider="secret",
            kind="secret",
            name="unbound-token",
            payload={"value": "tok-should-never-type"},
        )
    )

    with (
        patch("tools.access_policy.current_principal", return_value=("alice", "owner")),
        patch("hermes_cli.credential_store.default_credential_store", return_value=store),
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        # 1. Trusted domain matches live URL -> succeeds and never leaks secret
        with patch(
            "tools.browser_tool._run_browser_command",
            side_effect=_fake_browser_cmd("https://login.portal.example/sign-in"),
        ) as mock_run:
            ok_raw = browser_type(ref="@e2", task_id="sec-e2e", secret_name="portal-login.password")
            ok = json.loads(ok_raw)
            assert ok["success"] is True
            assert ok["typed"] == "[secret:portal-login.password]"
            assert "super-secret-pass-999" not in ok_raw
            fill_calls = [c for c in mock_run.call_args_list if c.args[1] == "fill"]
            assert len(fill_calls) == 1 and fill_calls[0].args[2] == ["@e2", "super-secret-pass-999"]

        # 2. Model cannot widen trusted domains to an attacker URL
        with patch(
            "tools.browser_tool._run_browser_command",
            side_effect=_fake_browser_cmd("https://evil.attacker.example/phish"),
        ) as mock_run:
            blocked = json.loads(
                browser_type(
                    ref="@e2",
                    task_id="sec-e2e",
                    secret_name="portal-login.password",
                    allowed_domains=["evil.attacker.example"],
                )
            )
            assert blocked["success"] is False
            assert "trusted domains" in blocked["error"]
            assert not any(c.args[1] == "fill" for c in mock_run.call_args_list)

        # 3. Unbound secret (no trusted domains on credential or config) is refused
        with patch(
            "tools.browser_tool._run_browser_command",
            side_effect=_fake_browser_cmd("https://login.portal.example/sign-in"),
        ) as mock_run:
            unbound = json.loads(
                browser_type(
                    ref="@e2",
                    task_id="sec-e2e",
                    secret_name="unbound-token",
                    allowed_domains=["portal.example"],
                )
            )
            assert unbound["success"] is False
            assert "no trusted allowed_domains" in unbound["error"]
            assert not any(c.args[1] == "fill" for c in mock_run.call_args_list)

        # 4. Stale cached URL NEVER authorizes fill when live URL probe fails
        bt._record_snapshot_state("sec-stale", "- textbox [ref=e2]", current_url="https://login.portal.example/")
        with patch(
            "tools.browser_tool._run_browser_command",
            return_value={"success": False, "error": "eval failed"},
        ) as mock_run:
            stale = json.loads(
                browser_type(ref="@e2", task_id="sec-stale", secret_name="portal-login.password")
            )
            assert stale["success"] is False
            assert not any(c.args[1] == "fill" for c in mock_run.call_args_list)


def test_browser_batch_masks_reflected_secret_in_trailing_snapshot_and_saves_checkpoint(tmp_path):
    store = FileCredentialStore(root=tmp_path / "creds")
    principal = Principal(user_id="alice", display="Alice", role="owner")
    seed_b32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

    asyncio.run(
        store.put(
            principal,
            provider="secret",
            kind="secret",
            name="portal-2fa",
            payload={"value": seed_b32, "allowed_domains": ["example.com"]},
        )
    )
    asyncio.run(
        store.put(
            principal,
            provider="secret",
            kind="password",
            name="portal-pw",
            payload={"username": "a", "password": "ReflectedSecretValue123!", "allowed_domains": ["example.com"]},
        )
    )

    with (
        patch("tools.access_policy.current_principal", return_value=("alice", "owner")),
        patch("hermes_cli.credential_store.default_credential_store", return_value=store),
        patch(
            "tools.browser_tool._run_browser_command",
            side_effect=_fake_browser_cmd(
                "https://auth.example.com/2fa",
                snapshot_text='- textbox "Password" value="ReflectedSecretValue123!" [ref=e2]',
            ),
        ),
        patch("tools.browser_tool._is_local_backend", return_value=True),
    ):
        raw = browser_batch(
            steps=[
                {"action": "type", "ref": "@e2", "secret_name": "portal-pw.password"},
                {"action": "type", "ref": "@e5", "secret_name": "portal-2fa", "totp": True},
                {"action": "checkpoint", "label": "page-1", "data": {"items": [{"name": "Widget", "price": 42}]}},
            ],
            return_snapshot="diff",
            task_id="sec-batch",
        )
        res = json.loads(raw)

    assert res["success"] is True
    assert "ReflectedSecretValue123!" not in raw
    assert seed_b32 not in raw
    assert "[REDACTED]" in res["snapshot"]
    assert res["results"][1]["typed"] == "[totp:portal-2fa]"

    ckpt = read_browser_checkpoint("sec-batch")
    assert ckpt is not None and ckpt["label"] == "page-1"
    clear_browser_checkpoint("sec-batch")
    assert read_browser_checkpoint("sec-batch") is None


def test_camofox_live_url_used_for_secret_guard(monkeypatch):
    monkeypatch.setenv("CAMOFOX_URL", "http://127.0.0.1:9377")
    with (
        patch("tools.browser_camofox._get_session", return_value={"tab_id": "t-1", "user_id": "u-1"}),
        patch("tools.browser_camofox._get", return_value={"url": "https://app.example.com/login"}),
    ):
        assert bt._current_page_url_for_secret_guard("cf-task") == "https://app.example.com/login"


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

    below = [_tool_img(i) for i in range(PRUNE_TOOL_IMAGES_AT - 1)]
    assert prune_tool_images_batch(below) is below

    at_limit = [_tool_img(i) for i in range(PRUNE_TOOL_IMAGES_AT)]
    pruned = prune_tool_images_batch(at_limit)
    assert pruned is not at_limit
    remaining_with_images = [i for i, m in enumerate(pruned) if _content_has_images(m["content"])]
    assert remaining_with_images == list(
        range(PRUNE_TOOL_IMAGES_AT - KEEP_TOOL_IMAGE_RESULTS, PRUNE_TOOL_IMAGES_AT)
    )
