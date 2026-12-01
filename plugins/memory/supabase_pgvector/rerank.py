"""Optional local reranker — a ``/rerank`` route on the embedding service.

``suggest_joins`` scores its embedding-shortlisted join candidates with a
reranker when one is deployed, falling back to an LLM pick when it is not —
so this client shares :mod:`.embedding`'s service pattern and its
absent-means-degrade contract rather than adding a second provider role.

Wire format (kept as trivial as ``/embed`` so the same small server can host
both routes)::

    POST <endpoint>/rerank  {"query": "...", "documents": ["..."], "model": "..."}
    200                     {"scores": [0.97, 0.12, ...]}

One ``memory.rerank`` block in ``config.yaml`` selects it::

    memory:
      rerank:
        provider: local_http
        endpoint: http://127.0.0.1:8791   # defaults to memory.embedding's
        model: BAAI/bge-reranker-v2-m3
        timeout_seconds: 20

No ``memory.rerank`` block means no reranker — callers degrade, never break.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from plugins.memory.supabase_pgvector.embedding import (
    _embedding_settings,
    _http_error_detail,
)


class RerankServiceError(RuntimeError):
    """The configured rerank service could not score the documents."""


class LocalHttpReranker:
    """Scores ``(query, document)`` pairs via an HTTP rerank service."""

    def __init__(
        self,
        *,
        endpoint: str,
        model: str,
        timeout_seconds: float = 20.0,
    ) -> None:
        if not str(endpoint or "").strip():
            raise ValueError("Rerank endpoint is required for local_http")
        self._endpoint = str(endpoint).rstrip("/")
        self._model = str(model or "")
        self._timeout = float(timeout_seconds)

    @property
    def model(self) -> str:
        return self._model

    @property
    def model_id(self) -> str:
        return self._model or "local_http"

    def rerank(self, query: str, documents: List[str]) -> List[float]:
        """A score per document, same order — higher is more relevant."""
        if not documents:
            return []
        payload = json.dumps({
            "query": str(query or ""),
            "documents": list(documents),
            "model": self._model,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{self._endpoint}/rerank",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RerankServiceError(
                f"rerank service at {self._endpoint} refused the request "
                f"with HTTP {exc.code}: {_http_error_detail(exc)}"
            ) from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise RerankServiceError(
                f"rerank service at {self._endpoint} is unreachable or "
                f"returned a non-JSON body: {exc}"
            ) from exc
        scores = body.get("scores")
        if not isinstance(scores, list) or len(scores) != len(documents):
            raise RerankServiceError(
                f"rerank service returned {type(scores).__name__} for "
                f"{len(documents)} documents; expected a list of {len(documents)} scores"
            )
        return [float(s) for s in scores]


def get_reranker(
    config: Optional[Dict[str, Any]] = None,
) -> Optional[LocalHttpReranker]:
    """The reranker selected by ``memory.rerank`` in ``config.yaml``, or None.

    Absent config is a normal state — a deployment without the ``/rerank``
    route simply leaves ``suggest_joins`` on its LLM fallback. An unknown
    provider is a configuration error, like ``memory.embedding``'s.
    """
    memory = (config or {}).get("memory")
    settings = memory.get("rerank") if isinstance(memory, dict) else None
    if not isinstance(settings, dict):
        return None
    provider = str(settings.get("provider") or "").strip().lower()
    if provider in ("", "none"):
        return None
    if provider == "local_http":
        return LocalHttpReranker(
            endpoint=str(
                settings.get("endpoint")
                or _embedding_settings(config).get("endpoint")
                or "http://127.0.0.1:8791"
            ),
            model=str(settings.get("model") or ""),
            timeout_seconds=float(settings.get("timeout_seconds") or 20.0),
        )
    raise ValueError(
        f"Unknown memory.rerank.provider {provider!r}. Expected 'none' or 'local_http'."
    )
