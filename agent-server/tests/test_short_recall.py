"""Short, ambiguous and incomplete queries through the authorized recall path."""

from unittest.mock import AsyncMock

import pytest

from app.agents.personal_assistant import _memory_evidence
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.relevance import agreement_bonus, recall_topic, semantic_query


@pytest.mark.parametrize("query,topic", [
    ("你还记得我家门牌号吗？", "我家门牌号"), ("我之前提过的快递", "快递"),
    ("我以前提过多少次想学游泳？", "学游泳"), ("健身房 地点", "健身房 地点"),
    ("B-502", "B-502"), ("冷萃", "冷萃"),
])
def test_topic_preserves_identifiers_and_conditions(query, topic):
    assert recall_topic(query) == topic


@pytest.mark.parametrize("term", ["!", "………", "a", "琴", "A2", "12", "地点", "那件事"])
def test_avoid_pointless_embedding_calls(term):
    assert not semantic_query(term)


def service():
    svc = DualDomainMemoryService(Settings(
        _env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3",
    ))
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1., 0.]
    svc._vector_store = AsyncMock()
    return svc


@pytest.mark.asyncio
async def test_short_topic_and_missing_number_are_independent():
    svc = service()
    body = "好几次提起想学弹钢琴"
    svc._vector_store.rank_ledger.return_value = [
        ("ledger:mine", body, 0.71), ("ledger:other", "他每周学琴两次", 0.99),
        ("ledger:stale", "她上过三次课", 0.95),
    ]
    rows = [
        {"id": "mine", "content": body, "owner_id": "u"},
        {"id": "other", "content": "他每周学琴两次", "owner_id": "x"},
        {"id": "stale", "content": "已经更正"},
    ]
    hits = await svc.recall_for_chat(query="学琴", user_id="u", confirmed_memories=rows,
                                     evidence_question="我说过几次想学琴？")
    assert [m.content for m in hits if m.score >= 0.25] == [body]
    assert "数值" in _memory_evidence(hits[0])["evidence_limit"]
    assert "evidence_limit" not in hits[0].to_dict()
    svc._embedder.embed_query.assert_awaited_once()
    direct = await svc.recall_for_chat(query="我说过几次想学琴？", user_id="u", confirmed_memories=rows)
    assert not any(m.score >= 0.25 for m in direct)


@pytest.mark.asyncio
async def test_unbound_attribute_does_not_choose_a_place_or_leak_other_scope():
    svc = service()
    rows = [
        {"id": "gym", "content": "周五健身房在南街"},
        {"id": "bus", "content": "地点改为北站"},
        {"id": "theirs", "scope_type": "shared", "relationship_id": "s", "content": "健身房在西街"},
    ]
    hits = await svc.recall_for_chat(query="地点", user_id="u", confirmed_memories=rows)
    assert not any(m.score >= 0.25 for m in hits)
    svc._embedder.embed_query.assert_not_awaited()
    svc._vector_store.rank_ledger.return_value = [("ledger:gym", rows[0]["content"], 0.42)]
    hits = await svc.recall_for_chat(query="健身房 地点", user_id="u", confirmed_memories=rows)
    assert [m.mem_id for m in hits if m.score >= 0.25] == ["gym"]


@pytest.mark.asyncio
async def test_both_signals_break_close_ties_and_measurement_precedes_context():
    svc = service()
    rows = [{"id": "a", "content": "我一般早上在楼下训练身体"},
            {"id": "b", "content": "健身房营业到很晚"}]
    svc._vector_store.rank_ledger.return_value = [
        ("ledger:a", rows[0]["content"], 0.76), ("ledger:b", rows[1]["content"], 0.75),
    ]
    result = await svc.recall_for_chat(query="健身房", user_id="u", confirmed_memories=rows)
    assert result[0].mem_id == "b"
    assert result[0].score == 0.75
    rows.append({"id": "c", "content": "健身房早上七点开门"})
    result = await svc.recall_for_chat(query="健身房", user_id="u", confirmed_memories=rows,
                                        evidence_question="健身房几点开门？")
    assert result[0].mem_id == "c"
    assert not result[0].evidence_limit and result[1].evidence_limit


def test_reciprocal_ranks_are_independent_of_input_order():
    words = {"a": 0.31, "b": 0.31, "c": 0.5}
    meanings = {"b": 0.7, "a": 0.7, "z": 0.8}
    bonus = agreement_bonus(words, meanings)
    assert set(bonus) == {"a", "b"}
    assert 0 < bonus["a"] == bonus["b"] <= 0.04
