import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService

OLD = "你喜欢在周末下午和朋友一起去书店看书"
NEW = "你不喜欢在周末下午和朋友一起去书店看书"
MEMO = {"id": "memo-key", "kind": "memo", "content": NEW, "revision": 14}
EMOTION = {"id": "note-key", "mood": "平静", "content": "更希望在家看书"}
HISTORY = {"id": "memory-key", "content": OLD, "version": 7, "type": "preference", "state": "confirmed"}


def row(**kwargs):
    return {
        "memory_type": "preference", "content": NEW, "decision": "conflicting",
        "related": "m1", "evidence": [{"source": "s1", "quote": "不喜欢在周末"}],
        **kwargs,
    }


def model_service(payload):
    model = AsyncMock()
    model.invoke.return_value = SimpleNamespace(parser_content=payload)
    return MemoryConsolidationService(Settings(_env_file=None), llm_override=model), model


@pytest.mark.asyncio
async def test_one_call_carries_only_anonymous_references_and_binds_evidence_to_its_source():
    service, llm = model_service({"candidates": [row(evidence=[
        {"source": "s2", "quote": "在家看书"}, {"source": "s1", "quote": "不喜欢在周末"},
    ])]})
    result = await service.consolidate(memos=[MEMO], emotions=[EMOTION], existing_memories=[HISTORY])
    llm.invoke.assert_awaited_once()
    assert llm.invoke.call_args.kwargs["response_format"] == {"type": "json_object"}
    raw = llm.invoke.call_args.args[0][-1].content
    assert all(field not in raw for field in ["-key", "version", "revision", "chat_messages"])
    data = json.loads(raw)
    assert [r["id"] for r in data["sources"]] == ["s1", "s2"]
    assert data["existing_memories"][0]["id"] == "m1"
    assert len(result.accepted_candidates) == 1
    cand = result.accepted_candidates[0]
    assert cand["content"] == NEW
    assert cand["memory_type"] == "preference"
    assert cand["related_memory"] == "memory-key"
    assert cand["related_memory_version"] == 7
    assert cand["conflict_kind"] in (
        "temporal_correction",
        "factual_conflict",
        "both_valid_different_scope",
        "complementary",
    )
    assert isinstance(cand["conflict_reason"], str) and 4 <= len(cand["conflict_reason"]) <= 200
    assert cand["evidence"] == [
        {"id": "note-key", "table": "private_notes", "quote": "在家看书"},
        {"id": "memo-key", "table": "personal_items", "quote": "不喜欢在周末"},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [
    NEW, OLD.replace("下午", "上午"), OLD.replace("周末", "周一"),
    "你喜欢在周末下午和朋友一起去书店买书",
])
async def test_high_overlap_is_not_a_duplicate(content):
    service, _ = model_service({"candidates": [row(content=content, evidence=[{"source": "s1", "quote": content}])]})
    result = await service.consolidate(memos=[{**MEMO, "content": content}], existing_memories=[HISTORY])
    assert result.accepted_candidates[0]["content"] == content


@pytest.mark.asyncio
async def test_exact_duplicate_and_redundant_drop_without_losing_numerical_change():
    content = "你每周都会跑步35公里"
    existing = "你每周都会跑步3.5公里"
    service, _ = model_service({"candidates": [
        row(content=existing + "。", decision="new", related=None),
        row(content=content, evidence=[{"source": "s2", "quote": content}]),
        row(content="你每周跑步大约三公里半", decision="redundant"),
    ]})
    result = await service.consolidate(
        memos=[MEMO, {**MEMO, "id": "distance", "content": content}],
        existing_memories=[{**HISTORY, "content": existing}],
    )
    assert [c["content"] for c in result.accepted_candidates] == [content]


@pytest.mark.asyncio
async def test_duplicates_within_batch_never_submit_twice():
    new = row(decision="new", related=None)
    service, _ = model_service({"candidates": [new, new]})
    result = await service.consolidate(memos=[MEMO])
    assert len(result.accepted_candidates) == 1
    assert "related_memory" not in result.accepted_candidates[0]


@pytest.mark.asyncio
async def test_no_sources_does_not_dispatch_and_oversized_batches_do_not_silently_truncate():
    service, llm = model_service({"candidates": []})
    assert not (await service.consolidate()).accepted_candidates
    with pytest.raises(ValueError):
        await service.consolidate(memos=[MEMO] * 16)
    with pytest.raises(ValueError):
        await service.consolidate(memos=[MEMO], existing_memories=[HISTORY] * 26)
    llm.invoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_punctuation_and_whitespace_tolerant_quote_maps_back_to_exact_source_slice():
    memo = {"id": "memo-punc", "kind": "memo", "content": "平时不吃辣，喜欢清淡一点的菜，周末爱喝热拿铁。"}
    service, llm = model_service({"candidates": [
        row(
            content="我平时不吃辣，偏好清淡口味",
            decision="new",
            related=None,
            evidence=[{"source": "s1", "quote": "不吃辣, 喜欢清淡一点"}],
        ),
    ]})
    result = await service.consolidate(memos=[memo])
    llm.invoke.assert_awaited_once()
    assert len(result.accepted_candidates) == 1
    exact_quote = result.accepted_candidates[0]["evidence"][0]["quote"]
    assert exact_quote == "不吃辣，喜欢清淡一点"
    assert exact_quote in memo["content"]


@pytest.mark.asyncio
async def test_per_item_filtering_keeps_valid_candidates_and_supports_up_to_five():
    memos = [{"id": f"m-{i}", "kind": "memo", "content": f"我习惯每周第{i}天晚上去游泳锻炼身体"} for i in range(1, 6)]
    valid_items = [
        row(
            content=f"我习惯每周第{i}天晚上游泳锻炼",
            decision="new",
            related=None,
            evidence=[{"source": f"s{i}", "quote": f"每周第{i}天晚上去游泳"}],
        )
        for i in range(1, 6)
    ]
    service5, _ = model_service({"candidates": valid_items})
    res5 = await service5.consolidate(memos=memos)
    assert len(res5.accepted_candidates) == 5

    # 1 bad candidate alongside 2 valid candidates drops only the bad one instead of nuking the batch.
    mixed = [
        valid_items[0],
        {"memory_type": "preference", "content": "一条瞎编的记忆内容", "decision": "new", "related": None,
         "evidence": [{"source": "s1", "quote": "原文完全没有这段话"}]},
        valid_items[1],
    ]
    service_mix, llm_mix = model_service({"candidates": mixed})
    res_mix = await service_mix.consolidate(memos=memos)
    llm_mix.invoke.assert_awaited_once()
    assert len(res_mix.accepted_candidates) == 2
    assert res_mix.meta["dropped_count"] == 1
