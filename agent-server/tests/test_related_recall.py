"""Ranking and provenance preservation for already-authorized memories."""

from unittest.mock import AsyncMock

from app.agents.personal_assistant import _memory_evidence
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService


def setup_memory(texts, scores, *, scope="personal"):
    service = DualDomainMemoryService(Settings(
        _env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3",
    ))
    service._embedder = AsyncMock()
    service._embedder.embed_query.return_value = [1., 0.]
    service._vector_store = AsyncMock()
    rows = [{"id": str(n), "content": text, "scope_type": scope, "owner_id": "owner",
             "relationship_id": "home" if scope == "shared" else None}
            for n, text in enumerate(texts)]
    service._vector_store.rank_ledger.return_value = [
        ("ledger:" + row["id"], row["content"], score)
        for row, score in zip(rows, scores) if score is not None
    ]
    return service, dict(user_id="owner", relationship_id="home", confirmed_memories=rows)


async def test_complete_topic_and_attribute_outweigh_a_single_short_label():
    records = ["展厅", "所有消息以预约通知为准", "美育中心展厅预约可以在前一天晚上进行"]
    svc, args = setup_memory(records, [0.28, 0.35, 0.48])
    hits = await svc.recall_for_chat(query="展厅 预约", **args)
    assert hits[0].content == records[2]
    evidence = _memory_evidence(hits[0])
    assert evidence["domain"] == "personal_inferred"
    assert "source" in evidence and "evidence_limit" not in evidence


async def test_cross_domain_dedup_preserves_personal_and_shared_provenance():
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        {"id": "p1", "content": "周末去公园散步", "scope_type": "personal", "owner_id": "owner"},
        {"id": "s1", "content": "周末去公园散步", "scope_type": "shared", "relationship_id": "home"},
    ]
    hits = await svc.recall_for_chat(query="公园散步", user_id="owner", relationship_id="home", confirmed_memories=rows)
    assert {m.domain for m in hits if m.score >= 0.25} == {"personal_inferred", "shared_fact"}
