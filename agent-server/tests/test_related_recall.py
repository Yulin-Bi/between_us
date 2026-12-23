"""Ranking of already authorized evidence, with synthetic chat and direct requests."""

from unittest.mock import AsyncMock

import pytest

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
    assert not hits[0].evidence_limit


async def test_personal_subject_breaks_a_close_tie_without_erasing_other_people():
    texts = ["朋友的琴谱在桌上", "我的琴谱放在抽屉"]
    svc, args = setup_memory(texts, [0.76, 0.75])
    hits = await svc.recall_for_chat(query="琴谱", **args)
    assert [m.content for m in hits] == texts[::-1]
    assert [m.score for m in hits] == [0.75, 0.76]
    other = await svc.recall_for_chat(query="朋友的琴谱", **args)
    assert other[0].content == texts[0]

    svc, args = setup_memory(texts, [0.76, 0.75], scope="shared")
    shared = await svc.recall_for_chat(query="琴谱", **args)
    assert shared[0].content == texts[0]


@pytest.mark.parametrize("query", ["素描班 学费", "学费 素描班", "素描班 学费多少"])
async def test_amount_needs_matching_subject_even_with_strong_semantics(query):
    texts = ["游泳班学费2000元", "素描班在北馆", "下个月素描班报名需要500元"]
    svc, args = setup_memory(texts, [0.85, 0.72, 0.70])
    hits = await svc.recall_for_chat(query=query, evidence_question="素描班学费多少？", **args)
    assert hits[0].content == texts[2] and not hits[0].evidence_limit
    warnings = {m.content: _memory_evidence(m).get("evidence_limit", "") for m in hits}
    assert "对象" in warnings[texts[0]] and "数值" in warnings[texts[1]]
    svc._embedder.embed_query.assert_awaited_once()
    svc._vector_store.rank_ledger.assert_awaited_once()
    direct = await svc.recall_for_chat(query="素描班 学费多少", **args)
    assert [m.content for m in direct if m.score >= .25] == [texts[2]]


async def test_single_generic_hit_in_a_broad_query_is_not_enough():
    records = ["开学要检查设备", "翻译设备预约办理需带证件", "另外一份申请要带护照"]
    svc, args = setup_memory(records, [0.59, 0.49, 0.64])
    hits = await svc.recall_for_chat(query="会议 翻译 设备 办理 流程", **args)
    assert [m.content for m in hits if m.score >= .25] == [records[1]]


async def test_deictic_attribute_does_not_get_an_arbitrary_semantic_match():
    svc, args = setup_memory(["周三下午游泳", "我有点困"], [.78, .36])
    hits = await svc.recall_for_chat(query="那个时间", **args)
    assert not any(m.score >= .25 for m in hits)
    svc._embedder.embed_query.assert_not_awaited()


async def test_one_result_prefers_subject_over_an_unrelated_amount():
    svc, args = setup_memory(["原木桌价格1800元", "我上次在南街看了床头柜"], [.86, .68])
    (hit,) = await svc.recall_for_chat(
        query="床头柜 价格", evidence_question="床头柜多少钱？", top_k=1, **args,
    )
    assert hit.mem_id == "1" and "数值" in _memory_evidence(hit)["evidence_limit"]
