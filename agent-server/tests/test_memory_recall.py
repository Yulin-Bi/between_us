from datetime import datetime, timedelta, timezone

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService, lexical_overlap_score, recency_decay
from app.memory.pgvector_adapter import InMemoryBaseVectorStore


@pytest.mark.asyncio
async def test_query_aware_recall_ranks_relevant_memory_above_irrelevant_newer_one() -> None:
    svc = DualDomainMemoryService(Settings())
    now = datetime.now(timezone.utc)
    older = (now - timedelta(days=5)).isoformat()
    newest = now.isoformat()

    memories = [
        {"id": "p1", "kind": "preference", "content": "情绪不好时更希望先被倾听，不要急着讲道理", "updated_at": older},
        {"id": "m1", "kind": "inferred", "content": "周末喜欢去公园散步和买手冲咖啡", "updated_at": newest},
        {"id": "m2", "kind": "inferred", "content": "连续加班熬夜后容易焦虑失眠，需要提前放慢节奏", "updated_at": older},
        {"id": "s1", "kind": "shared_fact", "content": "每次争执超过十分钟就先暂停散步再聊", "updated_at": older},
    ]

    recalled = await svc.recall_for_chat(
        query="最近连续加班好焦虑，晚上有点失眠怎么办",
        user_id="u1",
        relationship_id="r1",
        confirmed_memories=memories,
        top_k=3,
    )
    ids = [m.mem_id for m in recalled]
    assert "p1" in ids  # user preferences always preserved
    # Non-preference top result must be the sleep/overtime memory, NOT the irrelevant newer coffee memory!
    non_prefs = [m.mem_id for m in recalled if m.domain != "personal_preference"]
    assert non_prefs[0] == "m2"


def test_recency_decay_bounds_and_monotonicity() -> None:
    now = datetime.now(timezone.utc)
    fresh = recency_decay(now)
    month_old = recency_decay(now - timedelta(days=45))
    year_old = recency_decay(now - timedelta(days=365))
    assert fresh > month_old > year_old >= 0.25
    assert lexical_overlap_score("加班焦虑", "最近加班很焦虑") > 0.4


@pytest.mark.asyncio
async def test_in_memory_base_vector_store_is_native_async_without_legacy_base_class() -> None:
    from openjiuwen.core.foundation.store.base_vector_store import BaseVectorStore

    store = InMemoryBaseVectorStore()
    assert not isinstance(store, BaseVectorStore)
    await store.create_collection("memories", {"fields": []})
    assert await store.collection_exists("memories") is True
    await store.add_docs(
        "memories",
        [
            {"id": "a", "embedding": [1.0, 0.0], "text": "喜欢散步", "scope_id": "personal:u1"},
            {"id": "b", "embedding": [0.0, 1.0], "text": "讨厌熬夜", "scope_id": "personal:u2"},
        ],
    )
    hits = await store.search(
        "memories",
        query_vector=[0.95, 0.05],
        vector_field="embedding",
        top_k=5,
        filters={"scope_id": "personal:u1"},
    )
    assert len(hits) == 1
    assert hits[0].fields["id"] == "a"


@pytest.mark.asyncio
async def test_recall_blocks_revoked_or_archived_vectors_immediately() -> None:
    """Even if a stale vector still exists in pgvector, recall_for_chat drops it with 0ms lag."""
    from unittest.mock import AsyncMock

    settings = Settings(_env_file=None, embedding_api_key="test-key")
    svc = DualDomainMemoryService(settings)
    store = InMemoryBaseVectorStore()
    await store.create_collection(svc._SEMANTIC_COLLECTION, {"fields": []})
    await store.add_docs(
        svc._SEMANTIC_COLLECTION,
        [
            {
                "id": "ledger:mem-revoked",
                "embedding": [1.0, 0.0],
                "content": "这是一条刚刚被用户遗忘的敏感记忆",
                "scope_id": "personal:u1",
                "user_id": "u1",
            },
            {
                "id": "ledger:mem-active",
                "embedding": [0.99, 0.01],
                "content": "喜欢晚上去江边慢跑放松心情",
                "scope_id": "personal:u1",
                "user_id": "u1",
            },
        ],
    )
    embedder = AsyncMock()
    embedder.embed_query = AsyncMock(return_value=[1.0, 0.0])
    svc._vector_store = store
    svc._embedder = embedder
    svc._vector_backend = "in_memory_vector"

    recalled = await svc.recall_for_chat(
        query="晚上怎么放松心情比较好",
        user_id="u1",
        relationship_id=None,
        confirmed_memories=[
            {"id": "mem-active", "kind": "inferred", "content": "喜欢晚上去江边慢跑放松心情"}
        ],
        top_k=5,
    )
    texts = [m.content for m in recalled]
    assert any("江边慢跑" in t for t in texts)
    assert not any("遗忘的敏感记忆" in t for t in texts)

    corrected = "现在喜欢晚上看书放松心情"
    recalled = await svc.recall_for_chat(
        query="晚上怎么放松心情比较好",
        user_id="u1",
        confirmed_memories=[{"id": "mem-active", "kind": "inferred", "content": corrected}],
    )
    assert [entry.content for entry in recalled] == [corrected]


@pytest.mark.asyncio
async def test_fetch_all_confirmed_memories_paginates_without_truncation() -> None:
    from unittest.mock import AsyncMock
    from app.workers.background import fetch_all_confirmed_memories_for_vectors

    sb = AsyncMock()
    sb.rpc_as_admin = AsyncMock(
        side_effect=[
            [{"id": "m1", "content": "a"}, {"id": "m2", "content": "b"}],
            [{"id": "m3", "content": "c"}],
        ]
    )
    items, complete = await fetch_all_confirmed_memories_for_vectors(sb, page_size=2, max_pages=5)
    assert complete is True
    assert [i["id"] for i in items] == ["m1", "m2", "m3"]
    assert sb.rpc_as_admin.await_count == 2
