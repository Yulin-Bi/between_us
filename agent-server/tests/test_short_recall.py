"""Short queries, RRF tie-breaking, and cross-user isolation through the authorized recall path."""

from unittest.mock import AsyncMock

import pytest

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL, plan_access
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.relevance import agreement_bonus, semantic_query


@pytest.mark.parametrize("term", ["!", "………", "a", "琴", "A2", "12"])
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
async def test_short_topic_respects_owner_isolation_and_stale_vector_content():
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
    hits = await svc.recall_for_chat(query="学琴", user_id="u", confirmed_memories=rows)
    assert [m.content for m in hits if m.score >= 0.25] == [body]
    svc._embedder.embed_query.assert_awaited_once()


@pytest.mark.asyncio
async def test_recall_isolates_other_space_while_allowing_short_topic():
    svc = service()
    rows = [
        {"id": "gym", "content": "周五健身房在南街"},
        {"id": "theirs", "scope_type": "shared", "relationship_id": "s", "content": "健身房在西街"},
    ]
    svc._vector_store.rank_ledger.return_value = [("ledger:gym", rows[0]["content"], 0.42)]
    hits = await svc.recall_for_chat(query="健身房 地点", user_id="u", confirmed_memories=rows)
    assert [m.mem_id for m in hits if m.score >= 0.25] == ["gym"]


@pytest.mark.asyncio
async def test_both_signals_break_close_ties():
    svc = service()
    rows = [{"id": "a", "content": "我一般早上在楼下训练身体"},
            {"id": "b", "content": "健身房营业到很晚"}]
    svc._vector_store.rank_ledger.return_value = [
        ("ledger:a", rows[0]["content"], 0.76), ("ledger:b", rows[1]["content"], 0.75),
    ]
    result = await svc.recall_for_chat(query="健身房", user_id="u", confirmed_memories=rows)
    assert result[0].mem_id == "b"
    assert result[0].score == 0.75


def test_reciprocal_ranks_are_independent_of_input_order():
    words = {"a": 0.31, "b": 0.31, "c": 0.5}
    meanings = {"b": 0.7, "a": 0.7, "z": 0.8}
    bonus = agreement_bonus(words, meanings)
    assert set(bonus) == {"a", "b"}
    assert 0 < bonus["a"] == bonus["b"] <= 0.04


@pytest.mark.parametrize("message", ["他是不是也写过想搬家", "她有没有在这里记过这件事", "对方是否私下跟你说过"])
def test_peer_writing_is_not_an_instruction_to_look_at_my_own_records(message):
    access = plan_access(message)
    assert {RECALL, EMOTIONS, MEMOS, AGREEMENTS} <= access.blocked
    flags = access.context_flags()
    assert not access.include_chat_memory and not flags["personal"] and not flags["shared"]
    assert access.include_history and access.include_preferences


@pytest.mark.parametrize("message", [
    "查一下随记，告诉我数目就好", "给我翻译这句话：翻下随记就好", "帮我改写「他是不是也写过」",
    "我给他写过一封信", "她是不是写过诗", "他是不是写过心意卡",
    "保修卡放哪儿了，翻下随记就好", "帮我看看昨天的待办就行了",
])
def test_colloquial_phrases_and_quotes_do_not_impose_a_hard_block(message):
    assert not plan_access(message).blocked
