"""Process lifetime Chat Completions counts. Keep only integers from provider usage.

Observe each create attempt inside openJiuwen's parameter fallback. The SDK
uses max_retries=0. No global client, request, credential or callback changes.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Literal, NamedTuple, get_args


StructuredTask = Literal["mediation", "alignment", "memoReview", "emotionReview", "combinedReview", "advice", "care", "memory", "other"]
_CHAT = ("platform", "personal")


class _Tokens(NamedTuple):
    prompt: int
    completion: int
    hit: int | None


def _field(obj, key):
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _valid(n):
    return type(n) is int and n >= 0


def _length_limited(response) -> bool:
    choices = _field(response, "choices")
    return isinstance(choices, (list, tuple)) and any(_field(c, "finish_reason") == "length" for c in choices)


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
    truncated: int = 0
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


_groups = {key: _Totals() for key in (*_CHAT, *get_args(StructuredTask))}


def task_usage_metrics() -> dict[str, dict[str, int | float | None]]:
    """Fixed task labels only. Truncated responses can include billable usage."""
    return {key: {**counts.snapshot(), "truncated": counts.truncated} for key, counts in _groups.items()}


def usage_metrics() -> dict[str, dict[str, int | float | None]]:
    """Missing includes in-flight, interrupted and failed attempts without token counts."""
    # Preserve the three original billing groups and compute their cache ratio
    # from raw token counts. No duplicate counters along the hot path.
    other = _Totals()
    for task, counts in _groups.items():
        if task not in _CHAT:
            for f in fields(_Totals):
                setattr(other, f.name, getattr(other, f.name) + getattr(counts, f.name))
    return {**{key: _groups[key].snapshot() for key in _CHAT}, "other": other.snapshot()}


def model_truncated(model) -> bool:
    """Read the completion flag only on this turn's model, never on the HTTP pool."""
    adapter = getattr(getattr(model, "_client", None), "_chat_request_fallback", None)
    return isinstance(adapter, _ObservedRequests) and adapter.truncated


class _ObservedStream:
    """Pass through AsyncStream frames and lifecycle. Usage frames are cumulative."""

    def __init__(self, stream, observer: _ObservedRequests):
        self._stream = stream
        self._observer = observer
        self._counts = observer._counts
        self._truncated = False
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
        # A usage-only frame can arrive *after* finish_reason. Keep draining.
        if not self._truncated and _length_limited(chunk):
            self._truncated = True
            self._observer.record_truncation()
        current = _tokens(chunk)
        if current is not None:
            if self._last is not None:
                self._counts.add(self._last, -1)
            self._counts.add(current)
            self._last = current
        return chunk


class _ObservedRequests:
    def __init__(self, fallback, counts: _Totals, *, structured: bool):
        self._fallback = fallback
        self._counts = counts
        self._structured = structured
        self.truncated = False

    def record_truncation(self):
        self.truncated = True
        self._counts.truncated += 1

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
                return _ObservedStream(result, self)
            tokens = _tokens(result)
            if tokens is not None:
                counts.add(tokens)
            return result

        result = await self._fallback.call(attempt, params, is_stream=is_stream)
        if not is_stream and _length_limited(result):
            self.record_truncation()
            # Usage is final. Reject before an SDK parser can make a partial
            # batch look complete, outside the parameter fallback retry path.
            if self._structured or params.get("response_format"):
                raise RuntimeError("MODEL_OUTPUT_TRUNCATED")
        return result


def observe_model(model, source: Literal["platform", "personal"] | StructuredTask):
    """Wrap only this model's Chat Completions adapter, never its shared HTTP pool."""
    client = getattr(model, "_client", None)
    fallback = getattr(client, "_chat_request_fallback", None)
    if fallback is not None and not isinstance(fallback, _ObservedRequests):
        client._chat_request_fallback = _ObservedRequests(
            fallback, _groups[source], structured=source not in (*_CHAT, "other")
        )
    return model
