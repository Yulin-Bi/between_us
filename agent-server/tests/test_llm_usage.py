"""Synthetic Chat Completions only. Exercise the same async SDK as the worker."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app import llm_usage as metrics
from app import personal_keys
from app.agents.personal_assistant import PersonalAssistantEngine
from app.config import Settings
from app.llm import build_llm


@pytest.fixture(autouse=True)
def fresh_counts(monkeypatch):
    monkeypatch.setattr(metrics, "_groups", {k: metrics._Totals() for k in ("platform", "personal", "other")})


class Fallback:
    def apply_cached(self, params):
        return params

    async def call(self, create, params, *, is_stream):
        return await create(**params)


def observed(source="platform", fallback=None):
    client = SimpleNamespace(_chat_request_fallback=fallback or Fallback())
    model = SimpleNamespace(_client=client)
    assert metrics.observe_model(model, source) is model
    metrics.observe_model(model, source)
    return client._chat_request_fallback


async def test_nonstream_counts_provider_attempts_and_never_keeps_private_payloads():
    class Retry(Fallback):
        async def call(self, create, params, *, is_stream):
            try:
                return await create(**params)
            except ValueError:
                return await create(**params)

    fallback = observed("personal", Retry())
    params = {"messages": ["text-marker"], "token": "secret-marker"}
    response = SimpleNamespace(usage=SimpleNamespace(
        prompt_tokens=30, completion_tokens=5, prompt_cache_hit_tokens=20,
        prompt_cache_miss_tokens=10, other="usage-marker",
    ))
    create = AsyncMock(side_effect=[ValueError("error-marker"), response])
    assert fallback.apply_cached(params) is params
    assert await fallback.call(create, params, is_stream=False) is response
    assert create.await_count == 2
    snapshot = metrics.usage_metrics()
    assert snapshot["personal"] == {
        "requests": 2, "streamRequests": 0, "failed": 1, "usageReported": 1, "usageMissing": 1,
        "inputTokens": 30, "outputTokens": 5, "cacheReported": 1, "cacheHitTokens": 20,
        "cacheMissTokens": 10, "cacheUnknownInputTokens": 0, "cacheHitRate": 0.6667,
    }
    assert snapshot["platform"]["requests"] == snapshot["other"]["requests"] == 0
    assert "marker" not in repr(snapshot) + repr(metrics._groups)


async def test_unreported_usage_and_zero_cache_hits_are_distinct():
    fallback = observed()
    for u in (None, {}, {"prompt_tokens": True, "completion_tokens": 3},
              {"prompt_tokens": -50, "completion_tokens": 2},
              {"prompt_tokens": 20, "completion_tokens": 3},
              {"prompt_tokens": 12, "completion_tokens": 2, "prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 9},
              {"prompt_tokens": 100, "completion_tokens": 1, "prompt_cache_hit_tokens": 101}):
        await fallback.call(AsyncMock(return_value=SimpleNamespace(usage=u)), {}, is_stream=False)
    stats = metrics.usage_metrics()["platform"]
    assert stats["requests"] == 7 and stats["usageMissing"] == 4
    assert stats["cacheHitRate"] is None and stats["cacheUnknownInputTokens"] == 132
    for u in ({"prompt_tokens": 15, "completion_tokens": 0, "prompt_tokens_details": {"cached_tokens": 0}},
              {"prompt_tokens": 10, "completion_tokens": 1, "prompt_cache_miss_tokens": 10}):
        await fallback.call(AsyncMock(return_value=SimpleNamespace(usage=u)), {}, is_stream=False)
    stats = metrics.usage_metrics()["platform"]
    assert stats["cacheHitRate"] == 0 and stats["cacheReported"] == 2 and stats["cacheMissTokens"] == 25
    assert stats["cacheUnknownInputTokens"] == 132


class Stream:
    def __init__(self, iterator):
        self.response = object()
        self.close = AsyncMock()
        self._iterator = iterator

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await anext(self._iterator)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()


async def test_cancelled_stream_propagates_and_closes():
    async def chunks():
        yield SimpleNamespace(usage=None)
        raise asyncio.CancelledError()

    raw = Stream(chunks())
    stream = await observed().call(AsyncMock(return_value=raw), {}, is_stream=True)
    assert stream.response is raw.response
    with pytest.raises(asyncio.CancelledError):
        async with stream as body:
            async for chunk in body:
                assert chunk.usage is None
    raw.close.assert_awaited_once()
    stats = metrics.usage_metrics()["platform"]
    assert stats["requests"] == stats["streamRequests"] == stats["usageMissing"] == 1


async def test_sdk_real_stream_and_nonstream_without_network(monkeypatch):
    async def send(self, request):
        payload = json.loads(request.content)
        common = dict(id="id", created=1, model="deepseek-flash")
        usage = dict(prompt_tokens=100, completion_tokens=8, total_tokens=108,
                     prompt_cache_hit_tokens=75, prompt_cache_miss_tokens=25)
        msg = {"role": "assistant", "content": "response"}
        if not payload.get("stream"):
            return httpx.Response(200, json=dict(common, object="chat.completion", usage=usage, choices=[
                {"index": 0, "message": msg, "finish_reason": "stop"},
            ]))
        assert payload["stream_options"]["include_usage"] is True
        frames = [
            dict(common, object="chat.completion.chunk", choices=[{"index": 0, "delta": msg, "finish_reason": "stop"}]),
            dict(common, object="chat.completion.chunk", choices=[], usage={**usage, "completion_tokens": 1}),
            dict(common, object="chat.completion.chunk", choices=[], usage=usage),
        ]
        content = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_model="deepseek-flash",
                        llm_api_base="https://fixture.invalid/v1", llm_api_key="fixture")
    model = build_llm(settings)
    reply = await model.invoke("question")
    assert reply.content == "response" and reply.usage_metadata.cache_read_tokens == 75
    assert "response" in [chunk.content async for chunk in model.stream("question")]
    stats = metrics.usage_metrics()["other"]
    assert stats["requests"] == stats["usageReported"] == stats["cacheReported"] == 2
    assert stats["streamRequests"] == 1 and stats["failed"] == stats["usageMissing"] == 0
    assert stats["inputTokens"] == 200 and stats["outputTokens"] == 16
    assert stats["cacheHitRate"] == 0.75 and stats["cacheUnknownInputTokens"] == 0

    monkeypatch.setattr(personal_keys, "check_key", AsyncMock())
    store = personal_keys.TicketStore()
    ticket = await store.issue(b"owner", b"sk-synthetic-ticket-no-production-key")
    own = personal_keys.PersonalModel(store, b"owner", ticket["ticket"])
    engine = PersonalAssistantEngine(settings, None, SimpleNamespace(vector_backend="synthetic"))
    for source, personal in (("platform", None), ("personal", own)):
        turn = engine.stream_turn(
            user_id=source, access_token="test", request_id="request", lease_token="lease",
            session_id=source, history=[], confirmed_memories=[], message="question", personal_model=personal,
        )
        events = [event async for event in turn]
        assert events[-1]["result"].answer == "response"
        assert "cacheHitTokens" not in repr(events)
        stats = metrics.usage_metrics()[source]
        assert stats["requests"] == stats["streamRequests"] == stats["usageReported"] == 1
        assert stats["inputTokens"] == 100 and stats["outputTokens"] == 8
        assert stats["cacheHitTokens"] == 75 and stats["cacheMissTokens"] == 25
    assert metrics.usage_metrics()["other"]["requests"] == 2
