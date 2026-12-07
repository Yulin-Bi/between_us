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
async def test_in_memory_base_vector_store_implements_openjiuwen_contract() -> None:
    from openjiuwen.core.foundation.store.base_vector_store import BaseVectorStore

    store = InMemoryBaseVectorStore()
    assert isinstance(store, BaseVectorStore)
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
