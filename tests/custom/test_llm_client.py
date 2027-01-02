"""Tests for custom.shared.llm_client (Alibaba Token Plan → OpenCode Go → DeepSeek)."""

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

_CUSTOM_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "custom",
)
if _CUSTOM_DIR not in sys.path:
    sys.path.insert(0, _CUSTOM_DIR)

from shared import llm_client  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_llm_env(monkeypatch):
    for var in (
        "ALIBABA_CODING_PLAN_API_KEY",
        "ALIBABA_CODING_PLAN_BASE_URL",
        "OPENCODE_GO_API_KEY",
        "OPENCODE_GO_BASE_URL",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


def _mock_response(content: str) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = json.dumps(
        {"choices": [{"message": {"content": content}}]}
    ).encode("utf-8")
    return resp


def test_alibaba_primary_succeeds_without_calling_fallbacks(monkeypatch):
    monkeypatch.setenv("ALIBABA_CODING_PLAN_API_KEY", "ali-key")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode())))
        return _mock_response('{"ok": true}')

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion(
            [{"role": "user", "content": "hi"}],
            response_format={"type": "json_object"},
        )

    assert out == '{"ok": true}'
    assert len(calls) == 1
    url, headers, payload = calls[0]
    assert url == llm_client.DEFAULT_ALIBABA_URL
    assert headers["Authorization"] == "Bearer ali-key"
    assert headers["User-agent"] == "hermes-agent/1.0"
    assert payload["model"] == llm_client.DEFAULT_ALIBABA_MODEL
    assert payload["response_format"] == {"type": "json_object"}


def test_alibaba_failure_falls_back_to_opencode_then_deepseek(monkeypatch):
    monkeypatch.setenv("ALIBABA_CODING_PLAN_API_KEY", "ali-key")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode())))
        if len(calls) == 1:
            raise RuntimeError("alibaba 429")
        if len(calls) == 2:
            raise RuntimeError("opencode 503")
        return _mock_response("from-deepseek")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "from-deepseek"
    assert [c[0] for c in calls] == [
        llm_client.DEFAULT_ALIBABA_URL,
        llm_client.DEFAULT_OPENCODE_GO_URL,
        llm_client.DEFAULT_DEEPSEEK_URL,
    ]
    assert calls[0][1]["Authorization"] == "Bearer ali-key"
    assert calls[1][1]["Authorization"] == "Bearer oc-key"
    assert calls[2][1]["Authorization"] == "Bearer ds-key"
    assert calls[2][2]["model"] == llm_client.DEFAULT_DEEPSEEK_MODEL


def test_alibaba_failure_uses_opencode_without_calling_deepseek(monkeypatch):
    monkeypatch.setenv("ALIBABA_CODING_PLAN_API_KEY", "ali-key")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        if len(calls) == 1:
            return _mock_response("   ")
        return _mock_response("from-opencode")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "from-opencode"
    assert calls == [llm_client.DEFAULT_ALIBABA_URL, llm_client.DEFAULT_OPENCODE_GO_URL]


def test_remote_http_alibaba_override_is_rejected_and_falls_back(monkeypatch):
    monkeypatch.setenv("ALIBABA_CODING_PLAN_API_KEY", "ali-key")
    monkeypatch.setenv("ALIBABA_CODING_PLAN_BASE_URL", "http://example.com/v1")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        return _mock_response("from-opencode")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "from-opencode"
    assert calls == [llm_client.DEFAULT_OPENCODE_GO_URL]


def test_opencode_primary_succeeds_without_calling_deepseek(monkeypatch):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.delenv("OPENCODE_GO_BASE_URL", raising=False)

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode())))
        return _mock_response('{"ok": true}')

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion(
            [{"role": "user", "content": "hi"}],
            response_format={"type": "json_object"},
        )

    assert out == '{"ok": true}'
    assert len(calls) == 1
    url, headers, payload = calls[0]
    assert url == llm_client.DEFAULT_OPENCODE_GO_URL
    assert headers["Authorization"] == "Bearer oc-key"
    assert headers["User-agent"] == "hermes-agent/1.0"
    assert headers["X-opencode-session"].startswith("custom-")
    assert payload["model"] == llm_client.DEFAULT_OPENCODE_GO_MODEL
    assert payload["response_format"] == {"type": "json_object"}


def test_opencode_failure_falls_back_to_deepseek(monkeypatch):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.delenv("OPENCODE_GO_BASE_URL", raising=False)

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode())))
        if len(calls) == 1:
            raise RuntimeError("opencode 503")
        return _mock_response("from-deepseek")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion(
            [{"role": "user", "content": "hi"}],
            deepseek_model="deepseek-chat",
        )

    assert out == "from-deepseek"
    assert len(calls) == 2
    assert calls[0][0] == llm_client.DEFAULT_OPENCODE_GO_URL
    assert calls[1][0] == llm_client.DEFAULT_DEEPSEEK_URL
    assert calls[1][1]["Authorization"] == "Bearer ds-key"
    assert calls[1][2]["model"] == "deepseek-chat"


def test_without_opencode_key_uses_deepseek_directly(monkeypatch):
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        return _mock_response("direct-deepseek")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "direct-deepseek"
    assert calls == [llm_client.DEFAULT_DEEPSEEK_URL]


def test_remote_http_opencode_override_is_rejected_and_falls_back(monkeypatch):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.setenv("OPENCODE_GO_BASE_URL", "http://example.com/v1")

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        return _mock_response("from-deepseek")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "from-deepseek"
    assert calls == [llm_client.DEFAULT_DEEPSEEK_URL]


def test_opencode_empty_content_falls_back_to_deepseek(monkeypatch):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.delenv("OPENCODE_GO_BASE_URL", raising=False)

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        if len(calls) == 1:
            return _mock_response("   ")
        return _mock_response("summary from deepseek")

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion([{"role": "user", "content": "hi"}])

    assert out == "summary from deepseek"
    assert calls == [llm_client.DEFAULT_OPENCODE_GO_URL, llm_client.DEFAULT_DEEPSEEK_URL]


def test_opencode_invalid_json_falls_back_to_deepseek(monkeypatch):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-key")
    monkeypatch.delenv("OPENCODE_GO_BASE_URL", raising=False)

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req.full_url)
        if len(calls) == 1:
            return _mock_response("not valid json")
        return _mock_response('{"ok": true}')

    with patch.object(llm_client, "urlopen", side_effect=fake_urlopen):
        out = llm_client.chat_completion(
            [{"role": "user", "content": "hi"}],
            response_format={"type": "json_object"},
        )

    assert out == '{"ok": true}'
    assert calls == [llm_client.DEFAULT_OPENCODE_GO_URL, llm_client.DEFAULT_DEEPSEEK_URL]
