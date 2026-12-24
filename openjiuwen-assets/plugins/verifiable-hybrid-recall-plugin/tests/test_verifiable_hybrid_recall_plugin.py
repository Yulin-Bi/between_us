"""Tests for verifiable-hybrid-recall-plugin."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from openjiuwen.core.single_agent.rail.base import AgentCallbackContext, AgentCallbackEvent, ToolCallInputs

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool_mod = _load("tools/hybrid_recall_memory_tool.py", "hybrid_recall_memory_tool_test")
rail_mod = _load("rails/evidence_grounding_rail.py", "evidence_grounding_rail_test")


@pytest.mark.asyncio
async def test_hybrid_ranking_supports_aliases_and_lexical_fallback() -> None:
    tool = tool_mod.HybridRecallMemoryTool()
    empty_res = await tool.invoke({})
    assert empty_res["success"] is False

    alias_res = await tool.invoke({"action": "expand_aliases", "query": "咖啡|美式|拿铁"})
    assert alias_res["success"] is True
    assert alias_res["primary"] == "咖啡"
    assert alias_res["aliases"] == ["美式", "拿铁"]
    assert alias_res["use_semantic"] is True

    # Lexical-only fallback when no semantic scores are present
    ranked = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "咖啡",
            "aliases": ["拿铁"],
            "candidates": [
                {"id": "c1", "content": "周末喜欢喝热燕麦拿铁"},
                {"id": "c2", "content": "周三下午记得去物业领快递"},
                {"id": "c3", "content": "平时不喝加糖咖啡"},
            ],
        }
    )
    assert ranked["success"] is True
    ids = [row["id"] for row in ranked["ranked"]]
    assert "c1" in ids and "c3" in ids
    assert "c2" not in ids


@pytest.mark.asyncio
async def test_verbatim_evidence_and_conflict_verification() -> None:
    tool = tool_mod.HybridRecallMemoryTool()
    res = await tool.invoke(
        {
            "action": "verify_memory_candidates",
            "sources": [
                {"id": "s1", "content": "最近把晨跑改成每天跑3.5公里，晚上不再喝咖啡了。"},
            ],
            "existing_memories": [
                {"id": "m1", "version": 2, "content": "晚上习惯喝一杯冰美式咖啡"},
                {"id": "m2", "version": 1, "content": "每天坚持晨跑35公里"},
            ],
            "candidates": [
                {
                    "memory_type": "habit_pattern",
                    "content": "现在晚上不再喝咖啡",
                    "decision": "conflicting",
                    "related": "m1",
                    "evidence": [{"source": "s1", "quote": "晚上不再喝咖啡了"}],
                },
                {
                    "memory_type": "habit_pattern",
                    "content": "每天坚持晨跑3.5公里",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s1", "quote": "每天跑3.5公里"}],
                },
                {
                    "memory_type": "preference",
                    "content": "喜欢在海边吃火锅",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s1", "quote": "编造出来的原文"}],
                },
            ],
        }
    )
    assert res["success"] is True
    assert len(res["accepted"]) == 2
    assert len(res["rejected"]) == 1
    assert "逐字匹配" in res["rejected"][0]["reason"]
    conflict_item = next(x for x in res["accepted"] if x["decision"] == "conflicting")
    assert conflict_item["related_memory"] == "m1"
    assert conflict_item["related_memory_version"] == 2
    # 3.5 km was NOT falsely deduplicated against 35 km
    assert any("3.5公里" in x["content"] for x in res["accepted"])


@pytest.mark.asyncio
async def test_evidence_grounding_rail_filters_ungrounded_items() -> None:
    rail = rail_mod.EvidenceGroundingRail()
    assert rail.get_callbacks()
    ctx = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.AFTER_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="hybrid_recall_memory",
            tool_args={"action": "verify_memory_candidates"},
            tool_result={
                "success": True,
                "accepted": [
                    {"content": "合法记忆", "decision": "new", "evidence": [{"source": "s1", "quote": "原文摘录"}]},
                    {"content": "没证据的编造记忆", "decision": "new", "evidence": []},
                ],
            },
        ),
    )
    await rail.after_tool_call(ctx)
    assert len(ctx.inputs.tool_result["accepted"]) == 1
    assert rail.filtered_candidates == 1
