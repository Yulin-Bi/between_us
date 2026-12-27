"""Native async cloud cross-encoder reranker supporting Cohere and DashScope dialects.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/reranker/reranker_impl/api_reranker.py
- jiuwen_memory/retrieval/retriever_impl/pipeline_retriever.py:_truncate_rerank_inputs

知间 2C4G & privacy constraints:
- Strictly native `async` reusing a single `httpx.AsyncClient` (NEVER sync `httpx.Client`).
- Zero heavy local models (`torch` / `FlagEmbedding` / BGE forbidden).
- Hard `timeout_s` (default 3.0s) enforced at both httpx and `asyncio.timeout` boundaries.
- Any missing config, timeout, network, HTTP, or malformed JSON error degrades cleanly to
  `RerankResult(scores=[], calibrated=False)` without raising or leaking PII/secrets in logs.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_MAX_QUERY_CHARS = 1500
_DEFAULT_MAX_DOC_CHARS = 1500
_DEFAULT_MAX_DOCS = 24
_DEFAULT_MAX_TOTAL_CHARS = 24_000


def _cohere_body(model: str, query: str, docs: list[str]) -> dict[str, Any]:
    return {
        "model": model,
        "query": query,
        "documents": docs,
        "top_n": len(docs),
    }


def _dashscope_body(model: str, query: str, docs: list[str]) -> dict[str, Any]:
    return {
        "model": model,
        "input": {"query": query, "documents": docs},
        "parameters": {"return_documents": False, "top_n": len(docs)},
    }


def _cohere_results(data: Any) -> Any:
    return data.get("results") if isinstance(data, dict) else None


def _dashscope_results(data: Any) -> Any:
    if not isinstance(data, dict):
        return None
    output = data.get("output")
    return output.get("results") if isinstance(output, dict) else None


_DIALECTS: dict[str, dict[str, Any]] = {
    "cohere": {
        "path": "/rerank",
        "body": _cohere_body,
        "results": _cohere_results,
    },
    "dashscope": {
        "path": "/services/rerank/text-rerank/text-rerank",
        "body": _dashscope_body,
        "results": _dashscope_results,
    },
}


@dataclass(frozen=True, slots=True)
class RerankResult:
    """Outcome of a single async cloud rerank call."""

    scores: tuple[float, ...]
    calibrated: bool
    dialect: str = "cohere"
    error_type: str = ""
    reason: str = ""


class AsyncAPIReranker:
    """Native async multi-dialect cloud reranker with hard timeout and graceful degradation."""

    def __init__(
        self,
        *,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        dialect: str = "cohere",
        timeout_s: float = 3.0,
        max_query_chars: int = _DEFAULT_MAX_QUERY_CHARS,
        max_doc_chars: int = _DEFAULT_MAX_DOC_CHARS,
        max_docs: int = _DEFAULT_MAX_DOCS,
        max_total_chars: int = _DEFAULT_MAX_TOTAL_CHARS,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = (api_key or "").strip()
        self._model = (model or "").strip()
        raw_dialect = (dialect or "cohere").strip().lower()
        self._dialect_valid = raw_dialect in _DIALECTS
        self._dialect = raw_dialect if self._dialect_valid else "cohere"
        self._spec = _DIALECTS[self._dialect]
        self._timeout_s = max(0.1, float(timeout_s))
        self._max_query_chars = max(16, int(max_query_chars))
        self._max_doc_chars = max(16, int(max_doc_chars))
        self._max_docs = max(1, int(max_docs))
        self._max_total_chars = max(256, int(max_total_chars))
        self._client: httpx.AsyncClient | None = client
        self._owns_client = client is None

    @property
    def dialect(self) -> str:
        return self._dialect

    @property
    def configured(self) -> bool:
        return bool(self._dialect_valid and self._base_url and self._api_key and self._model)

    def _endpoint_url(self) -> str:
        path = str(self._spec["path"])
        if self._base_url.endswith(path):
            return self._base_url
        return f"{self._base_url}{path}"

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout_s, connect=min(self._timeout_s, 2.0)),
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8, keepalive_expiry=15.0),
            )
            self._owns_client = True
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    def _prepare_docs(self, documents: Sequence[str]) -> tuple[list[int], list[str]]:
        """Filter blank texts and apply per-doc & total-char truncation guardrails."""
        valid_indices: list[int] = []
        raw_docs: list[str] = []
        for idx, text in enumerate(documents[: self._max_docs]):
            if isinstance(text, str):
                cleaned = text.strip()
                if cleaned:
                    valid_indices.append(idx)
                    raw_docs.append(cleaned[: self._max_doc_chars])
        if not raw_docs:
            return [], []

        total_chars = sum(len(d) for d in raw_docs)
        if total_chars > self._max_total_chars:
            per_doc_cap = max(64, self._max_total_chars // len(raw_docs))
            raw_docs = [d[:per_doc_cap] for d in raw_docs]
        return valid_indices, raw_docs

    async def rerank(self, query: str, documents: Sequence[str]) -> RerankResult:
        """Score candidate documents against `query` in input order, degrading safely on any error."""
        if not self.configured:
            reason = "invalid_dialect" if not self._dialect_valid else "not_configured"
            return RerankResult(scores=(), calibrated=False, dialect=self._dialect, reason=reason)
        if not documents:
            return RerankResult(scores=(), calibrated=False, dialect=self._dialect, reason="empty_documents")

        q_clean = (query or "").strip()[: self._max_query_chars]
        if not q_clean:
            return RerankResult(scores=(), calibrated=False, dialect=self._dialect, reason="empty_query")

        valid_indices, payload_docs = self._prepare_docs(documents)
        if not payload_docs:
            return RerankResult(scores=(), calibrated=False, dialect=self._dialect, reason="all_blank_documents")

        build_body: Callable[[str, str, list[str]], dict[str, Any]] = self._spec["body"]
        extract_results: Callable[[Any], Any] = self._spec["results"]
        url = self._endpoint_url()
        body = build_body(self._model, q_clean, payload_docs)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        try:
            client = self._get_client()
            async with asyncio.timeout(self._timeout_s):
                resp = await client.post(url, headers=headers, json=body, timeout=self._timeout_s)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            err_name = type(exc).__name__
            logger.warning("AsyncAPIReranker(%s) degraded (%s)", self._dialect, err_name)
            return RerankResult(
                scores=(),
                calibrated=False,
                dialect=self._dialect,
                error_type=err_name,
                reason="request_failed",
            )

        raw_results = extract_results(data)
        if not isinstance(raw_results, list):
            logger.warning("AsyncAPIReranker(%s) degraded (InvalidRerankResponse)", self._dialect)
            return RerankResult(
                scores=(),
                calibrated=False,
                dialect=self._dialect,
                error_type="InvalidRerankResponse",
                reason="invalid_response",
            )

        scores = [0.0] * len(documents)
        valid_hits = 0
        for entry in raw_results:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("index")
            raw_score = entry.get("relevance_score")
            if (
                isinstance(idx, int)
                and not isinstance(idx, bool)
                and 0 <= idx < len(payload_docs)
                and isinstance(raw_score, (int, float))
                and not isinstance(raw_score, bool)
            ):
                val = float(raw_score)
                if math.isfinite(val):
                    scores[valid_indices[idx]] = max(0.0, min(1.0, val))
                    valid_hits += 1

        if valid_hits == 0:
            logger.warning("AsyncAPIReranker(%s) degraded (EmptyRerankScores)", self._dialect)
            return RerankResult(
                scores=(),
                calibrated=False,
                dialect=self._dialect,
                error_type="EmptyRerankScores",
                reason="empty_scores",
            )

        return RerankResult(
            scores=tuple(scores),
            calibrated=True,
            dialect=self._dialect,
        )
