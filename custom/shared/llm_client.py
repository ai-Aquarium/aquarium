"""Shared chat-completion helper for custom messaging/triage scripts.

Uses OpenCode Go as primary when ``OPENCODE_GO_API_KEY`` is set in the
environment, and automatically falls back to DeepSeek (``DEEPSEEK_API_KEY``)
on any error or when ``OPENCODE_GO_API_KEY`` is not configured.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_OPENCODE_GO_URL = "https://opencode.ai/zen/go/v1/chat/completions"
DEFAULT_OPENCODE_GO_MODEL = "deepseek-v4.1-flash"
DEFAULT_DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _resolve_opencode_url() -> str:
    base = (os.environ.get("OPENCODE_GO_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return DEFAULT_OPENCODE_GO_URL
    parsed = urlparse(base)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS
    ):
        raise ValueError("OPENCODE_GO_BASE_URL must use https:// for remote hosts")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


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
    timeout: int = 30,
    log_prefix: str = "[llm]",
    session_id: Optional[str] = None,
) -> Optional[str]:
    """Send a chat completion using OpenCode Go primary with DeepSeek fallback."""
    opencode_key = (os.environ.get("OPENCODE_GO_API_KEY") or "").strip()
    deepseek_key = (
        deepseek_api_key
        if deepseek_api_key is not None
        else os.environ.get("DEEPSEEK_API_KEY", "")
    ).strip()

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
