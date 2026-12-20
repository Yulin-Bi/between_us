"""Bound async ledger embedding attempts without retaining provider bodies or user data."""
from __future__ import annotations

import asyncio
from collections import deque
from email.utils import parsedate_to_datetime
from math import isfinite
from time import monotonic, time
from typing import Any

import openai
from openjiuwen.core.retrieval.common.callbacks import BaseCallback
from openjiuwen.core.retrieval.embedding.openai_embedding import OpenAIEmbedding
from openjiuwen.core.retrieval.embedding.utils import parse_base64_embedding

# Written and sampled on the Agent event loop. Only counts and elapsed time.
_totals = dict(requests=0, documents=0, queries=0, retries=0, rateLimited=0,
               cooldownBlocked=0, failed=0, elapsedMs=0, usageReported=0, inputTokens=0)
_seconds: deque[list[int]] = deque(maxlen=60)
_RETRY_WAIT_SECONDS = 2.0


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


class EmbeddingUnavailable(RuntimeError):
    """A safe failure for lexical fallback or unacknowledged vector tickets."""


class LedgerEmbedding(OpenAIEmbedding):
    def __init__(self, **kwargs: Any):
        # openJiuwen loops max_retries times while OpenAI retries that many
        # *additional* times. Give the sync path one attempt and own async retries.
        super().__init__(max_retries=0, **kwargs)
        self.max_retries = 1
        self._cooldown_until = 0.0
        self._retry_lock = asyncio.Lock()

    async def _get_embeddings(self, text: str | list[str], **kwargs: Any) -> list[list[float]]:
        query = isinstance(text, str)
        n = 1 if query else len(text)
        kwargs.pop("callback_cls", None)
        if self.matryoshka_dimension and kwargs.get("dimensions") is None:
            kwargs["dimensions"] = self.dimension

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
                vectors = [parse_base64_embedding(row.embedding) if isinstance(row.embedding, str)
                           else row.embedding for row in rows]
                if any(len(v) != kwargs.get("dimensions", self.dimension)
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

    async def embed_documents(
        self, texts: list[str], batch_size: int | None = None, **kwargs: Any
    ) -> list[list[float]]:
        texts = self.validate_embed_docs(texts, kwargs)
        size = min(batch_size or self.max_batch_size, self.max_batch_size)
        if size < 1:
            raise ValueError("invalid embedding batch size")
        starts = list(range(0, len(texts), size))
        callback = kwargs.get("callback_cls", BaseCallback)(seq=starts)

        async def batch(i: int) -> list[list[float]]:
            async with self.limiter:
                chunk = texts[i:i + size]
                result = await self._get_embeddings(chunk, **kwargs)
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
