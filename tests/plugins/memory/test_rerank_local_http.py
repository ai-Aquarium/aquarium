"""The optional local reranker for ``suggest_joins`` (auto-ontology Phase 2).

Same contract as ``test_embedding_local_http.py``: absent config means no
reranker (callers degrade to the LLM pick), and the HTTP path is exercised
against a real loopback server rather than a mocked ``urlopen``.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

import pytest

from plugins.memory.supabase_pgvector.rerank import (
    LocalHttpReranker,
    RerankServiceError,
    get_reranker,
)


class _StubRerankServer:
    """Minimal stand-in for the ``/rerank`` route on the embedding service."""

    def __init__(self, *, status: int = 200, body: Optional[Dict[str, Any]] = None):
        self.status = status
        self.body = body
        self.requests: List[Dict[str, Any]] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                stub.requests.append(payload)
                out = stub.body or {
                    "scores": [
                        0.9 - i * 0.1
                        for i in range(len(payload.get("documents") or []))
                    ]
                }
                data = json.dumps(out).encode("utf-8")
                self.send_response(stub.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_StubRerankServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_no_configured_reranker_means_none():
    for config in ({}, {"memory": {}}, {"memory": {"rerank": {"provider": "none"}}}):
        assert get_reranker(config=config) is None


def test_local_http_selected_and_endpoint_falls_back_to_embeddings():
    reranker = get_reranker(
        config={
            "memory": {
                "rerank": {
                    "provider": "local_http",
                    "endpoint": "http://127.0.0.1:9999/",
                    "model": "BAAI/bge-reranker-v2-m3",
                }
            }
        }
    )
    assert isinstance(reranker, LocalHttpReranker)
    assert reranker.model == "BAAI/bge-reranker-v2-m3"
    # one model server: memory.rerank defaults to memory.embedding's endpoint
    fallback = get_reranker(
        config={
            "memory": {
                "embedding": {"endpoint": "http://127.0.0.1:8791"},
                "rerank": {"provider": "local_http", "model": "m"},
            }
        }
    )
    assert fallback._endpoint == "http://127.0.0.1:8791"


def test_unknown_provider_fails_loudly():
    with pytest.raises(ValueError, match="Unknown memory.rerank.provider"):
        get_reranker(config={"memory": {"rerank": {"provider": "cohere"}}})


def test_reranks_over_http_sending_query_documents_and_model():
    with _StubRerankServer() as server:
        reranker = LocalHttpReranker(endpoint=server.endpoint, model="m")
        scores = reranker.rerank("customer id", ["customers.id", "orders.total"])
        assert scores == [0.9, 0.8]
        assert server.requests[-1] == {
            "query": "customer id",
            "documents": ["customers.id", "orders.total"],
            "model": "m",
        }
        assert reranker.rerank("q", []) == []


def test_a_short_score_list_is_refused():
    with _StubRerankServer(body={"scores": [0.5]}) as server:
        reranker = LocalHttpReranker(endpoint=server.endpoint, model="m")
        with pytest.raises(RerankServiceError, match="expected a list of 2 scores"):
            reranker.rerank("q", ["a", "b"])


def test_an_unreachable_service_raises_not_a_silent_zero():
    with _StubRerankServer() as server:
        endpoint = server.endpoint
    reranker = LocalHttpReranker(endpoint=endpoint, model="m", timeout_seconds=2)
    with pytest.raises(RerankServiceError, match="unreachable"):
        reranker.rerank("q", ["a"])
