"""Synthetic, offline checks for scoring already-authorized memories."""
from datetime import datetime, timedelta, timezone
from math import sqrt
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService, lexical_overlap_score, recency_decay
from app.memory.pgvector_adapter import InMemoryBaseVectorStore
from app.memory.relevance import lexical_relevance, rank_score, semantic_threshold


def test_cosine_cutoff_is_model_specific():
    assert semantic_threshold("text-embedding-v3") == 0.65
    assert semantic_threshold("BAAI/bge-m3") == 0.48
    assert semantic_threshold("unmeasured") == 0.48


@pytest.mark.parametrize("has_vector,threshold", [(True, 0.55), (False, 0.28)])
def test_lexical_gate_is_inclusive_but_weak_overlap_is_not_a_match(has_vector, threshold):
    def score(overlap):
        return lexical_relevance("加班失眠", "工作太忙睡不着", overlap, has_vector=has_vector)

    assert score(threshold - 0.0001) < 0.25 <= score(threshold)
    assert score(0) < 0.25
    assert score(float("nan")) < 0.25


@pytest.mark.parametrize("has_vector", [True, False])
def test_complete_phrase_can_match_in_a_long_note(has_vector):
    text = "我上次和朋友约好星期六到公园野餐，想带上家里刚烤好的面包和冷萃咖啡"
    overlap = lexical_overlap_score("冷萃", text)
    assert overlap < 0.28
    assert lexical_relevance("冷萃", text, overlap, has_vector=has_vector) >= 0.25
    for fragment in ("冷", "冷，", "！。", ""):
        assert lexical_relevance(fragment, fragment + text, 0.03, has_vector=has_vector) < 0.25


def test_older_strong_match_beats_weaker_new_one_but_equal_matches_prefer_recent():
    now = datetime.now(timezone.utc)
    ages = (0, 45, 75, 90, 180, 365)
    ranks = [rank_score(0.80, recency_decay(now - timedelta(days=t))) for t in ages]
    assert ranks == sorted(ranks, reverse=True)
    assert ranks[0] > ranks[1] > ranks[-1] > rank_score(0.75, 1.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [0, 45, 75, 90, 180, 365])
async def test_age_does_not_veto_relevant_authorized_rows(days):
    settings = Settings(_env_file=None, embedding_model="text-embedding-v3")
    svc = DualDomainMemoryService(settings)
    dated = datetime.now(timezone.utc) - timedelta(days=days)
    text = "喝冰滴冷萃咖啡会让我胃酸过多"
    rows = [{"id": "cold", "content": text, "updated_at": dated.isoformat()}]
    hits = await svc.recall_for_chat(query="冷萃", user_id="u", confirmed_memories=rows)
    assert hits[0].score == pytest.approx(
        lexical_relevance("冷萃", text, lexical_overlap_score("冷萃", text), has_vector=False)
    )


@pytest.mark.asyncio
async def test_shared_fact_after_a_year_beats_recent_distractors_and_ignores_other_spaces():
    svc = DualDomainMemoryService(Settings(_env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3"))
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1.0, 0.0]
    store = svc._vector_store = InMemoryBaseVectorStore()
    now = datetime.now(timezone.utc)
    rows = []
    docs = []
    for ident, space, days, cosine in [("new", "r", 0, 0.71), ("old", "r", 365, 0.8),
                                       ("weak", "r", 0, 0.64), ("elsewhere", "x", 0, 1.0)]:
        text = "一起散步时需要暂停讨论的约定 " + ident
        rows.append({"id": ident, "content": text, "scope_type": "shared", "relationship_id": space,
                     "updated_at": (now - timedelta(days=days)).isoformat()})
        docs.append({"id": "ledger:" + ident, "content": text, "scope_id": "shared:" + space,
                     "embedding": [cosine, sqrt(1.0 - cosine ** 2)]})
    await store.add_docs(svc._SEMANTIC_COLLECTION, docs)
    hits = await svc.recall_for_chat(query="闹矛盾怎么办", user_id="u", relationship_id="r", confirmed_memories=rows)
    assert [m.mem_id for m in hits if m.score >= 0.25] == ["old", "new"]
    svc._embedder.embed_query.assert_awaited_once()


@pytest.mark.parametrize("question,missing,known", [
    ("每周上几次钢琴课", "钢琴课在周末", "钢琴课每周两次"),
    ("约好在几点去跳舞", "喜欢周三去跳舞", "晚上八点半一起去跳舞"),
    ("去年买相机花了多少钱", "相机带了两块电池", "相机花了约三千元"),
    ("旅行时各付多少钱", "带一块电池", "费用分摊，我付三成"),
    ("猫咪今年几岁", "猫咪爱吃鱼肉", "猫咪今年三岁"),
    ("手机的存储容量多大", "手机买了两年", "我买了256GB的手机"),
    ("烤箱预热到多少度", "烤箱预热十分钟", "烤箱预热到180度"),
])
async def test_similar_topic_cannot_substitute_for_missing_measurement(question, missing, known):
    svc = DualDomainMemoryService(Settings(_env_file=None, embedding_api_key="fixture", embedding_model="text-embedding-v3"))
    svc._embedder = AsyncMock()
    svc._embedder.embed_query.return_value = [1., 0.]
    svc._vector_store = AsyncMock()
    svc._vector_store.rank_ledger.return_value = [
        ("ledger:topic", missing, 0.84), ("ledger:fact", known, 0.80),
    ]
    hits = await svc.recall_for_chat(query=question, user_id="owner", confirmed_memories=[
        {"id": "topic", "content": missing}, {"id": "fact", "content": known},
    ])
    assert [m.mem_id for m in hits if m.score >= 0.25] == ["fact"]


def test_do_not_drop_partial_evidence_for_mixed_questions():
    from app.memory.relevance import required_measurement

    assert required_measurement("几点出门，车票多少钱？") is None
    assert required_measurement("关于音乐课，给我几点建议") is None
