"""Tests for verifiable-hybrid-recall-plugin (v1.1.0)."""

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

    # Lexical/BM25 fallback when no semantic scores are present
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
    assert ranked["recall_trace"]["alias_hits"] == 1


@pytest.mark.asyncio
async def test_parse_query_time_window_and_attribute_gate() -> None:
    tool = tool_mod.HybridRecallMemoryTool()
    # Event query with relative Chinese window in UTC+8
    ev = await tool.invoke(
        {
            "action": "parse_query",
            "query": "[14:20] 上周吃火锅花了多少钱",
            "now": "2026-12-26T10:00:00+08:00",
        }
    )
    assert ev["success"] is True
    assert ev["is_attribute_query"] is False
    assert ev["time_window"] is not None
    assert ev["time_window"]["granularity"] == "week"
    assert ev["time_window"]["start"].startswith("2026-12-14")

    # Timeless attribute query suppresses event-time filtering
    attr = await tool.invoke(
        {
            "action": "parse_query",
            "query": "我今年的忌口和过敏偏好有哪些",
            "now": "2026-12-26T10:00:00+08:00",
        }
    )
    assert attr["success"] is True
    assert attr["is_attribute_query"] is True
    assert attr["time_window"] is None


@pytest.mark.asyncio
async def test_rerank_preserves_alias_hits_and_same_domain_dedup() -> None:
    tool = tool_mod.HybridRecallMemoryTool()
    res = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "咖啡",
            "aliases": ["拿铁"],
            "fusion_mode": "weighted_rrf",
            "dedup_same_domain": True,
            "rerank_scores": {
                "c_top": 0.92,
                "c_alias": 0.24,  # below 0.92 * 0.40 = 0.368, but above 0.15 floor & alias_hit
                "c_noise": 0.22,  # not alias_hit -> pruned by ratio cutoff
                "c_dup": 0.85,
                "c_shared": 0.84,
            },
            "candidates": [
                {"id": "c_top", "domain": "personal", "content": "早上习惯喝一杯黑咖啡", "semantic_score": 0.88},
                {"id": "c_dup", "domain": "personal", "content": "早上习惯喝一杯黑咖啡", "semantic_score": 0.86},
                {"id": "c_shared", "domain": "shared_fact", "content": "早上习惯喝一杯黑咖啡", "semantic_score": 0.85},
                {"id": "c_alias", "domain": "personal", "content": "周末偶尔点热燕麦拿铁", "semantic_score": 0.70},
                {"id": "c_noise", "domain": "personal", "content": "咖啡馆门口停车位很少", "semantic_score": 0.68},
            ],
        }
    )
    assert res["success"] is True
    ids = [r["id"] for r in res["ranked"]]
    assert "c_top" in ids
    assert "c_dup" not in ids  # collapsed within same personal domain
    assert "c_shared" in ids  # never collapsed across personal vs shared_fact domain
    assert "c_alias" in ids  # protected alias hit above min_score=0.15
    assert "c_noise" not in ids  # non-alias low ratio item pruned
    assert res["recall_trace"]["rerank_applied"] is True


@pytest.mark.asyncio
async def test_verbatim_evidence_third_party_guard_and_4_class_conflict() -> None:
    tool = tool_mod.HybridRecallMemoryTool()
    res = await tool.invoke(
        {
            "action": "verify_memory_candidates",
            "sources": [
                {
                    "id": "s1",
                    "content": (
                        "最近把晨跑改成每天跑3.5公里，晚上不再喝咖啡了。"
                        "同事小王每天早上爱喝冰美式。周末我一般十点起床。"
                    ),
                },
            ],
            "existing_memories": [
                {
                    "id": "m1",
                    "version": 2,
                    "content": "晚上习惯喝一杯冰美式咖啡",
                    "updated_at": "2026-12-01T00:00:00Z",
                    "user_authored": True,
                },
                {"id": "m2", "version": 1, "content": "每天坚持晨跑35公里"},
                {
                    "id": "m3",
                    "version": 1,
                    "content": "工作日一般七点半起床",
                    "updated_at": "2026-12-10T00:00:00Z",
                },
            ],
            "candidates": [
                {
                    "memory_type": "habit_pattern",
                    "content": "现在晚上不再喝咖啡",
                    "decision": "conflicting",
                    "related": "m1",
                    "event_at": "2026-12-20T00:00:00Z",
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
                    "memory_type": "habit_pattern",
                    "content": "周末一般十点左右起床",
                    "decision": "conflicting",
                    "related": "m3",
                    "event_at": "2026-12-20T00:00:00Z",
                    "evidence": [{"source": "s1", "quote": "周末我一般十点起床"}],
                },
                {
                    "memory_type": "preference",
                    "content": "同事小王每天早上爱喝冰美式",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s1", "quote": "同事小王每天早上爱喝冰美式"}],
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
    assert len(res["accepted"]) == 3
    assert len(res["rejected"]) == 2
    reasons = [r["reason"] for r in res["rejected"]]
    assert any("他人个人习惯" in r for r in reasons)
    assert any("逐字匹配" in r for r in reasons)

    conflict_coffee = next(x for x in res["accepted"] if x["related_memory"] == "m1")
    assert conflict_coffee["related_memory_version"] == 2
    assert conflict_coffee["conflict_kind"] == "temporal_correction"
    assert conflict_coffee["recommended_action"] == "review_replace"
    assert "手动编辑" in conflict_coffee["user_authored_caution"]

    conflict_scope = next(x for x in res["accepted"] if x.get("related_memory") == "m3")
    assert conflict_scope["conflict_kind"] == "both_valid_different_scope"
    assert conflict_scope["recommended_action"] == "review_keep_both"
    assert any("3.5公里" in x["content"] for x in res["accepted"])


@pytest.mark.asyncio
async def test_evidence_grounding_rail_filters_ungrounded_and_third_party_items() -> None:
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
                    {"content": "平时晚上习惯早点休息", "decision": "new", "evidence": [{"source": "s1", "quote": "原文摘录"}]},
                    {"content": "没证据的编造记忆", "decision": "new", "evidence": []},
                    {"content": "同事小李喜欢喝冰美式", "decision": "new", "evidence": [{"source": "s1", "quote": "冰美式"}]},
                ],
            },
        ),
    )
    await rail.after_tool_call(ctx)
    assert len(ctx.inputs.tool_result["accepted"]) == 1
    assert rail.filtered_candidates == 2
