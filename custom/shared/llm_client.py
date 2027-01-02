"""Shared chat-completion helper for custom messaging/triage scripts.

Uses a 3-tier fallback chain matching core Hermes triage:
1. Alibaba Token Plan (``ALIBABA_CODING_PLAN_API_KEY``) when configured
2. OpenCode Go (``OPENCODE_GO_API_KEY``) when configured
3. DeepSeek API (``DEEPSEEK_API_KEY``) as last resort
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_ALIBABA_URL = (
    "https://token-plan.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions"
)
DEFAULT_ALIBABA_MODEL = "deepseek-v4.1-flash"
DEFAULT_OPENCODE_GO_URL = "https://opencode.ai/zen/go/v1/chat/completions"
DEFAULT_OPENCODE_GO_MODEL = "deepseek-v4.1-flash"
DEFAULT_DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _resolve_completions_url(env_var: str, default_url: str) -> str:
    base = (os.environ.get(env_var) or "").strip().rstrip("/")
    if not base:
        return default_url
    parsed = urlparse(base)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS
    ):
        raise ValueError(f"{env_var} must use https:// for remote hosts")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _resolve_alibaba_url() -> str:
    return _resolve_completions_url("ALIBABA_CODING_PLAN_BASE_URL", DEFAULT_ALIBABA_URL)


def _resolve_opencode_url() -> str:
    return _resolve_completions_url("OPENCODE_GO_BASE_URL", DEFAULT_OPENCODE_GO_URL)


def _post_completion(
    url: str,
    api_key: str,
    payload: Dict[str, Any],
    *,
    timeout: int,
    extra_headers: Optional[Dict[str, str]] = None,
) -> str:
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "hermes-agent/1.0",
    }
    if extra_headers:
        headers.update(extra_headers)
    req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    resp = urlopen(req, timeout=timeout)
    data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def _validate_content(
    content: Any,
    response_format: Optional[Dict[str, Any]],
) -> str:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Empty completion content")
    if isinstance(response_format, dict) and response_format.get("type") == "json_object":
        json.loads(content)
    return content


def chat_completion(
    messages: List[Dict[str, Any]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 2000,
    response_format: Optional[Dict[str, Any]] = None,
    deepseek_model: str = DEFAULT_DEEPSEEK_MODEL,
    deepseek_url: Optional[str] = None,
    deepseek_api_key: Optional[str] = None,
    opencode_model: Optional[str] = None,
    alibaba_model: Optional[str] = None,
    timeout: int = 30,
    log_prefix: str = "[llm]",
    session_id: Optional[str] = None,
) -> Optional[str]:
    """Send a chat completion using Alibaba Token Plan → OpenCode Go → DeepSeek."""
    alibaba_key = (os.environ.get("ALIBABA_CODING_PLAN_API_KEY") or "").strip()
    opencode_key = (os.environ.get("OPENCODE_GO_API_KEY") or "").strip()
    deepseek_key = (
        deepseek_api_key
        if deepseek_api_key is not None
        else os.environ.get("DEEPSEEK_API_KEY", "")
    ).strip()

    if alibaba_key:
        ali_model = alibaba_model or DEFAULT_ALIBABA_MODEL
        ali_payload: Dict[str, Any] = {
            "model": ali_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            ali_payload["response_format"] = response_format
        try:
            content = _post_completion(
                _resolve_alibaba_url(),
                alibaba_key,
                ali_payload,
                timeout=timeout,
            )
            return _validate_content(content, response_format)
        except Exception as exc:
            next_tier = "OpenCode Go" if opencode_key else "DeepSeek"
            print(f"{log_prefix} Alibaba Token Plan API error (falling back to {next_tier}): {exc}")

    if opencode_key:
        oc_model = opencode_model or DEFAULT_OPENCODE_GO_MODEL
        payload: Dict[str, Any] = {
            "model": oc_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            payload["response_format"] = response_format
        try:
            content = _post_completion(
                _resolve_opencode_url(),
                opencode_key,
                payload,
                timeout=timeout,
                extra_headers={"x-opencode-session": session_id or f"custom-{uuid.uuid4().hex[:12]}"},
            )
            return _validate_content(content, response_format)
        except Exception as exc:
            print(f"{log_prefix} OpenCode Go API error (falling back to DeepSeek): {exc}")

    ds_url = deepseek_url or DEFAULT_DEEPSEEK_URL
    ds_payload: Dict[str, Any] = {
        "model": deepseek_model or DEFAULT_DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if response_format is not None:
        ds_payload["response_format"] = response_format

    try:
        return _post_completion(
            ds_url,
            deepseek_key,
            ds_payload,
            timeout=timeout,
        )
    except Exception as exc:
        print(f"{log_prefix} DeepSeek API error: {exc}")
        return None
