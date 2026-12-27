"""Native async ledger embedding client without legacy openJiuwen OpenAIEmbedding coupling.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/embedder/embedder_impl/openai_embedder.py (_supports_dimensions)

Preserves all 知间 safety & resilience invariants:
- Native `openai.AsyncOpenAI` only (zero synchronous `openai.OpenAI` client).
- Bounded 429 shared cooldown lock (`_RETRY_WAIT_SECONDS`), one retry max on transient doc errors.
- Strict `row.index == i` ordering & length verification (prevents cross-user vector misalignment).
- Dimension + `isfinite` validation + base64 float32 decoding.
- Provider-reported `usage.prompt_tokens` metrics without retaining provider error bodies or PII.
- Matryoshka `dimensions` parameter only sent for models known to support it (`text-embedding-3*`,
  `text-embedding-v[3-9]*`), preventing 400 errors on third-party models like `BAAI/bge-m3`.
"""
from __future__ import annotations

import asyncio
import base64
from collections import deque
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from math import isfinite
import re
import struct
from time import monotonic, time
from typing import Any

import httpx
import openai

# Written and sampled on the Agent event loop. Only counts and elapsed time.
_totals = dict(requests=0, documents=0, queries=0, retries=0, rateLimited=0,
               cooldownBlocked=0, failed=0, elapsedMs=0, usageReported=0, inputTokens=0)
_seconds: deque[list[int]] = deque(maxlen=60)
_RETRY_WAIT_SECONDS = 2.0
_MATRYOSHKA_MODEL_RE = re.compile(r"(?:text-embedding-3|text-embedding-v[3-9])", re.IGNORECASE)


def _second() -> list[int]:
    now = int(monotonic())
    if not _seconds or _seconds[-1][0] != now:
        _seconds.append([now, 0, 0])
    return _seconds[-1]


def embedding_metrics() -> dict[str, int]:
    cutoff = int(monotonic()) - 60
    return {
        **{k: v for k, v in _totals.items() if k not in ("usageReported", "inputTokens")},
        "requestsLast60s": sum(x[1] for x in _seconds if x[0] > cutoff),
        "rateLimitedLast60s": sum(x[2] for x in _seconds if x[0] > cutoff),
    }


def embedding_usage_metrics() -> dict[str, int]:
    """Provider-reported prompt counts per attempt, not estimates from document lengths."""
    return {
        "requests": _totals["requests"],
        "usageReported": _totals["usageReported"],
        "usageMissing": _totals["requests"] - _totals["usageReported"],
        "inputTokens": _totals["inputTokens"],
    }


def _retry_after(exc: openai.APIStatusError) -> float:
    headers = exc.response.headers
    for key, scale in (("retry-after-ms", 0.001), ("retry-after", 1)):
        raw = headers.get(key)
        if not raw:
            continue
        try:
            seconds = float(raw) * scale
        except ValueError:
            try:
                seconds = parsedate_to_datetime(raw).timestamp() - time()
            except (TypeError, ValueError, OverflowError, OSError):
                continue
        if isfinite(seconds) and seconds > 0:
            return seconds
    return 0.5


def _parse_base64_embedding(raw: str) -> list[float]:
    try:
        payload = base64.b64decode(raw, validate=True)
    except Exception:
        raise EmbeddingUnavailable("invalid base64 embedding") from None
    if not payload or len(payload) % 4 != 0:
        raise EmbeddingUnavailable("invalid base64 embedding")
    count = len(payload) // 4
    return list(struct.unpack(f"<{count}f", payload))


def _normalize_base_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if cleaned.endswith("/embeddings"):
        cleaned = cleaned[: -len("/embeddings")].rstrip("/")
    return cleaned


@dataclass(frozen=True, slots=True)
class EmbeddingEndpointConfig:
    """Lightweight immutable configuration for OpenAI-compatible async embedding endpoints."""

    model_name: str
    base_url: str
    api_key: str


class EmbeddingUnavailable(RuntimeError):
    """A safe failure for lexical fallback or unacknowledged vector tickets."""


class AsyncLedgerEmbedding:
    """Native asynchronous OpenAI-compatible embedding client for 知间's memory ledger."""

    def __init__(
        self,
        *,
        model_name: str = "",
        base_url: str = "",
        api_key: str = "",
        config: Any | None = None,
        dimension: int = 1024,
        max_batch_size: int = 8,
        max_concurrent: int = 4,
        timeout: float = 30.0,
        verify: bool = True,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if config is not None:
            model_name = model_name or str(getattr(config, "model_name", "") or "")
            base_url = base_url or str(getattr(config, "base_url", "") or "")
            api_key = api_key or str(getattr(config, "api_key", "") or "")
        self.model_name = model_name.strip()
        self.base_url = _normalize_base_url(base_url)
        self.api_key = api_key
        self.dimension = int(dimension)
        self.max_batch_size = max(1, int(max_batch_size))
        self.timeout = float(timeout)
        self.max_retries = 1
        self.limiter = asyncio.Semaphore(max(1, int(max_concurrent)))
        self._cooldown_until = 0.0
        self._retry_lock = asyncio.Lock()

        client_kwargs: dict[str, Any] = {
            "api_key": self.api_key,
            "timeout": self.timeout,
            "max_retries": 0,
        }
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        if http_client is not None:
            client_kwargs["http_client"] = http_client
        elif not verify:
            client_kwargs["http_client"] = httpx.AsyncClient(verify=False)
        self.async_client = openai.AsyncOpenAI(**client_kwargs)

    @staticmethod
    def _supports_dimensions(model_name: str | None = None) -> bool:
        """Return True only for models known to support Matryoshka `dimensions` API parameter."""
        name = (model_name or "").strip()
        return bool(_MATRYOSHKA_MODEL_RE.search(name))

    @property
    def supports_dimensions(self) -> bool:
        return self._supports_dimensions(self.model_name)

    async def aclose(self) -> None:
        await self.async_client.close()

    @staticmethod
    def validate_embed_docs(texts: list[str], kwargs: dict[str, Any] | None = None) -> list[str]:
        """Reject empty lists or blank strings before batching to prevent index shifts."""
        del kwargs
        if not isinstance(texts, list) or not texts:
            raise ValueError("embedding input list cannot be empty")
        for idx, item in enumerate(texts):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"embedding document at index {idx} cannot be empty")
        return texts

    async def _get_embeddings(self, text: str | list[str], **kwargs: Any) -> list[list[float]]:
        query = isinstance(text, str)
        n = 1 if query else len(text)
        kwargs.pop("callback_cls", None)
        if self._supports_dimensions(self.model_name) and kwargs.get("dimensions") is None:
            kwargs["dimensions"] = self.dimension

        expected_dim = kwargs.get("dimensions", self.dimension)

        async def send(retry: bool) -> list[list[float]]:
            if monotonic() < self._cooldown_until:
                _totals["cooldownBlocked"] += 1
                raise EmbeddingUnavailable("embedding cooldown")
            started = monotonic()
            _totals["requests"] += 1
            _totals["queries" if query else "documents"] += n
            _totals["retries"] += int(retry)
            _second()[1] += 1
            try:
                response = await self.async_client.embeddings.create(
                    input=text, model=self.model_name, timeout=self.timeout, **kwargs
                )
                # The provider may charge even for a vector rejected below.
                tokens = getattr(getattr(response, "usage", None), "prompt_tokens", None)
                if type(tokens) is int and tokens >= 0:
                    _totals["usageReported"] += 1
                    _totals["inputTokens"] += tokens
                # Never shift vectors onto another owner's text on a short or
                # misindexed response, including at a boundary between batches.
                rows = sorted(response.data, key=lambda row: row.index)
                if len(rows) != n or any(type(row.index) is not int or row.index != i
                                         for i, row in enumerate(rows)):
                    raise EmbeddingUnavailable("invalid embedding indices")
                vectors = [_parse_base64_embedding(row.embedding) if isinstance(row.embedding, str)
                           else row.embedding for row in rows]
                if any(len(v) != expected_dim
                       or not all(map(isfinite, v)) for v in vectors):
                    raise EmbeddingUnavailable("invalid embedding vector")
                return vectors
            except Exception as exc:
                _totals["failed"] += 1
                status = exc.status_code if isinstance(exc, openai.APIStatusError) else 0
                delay = _retry_after(exc) if status else 0.5
                if status == 429:
                    _totals["rateLimited"] += 1
                    _second()[2] += 1
                    self._cooldown_until = max(self._cooldown_until, monotonic() + delay)
                transient = (status in (408, 429) or status >= 500 or
                             (isinstance(exc, openai.APIConnectionError)
                              and not isinstance(exc, openai.APITimeoutError)))
                if retry or query or not transient or delay > 1:
                    raise EmbeddingUnavailable("embedding unavailable") from None
            finally:
                _totals["elapsedMs"] += round((monotonic() - started) * 1000)
            # A later shard can extend the shared cooldown while this one
            # sleeps. Recheck inside the lock and bound the whole queue wait,
            # without replacing the SDK's HTTP timeout after admission.
            try:
                async with asyncio.timeout(_RETRY_WAIT_SECONDS) as budget:
                    await asyncio.sleep(delay)
                    async with self._retry_lock:
                        while (remaining := self._cooldown_until - monotonic()) > 0:
                            await asyncio.sleep(remaining)
                        budget.reschedule(None)
                        return await send(True)
            except TimeoutError:
                _totals["cooldownBlocked"] += 1
                raise EmbeddingUnavailable("embedding retry wait expired") from None

        return await send(False)

    async def embed_query(self, text: str, **kwargs: Any) -> list[float]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("embedding query cannot be empty")
        vectors = await self._get_embeddings(text, **kwargs)
        return vectors[0]

    async def embed_documents(
        self, texts: list[str], batch_size: int | None = None, **kwargs: Any
    ) -> list[list[float]]:
        texts = self.validate_embed_docs(texts, kwargs)
        size = min(batch_size or self.max_batch_size, self.max_batch_size)
        if size < 1:
            raise ValueError("invalid embedding batch size")
        starts = list(range(0, len(texts), size))
        callback_cls = kwargs.get("callback_cls")
        callback = callback_cls(seq=starts) if callable(callback_cls) else None

        async def batch(i: int) -> list[list[float]]:
            async with self.limiter:
                chunk = texts[i:i + size]
                result = await self._get_embeddings(chunk, **kwargs)
                if callback is not None:
                    callback(start_idx=i, end_idx=i + size, batch=chunk)
                return result

        # gather() alone leaves sibling batches retrying after failure.
        tasks = [asyncio.create_task(batch(i)) for i in starts]
        try:
            results = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        return [v for group in results for v in group]


# Compatibility alias retained for existing callers & tests.
LedgerEmbedding = AsyncLedgerEmbedding
