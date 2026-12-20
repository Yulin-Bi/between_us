"""Exercise the real SDK against a synthetic HTTP transport. No external model calls."""
import asyncio
from collections import deque
import json
from types import SimpleNamespace

import httpx
import pytest

from app import embedding
from app.config import Settings
from app.embedding import EmbeddingUnavailable
from app.llm import build_embedding, embedding_batch_size, embedding_metrics
from app.memory.dual_domain import DualDomainMemoryService

_MARKER = "synthetic-private-input"


def test_batch_size_only_changes_for_the_supported_host_and_model():
    def size(url, model="text-embedding-v3"):
        return embedding_batch_size(SimpleNamespace(embedding_api_base=url, embedding_model=model))

    base = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert size(base) == size(base + "/embeddings") == 10
    assert size(base, "other") == 8
    assert size("https://dashscope.aliyuncs.com.test/v1") == 8
    assert size("https://example.test/dashscope.aliyuncs.com") == 8
    assert embedding_batch_size(SimpleNamespace()) == 8


def success(values):
    return httpx.Response(200, json={
        "model": "text-embedding-v3", "object": "list",
        "usage": {"prompt_tokens": 2, "total_tokens": 2},
        "data": [{"index": i, "object": "embedding", "embedding": vec} for i, vec in values],
    })


def failure(status=429, delay="0.03"):
    return httpx.Response(status, headers={"Retry-After": delay}, json={
        "error": {"message": _MARKER, "type": "test"},
    })


@pytest.fixture
async def api(monkeypatch):
    monkeypatch.setattr(embedding, "_totals", dict.fromkeys(embedding._totals, 0))
    monkeypatch.setattr(embedding, "_seconds", deque(maxlen=60))
    settings = Settings(
        _env_file=None, embedding_api_key="synthetic-key", embedding_model="text-embedding-v3",
        embedding_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1", embedding_dim=2,
    )
    _, client = build_embedding(settings)
    mock = SimpleNamespace(client=client, calls=[], settings=settings)

    async def send(request):
        data = json.loads(request.content)
        assert data["dimensions"] == 2
        mock.calls.append(data["input"])
        return await mock.handler(data["input"])

    await client.async_client.close()
    client.async_client = client.async_client.with_options(
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(send))
    )
    try:
        yield mock
    finally:
        await client.async_client.close()
        client.client.close()


async def test_splits_at_ten_and_reassembles_reversed_responses_in_input_order(api):
    async def handler(items):
        return success(reversed([(i, [float(v), 1.0]) for i, v in enumerate(items)]))

    api.handler = handler
    result = await api.client.embed_documents([str(i) for i in range(21)])
    assert [v[0] for v in result] == list(range(21))
    assert sorted(map(len, api.calls)) == [1, 10, 10]
    assert embedding_metrics()["documents"] == 21
    assert embedding_metrics()["requests"] == 3
    assert embedding.embedding_usage_metrics() == {
        "requests": 3, "usageReported": 3, "usageMissing": 0, "inputTokens": 6,
    }


@pytest.mark.parametrize("status", [400, 401, 403, 429, 503])
async def test_permanent_errors_stop_and_transient_errors_can_only_retry_once(api, status, caplog):
    async def handler(items):
        return failure(status)

    api.handler = handler
    with pytest.raises(EmbeddingUnavailable) as exc:
        await api.client.embed_documents([_MARKER])
    expected = 2 if status in (429, 503) else 1
    stats = embedding_metrics()
    assert len(api.calls) == stats["failed"] == stats["requests"] == expected
    assert stats["retries"] == expected - 1
    assert stats["rateLimited"] == (expected if status == 429 else 0)
    assert _MARKER not in caplog.text + str(exc.value) + repr(stats)


async def test_short_retry_succeeds_and_respects_retry_after(api):
    async def handler(items):
        return failure() if len(api.calls) == 1 else success([(0, [1, 2])])

    api.handler = handler
    started = asyncio.get_running_loop().time()
    assert await api.client.embed_documents(["example"]) == [[1, 2]]
    assert asyncio.get_running_loop().time() - started >= 0.03
    assert len(api.calls) == embedding_metrics()["documents"] == 2
    assert embedding.embedding_usage_metrics() == {
        "requests": 2, "usageReported": 1, "usageMissing": 1, "inputTokens": 2,
    }


async def test_rejected_vector_can_still_be_billable_and_unknown_usage_is_not_zero(api):
    async def handler(_items):
        if len(api.calls) == 1:
            return success([(0, [1])])
        body = success([(0, [1, 2])]).json()
        body.pop("usage")
        return httpx.Response(200, json=body)

    api.handler = handler
    with pytest.raises(EmbeddingUnavailable):
        await api.client.embed_documents([_MARKER])
    assert await api.client.embed_query(_MARKER) == [1, 2]
    assert embedding.embedding_usage_metrics() == {
        "requests": 2, "usageReported": 1, "usageMissing": 1, "inputTokens": 2,
    }


async def test_later_shard_extends_cooldown_without_losing_the_first_retry(api):
    both_sent = asyncio.Event()
    deadlines = []

    async def handler(items):
        if api.calls.count(items) == 1:
            if len(api.calls) == 2:
                both_sent.set()
            await both_sent.wait()
            if items == ["two"]:
                await asyncio.sleep(0.015)
            deadlines.append(asyncio.get_running_loop().time() + 0.04)
            return failure(delay="0.04")
        assert asyncio.get_running_loop().time() >= max(deadlines)
        return success([(0, [1, 2])])

    api.handler = handler
    result = await api.client.embed_documents(["one", "two"], batch_size=1)
    assert result == [[1, 2], [1, 2]]
    assert len(api.calls) == 4
    assert embedding_metrics()["retries"] == embedding_metrics()["rateLimited"] == 2


async def test_slow_retry_cannot_make_another_batch_queue_indefinitely(api, monkeypatch):
    monkeypatch.setattr(embedding, "_RETRY_WAIT_SECONDS", 0.10)
    retry_started = asyncio.Event()
    release = asyncio.Event()

    async def handler(items):
        if api.calls.count(items) == 1:
            return failure(503, "0.01")
        retry_started.set()
        await release.wait()
        return success([(0, [1, 2])])

    api.handler = handler
    first = asyncio.create_task(api.client.embed_documents(["one"]))
    await asyncio.wait_for(retry_started.wait(), 1)
    try:
        with pytest.raises(EmbeddingUnavailable, match="retry wait expired"):
            await asyncio.wait_for(api.client.embed_documents(["two"]), 1)
        assert api.calls.count(["two"]) == 1
    finally:
        release.set()
        assert await first == [[1, 2]]


async def test_blank_text_does_not_shift_other_vectors(api):
    with pytest.raises(Exception, match="empty"):
        await api.client.embed_documents(["one", "  ", "two"])
    assert not api.calls


async def test_query_uses_lexical_fallback_and_cools_documents_without_sending(api, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(embedding, "monotonic", lambda: clock[0])

    async def handler(items):
        return failure(delay="90") if len(api.calls) == 1 else success([(0, [1, 2])])

    api.handler = handler
    svc = DualDomainMemoryService(api.settings)
    svc._embedder = api.client
    svc._vector_store = object()
    recalled = await svc.recall_for_chat(
        query="weekend walk", user_id="a",
        confirmed_memories=[dict(id="one", content="weekend walk")],
    )
    assert [r.mem_id for r in recalled] == ["one"]
    assert len(api.calls) == 1
    assert embedding_metrics()["requestsLast60s"] == embedding_metrics()["rateLimitedLast60s"] == 1
    clock[0] += 60
    with pytest.raises(EmbeddingUnavailable):
        await api.client.embed_documents(["example"])
    snapshot = embedding_metrics()
    assert snapshot["queries"] == snapshot["cooldownBlocked"] == snapshot["requests"] == 1
    assert snapshot["requestsLast60s"] == snapshot["rateLimitedLast60s"] == 0
    clock[0] += 30
    assert await api.client.embed_documents(["example"]) == [[1, 2]]
    assert len(api.calls) == 2
    assert snapshot["requests"] == 1


@pytest.mark.parametrize("rows", [
    [(0, [1, 2])],
    [(0, [1, 2]), (0, [3, 4])],
    [(0, [1, 2]), (2, [3, 4])],
    [(0, [1, 2]), (1, [3])],
])
async def test_partial_duplicate_or_invalid_vectors_fail_the_whole_batch(api, rows):
    async def handler(items):
        return success(rows)

    api.handler = handler
    with pytest.raises(EmbeddingUnavailable):
        await api.client.embed_documents(["one", "two"])
    assert len(api.calls) == 1


async def test_failure_stops_sibling_batches_and_cancellation_is_transparent(api):
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def handler(items):
        if items == ["fail"]:
            await started.wait()
            return failure(400)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    api.handler = handler
    with pytest.raises(EmbeddingUnavailable):
        await api.client.embed_documents(["waiting", "fail"], batch_size=1)
    assert stopped.is_set()
    started.clear()
    stopped.clear()
    task = asyncio.create_task(api.client.embed_documents(["waiting"]))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()
    assert embedding_metrics()["failed"] == 1
    assert len(api.calls) == 3
