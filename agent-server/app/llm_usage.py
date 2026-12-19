"""Process lifetime Chat Completions counts. Keep only integers from provider usage.

Observe each create attempt inside openJiuwen's parameter fallback. The SDK
uses max_retries=0. No global client, request, credential or callback changes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NamedTuple


class _Tokens(NamedTuple):
    prompt: int
    completion: int
    hit: int | None


def _field(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _valid(n):
    return type(n) is int and n >= 0


def _tokens(response) -> _Tokens | None:
    usage = _field(response, "usage")
    if usage is None:
        return None
    prompt, completion = _field(usage, "prompt_tokens"), _field(usage, "completion_tokens")
    if not _valid(prompt) or not _valid(completion):
        return None
    hit = _field(usage, "prompt_cache_hit_tokens")
    miss = _field(usage, "prompt_cache_miss_tokens")
    if hit is None:
        hit = _field(_field(usage, "prompt_tokens_details"), "cached_tokens")
    if hit is None and _valid(miss):
        hit = prompt - miss
    if (not _valid(hit) or hit > prompt
            or (miss is not None and (not _valid(miss) or hit + miss != prompt))):
        hit = None
    return _Tokens(prompt, completion, hit)


@dataclass(slots=True)
class _Totals:
    requests: int = 0
    streams: int = 0
    failed: int = 0
    reported: int = 0
    prompt: int = 0
    completion: int = 0
    cached: int = 0
    hit: int = 0
    miss: int = 0

    def add(self, tokens: _Tokens, sign: int = 1) -> None:
        self.reported += sign
        self.prompt += sign * tokens.prompt
        self.completion += sign * tokens.completion
        if tokens.hit is not None:
            self.cached += sign
            self.hit += sign * tokens.hit
            self.miss += sign * (tokens.prompt - tokens.hit)

    def snapshot(self):
        known = self.hit + self.miss
        return {
            "requests": self.requests, "streamRequests": self.streams, "failed": self.failed,
            "usageReported": self.reported, "usageMissing": self.requests - self.reported,
            "inputTokens": self.prompt, "outputTokens": self.completion,
            "cacheReported": self.cached, "cacheHitTokens": self.hit, "cacheMissTokens": self.miss,
            "cacheUnknownInputTokens": self.prompt - known,
            "cacheHitRate": round(self.hit / known, 4) if known else None,
        }


_groups = {key: _Totals() for key in ("platform", "personal", "other")}


def usage_metrics() -> dict[str, dict[str, int | float | None]]:
    """Missing includes in-flight, interrupted and failed attempts without token counts."""
    return {key: counts.snapshot() for key, counts in _groups.items()}


class _ObservedStream:
    """Pass through AsyncStream frames and lifecycle. Usage frames are cumulative."""

    def __init__(self, stream, counts: _Totals):
        self._stream = stream
        self._counts = counts
        self._last: _Tokens | None = None

    def __getattr__(self, name):
        return getattr(self._stream, name)

    async def __aenter__(self):
        await self._stream.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._stream.__aexit__(*args)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            chunk = await anext(self._stream)
        except StopAsyncIteration:
            raise
        except Exception:
            self._counts.failed += 1
            raise
        current = _tokens(chunk)
        if current is not None:
            if self._last is not None:
                self._counts.add(self._last, -1)
            self._counts.add(current)
            self._last = current
        return chunk


class _ObservedRequests:
    def __init__(self, fallback, counts: _Totals):
        self._fallback = fallback
        self._counts = counts

    def apply_cached(self, params):
        return self._fallback.apply_cached(params)

    async def call(self, create, params, *, is_stream):
        counts = self._counts

        async def attempt(**kwargs):
            counts.requests += 1
            counts.streams += int(is_stream)
            try:
                result = await create(**kwargs)
            except Exception:
                counts.failed += 1
                raise
            if is_stream:
                return _ObservedStream(result, counts)
            tokens = _tokens(result)
            if tokens is not None:
                counts.add(tokens)
            return result

        return await self._fallback.call(attempt, params, is_stream=is_stream)


def observe_model(model, source: Literal["platform", "personal", "other"]):
    """Wrap only this model's Chat Completions adapter, never its shared HTTP pool."""
    client = getattr(model, "_client", None)
    fallback = getattr(client, "_chat_request_fallback", None)
    if fallback is not None and not isinstance(fallback, _ObservedRequests):
        client._chat_request_fallback = _ObservedRequests(fallback, _groups[source])
    return model
