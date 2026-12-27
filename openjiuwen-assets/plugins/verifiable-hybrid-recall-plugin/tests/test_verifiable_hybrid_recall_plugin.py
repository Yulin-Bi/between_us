"""Tests for verifiable-hybrid-recall-plugin (v1.2.0)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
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


@pytest.mark.asyncio
async def test_rerank_ratio_protect_score_preserves_confident_secondary_hit() -> None:
    assert tool_mod.PLUGIN_VERSION == "1.2.0"
    assert rail_mod.PLUGIN_VERSION == "1.2.0"
    tool = tool_mod.HybridRecallMemoryTool()
    res = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "咖啡",
            "rerank_scores": {
                "c_top": 0.95,
                "c_secondary": 0.32,  # below 0.95 * 0.40 = 0.38, but >= ratio_protect_score (0.28)
                "c_low_noise": 0.22,  # below 0.28 and not alias_hit -> pruned
            },
            "candidates": [
                {"id": "c_top", "content": "早上习惯喝手冲黑咖啡", "semantic_score": 0.90},
                {"id": "c_secondary", "content": "下午喝咖啡容易影响睡眠", "semantic_score": 0.78},
                {"id": "c_low_noise", "content": "咖啡厅附近地铁口施工", "semantic_score": 0.65},
            ],
        }
    )
    assert res["success"] is True
    ids = [r["id"] for r in res["ranked"]]
    assert ids == ["c_top", "c_secondary"]

    # Disabling ratio_protect_score=0.0 restores strict ratio pruning of 0.32
    strict_res = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "咖啡",
            "ratio_protect_score": 0.0,
            "rerank_scores": {"c_top": 0.95, "c_secondary": 0.32},
            "candidates": [
                {"id": "c_top", "content": "早上习惯喝手冲黑咖啡", "semantic_score": 0.90},
                {"id": "c_secondary", "content": "下午喝咖啡容易影响睡眠", "semantic_score": 0.78},
            ],
        }
    )
    assert [r["id"] for r in strict_res["ranked"]] == ["c_top"]


@pytest.mark.asyncio
async def test_deduplicate_near_duplicates_preserve_chat_refs_for_forget_recall() -> None:
    items = [
        {"id": "c1", "mem_id": "c1", "domain": "personal_chat", "field_name": "chat", "content": "我平时喝咖啡爱加糖", "score": 0.90},
        {"id": "c2", "mem_id": "c2", "domain": "personal_chat", "field_name": "chat", "content": "喝咖啡爱加糖", "score": 0.85},
        {"id": "c2", "mem_id": "c2", "domain": "personal_chat", "field_name": "chat", "content": "喝咖啡爱加糖", "score": 0.80},
        {"id": "s1", "mem_id": "s1", "domain": "shared_fact", "content": "我们周末去公园散步", "score": 0.88},
        {"id": "s2", "mem_id": "s2", "domain": "shared_fact", "content": "周末去公园散步", "score": 0.84},
    ]
    kept_default, dropped_default = tool_mod.deduplicate_near_duplicates(items, preserve_chat_refs=False)
    assert [x["mem_id"] for x in kept_default] == ["c1", "s1"]
    assert dropped_default == 3

    kept_forget, dropped_forget = tool_mod.deduplicate_near_duplicates(items, preserve_chat_refs=True)
    assert [x["mem_id"] for x in kept_forget] == ["c1", "c2", "s1"]
    assert dropped_forget == 2

    # End-to-end via HybridRecallMemoryTool rank_candidates with dedup_same_domain + preserve_chat_refs
    tool = tool_mod.HybridRecallMemoryTool()
    candidates = [
        {"id": "c1", "mem_id": "c1", "domain": "personal_chat", "field_name": "chat", "content": "我平时喝咖啡不加糖"},
        {"id": "c2", "mem_id": "c2", "domain": "personal_chat", "field_name": "chat", "content": "我平时喝咖啡不加糖"},
        {"id": "c3", "mem_id": "c3", "domain": "personal_chat", "field_name": "chat", "content": "喝咖啡不加糖"},
    ]
    normal = await tool.invoke(
        {"action": "rank_candidates", "query": "喝咖啡不加糖", "candidates": candidates, "dedup_same_domain": True}
    )
    assert len(normal["ranked"]) == 1

    forget = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "喝咖啡不加糖",
            "candidates": candidates,
            "dedup_same_domain": True,
            "preserve_chat_refs": True,
        }
    )
    assert {r["id"] for r in forget["ranked"]} == {"c1", "c2", "c3"}
    assert forget["recall_trace"]["preserve_chat_refs"] is True


@pytest.mark.asyncio
async def test_extract_content_time_windows_multi_date_reference_time_and_generic_time_fallback() -> None:
    bj = timezone(timedelta(hours=8))
    # Multiple date mentions collected via finditer, with reference_time anchoring relative dates to updated_at
    windows = tool_mod.extract_content_time_windows(
        "去年12月去札幌滑雪，今年5月10日去京都看展，2026年8月15日计划去北海道",
        now=datetime(2026, 12, 26, 10, 0, tzinfo=bj),
        reference_time=datetime(2025, 6, 1, 10, 0, tzinfo=bj),
    )
    starts = [w.start.strftime("%Y-%m-%d") for w in windows]
    assert "2024-12-01" in starts  # 去年12月 anchored to 2025 reference_time -> 2024-12!
    assert "2025-05-10" in starts  # 5月10日 anchored to 2025 reference_time!
    assert "2026-08-15" in starts  # explicit absolute year preserved!

    tool = tool_mod.HybridRecallMemoryTool()
    ext = await tool.invoke(
        {
            "action": "extract_time_windows",
            "content": "去年12月去了温泉，2026-03-08买了新相机",
            "now": "2026-12-26T10:00:00+08:00",
            "reference_time": "2026-02-01T10:00:00+08:00",
        }
    )
    assert ext["success"] is True
    assert ext["count"] == 2
    assert {w["start"][:10] for w in ext["windows"]} == {"2025-12-01", "2026-03-08"}

    # Pure-time generic recall query preserves fallback (`time_stripped=False`) and recalls matching memories
    parsed = await tool.invoke(
        {
            "action": "parse_query",
            "query": "我去年12月有什么记忆？",
            "now": "2026-12-26T10:00:00+08:00",
        }
    )
    assert parsed["time_window"] is not None
    assert parsed["time_stripped"] is False
    assert parsed["is_generic_time_query"] is True

    recalled = await tool.invoke(
        {
            "action": "rank_candidates",
            "query": "我去年12月有什么记忆？",
            "now": "2026-12-26T10:00:00+08:00",
            "candidates": [
                {
                    "id": "m_2025_dec",
                    "content": "去箱根泡温泉看雪景，住了两天",
                    "event_at": "2025-12-12T10:00:00+08:00",
                },
                {
                    "id": "m_2024_dec_anchored",
                    "content": "去年12月在札幌吃拉面",
                    "updated_at": "2025-04-01T10:00:00+08:00",  # 去年12月 -> 2024-12, NOT 2025-12!
                },
                {
                    "id": "m_2025_dec_content",
                    "content": "2025年12月20日和家人一起吃了寿喜烧",
                    "updated_at": "2026-01-05T10:00:00+08:00",
                },
            ],
        }
    )
    assert recalled["success"] is True
    ids = [r["id"] for r in recalled["ranked"]]
    assert "m_2025_dec" in ids
    assert "m_2025_dec_content" in ids
    assert "m_2024_dec_anchored" not in ids
    assert recalled["recall_trace"]["time_window_matches"] == 2


@pytest.mark.asyncio
async def test_verify_read_only_memories_pathological_prefilter_and_bare_adverb_scope() -> None:
    # 1. Pathological pre-filter blocks clinical labels and allows ordinary health/interest notes
    assert tool_mod.is_pathological_diagnosis_label("用户患有抑郁症且属于焦虑型依恋") is True
    assert tool_mod.is_pathological_diagnosis_label("存在边缘型人格障碍特征") is True
    assert tool_mod.is_pathological_diagnosis_label("体检诊断轻微胃炎最近戒辣") is False
    assert tool_mod.is_pathological_diagnosis_label("平时喜欢看心理学播客放松") is False

    # 2. _EXPLICIT_CHANGE_RE excludes bare adverbs ("最近"/"现在") so disjoint scopes stay both_valid_different_scope
    scope_res = tool_mod.classify_conflict(
        "周末最近喜欢在家做瑜伽放松",
        "工作日一般去健身房跑步半小时",
    )
    assert scope_res.conflict_kind == "both_valid_different_scope"
    assert scope_res.recommended_action == "review_keep_both"

    # 3. verify_memory_candidates: read_only=True dedup-only + single-item pathological filter (no batch poison)
    tool = tool_mod.HybridRecallMemoryTool()
    res = await tool.invoke(
        {
            "action": "verify_memory_candidates",
            "sources": [
                {
                    "id": "s1",
                    "content": (
                        "最近心情很低落，想多晒太阳。"
                        "体检诊断轻微胃炎最近戒辣，晚上改喝无咖啡因大麦茶。"
                        "平时喜欢看心理学播客放松心情。"
                        "周末最近喜欢在家做瑜伽放松。"
                    ),
                }
            ],
            "existing_memories": [
                {
                    "id": "m_chat_ro",
                    "version": 1,
                    "content": "平时习惯喝乌龙茶",
                    "read_only": True,
                },
                {
                    "id": "m_chat_ro_dup",
                    "version": 1,
                    "content": "平时喜欢看心理学播客放松心情",
                    "read_only": True,
                },
                {
                    "id": "m_workday",
                    "version": 1,
                    "content": "工作日一般去健身房跑步半小时",
                    "updated_at": "2026-12-01T00:00:00Z",
                },
            ],
            "candidates": [
                # Pathological diagnosis -> rejected singly without failing the rest of the batch!
                {
                    "memory_type": "emotional_trigger",
                    "content": "用户患有抑郁症且属于焦虑型依恋",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s1", "quote": "最近心情很低落"}],
                },
                # Redundant against read_only memory -> cleanly skipped_redundant
                {
                    "memory_type": "preference",
                    "content": "平时喜欢看心理学播客放松心情",
                    "decision": "redundant",
                    "related": "m_chat_ro_dup",
                    "evidence": [{"source": "s1", "quote": "平时喜欢看心理学播客放松心情"}],
                },
                # Conflicting against read_only chat memory -> MUST NOT target read_only for replacement
                {
                    "memory_type": "preference",
                    "content": "体检诊断轻微胃炎最近戒辣，晚上改喝无咖啡因大麦茶",
                    "decision": "conflicting",
                    "related": "m_chat_ro",
                    "evidence": [{"source": "s1", "quote": "体检诊断轻微胃炎最近戒辣，晚上改喝无咖啡因大麦茶"}],
                },
                # Bare adverb "最近" + disjoint scope -> both_valid_different_scope
                {
                    "memory_type": "habit_pattern",
                    "content": "周末最近喜欢在家做瑜伽放松",
                    "decision": "conflicting",
                    "related": "m_workday",
                    "event_at": "2026-12-20T00:00:00Z",
                    "evidence": [{"source": "s1", "quote": "周末最近喜欢在家做瑜伽放松"}],
                },
            ],
        }
    )
    assert res["success"] is True
    assert len(res["rejected"]) == 1
    assert "病理诊断" in res["rejected"][0]["reason"]
    assert len(res["skipped_redundant"]) == 1
    assert res["skipped_redundant"][0]["related"] == "m_chat_ro_dup"

    assert len(res["accepted"]) == 2
    barley_tea = next(x for x in res["accepted"] if "大麦茶" in x["content"])
    assert barley_tea["decision"] == "new"
    assert "related_memory" not in barley_tea
    assert "conflict_kind" not in barley_tea

    yoga = next(x for x in res["accepted"] if "瑜伽" in x["content"])
    assert yoga["related_memory"] == "m_workday"
    assert yoga["conflict_kind"] == "both_valid_different_scope"

    # EvidenceGroundingRail also filters pathological candidates defense-in-depth
    rail = rail_mod.EvidenceGroundingRail()
    ctx = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.AFTER_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="hybrid_recall_memory",
            tool_args={"action": "verify_memory_candidates"},
            tool_result={
                "success": True,
                "accepted": [
                    {"content": "用户确诊患有抑郁症", "decision": "new", "evidence": [{"source": "s1", "quote": "最近很低落"}]},
                    {"content": "体检诊断轻微胃炎最近戒辣", "decision": "new", "evidence": [{"source": "s1", "quote": "轻微胃炎"}]},
                ],
            },
        ),
    )
    await rail.after_tool_call(ctx)
    assert [x["content"] for x in ctx.inputs.tool_result["accepted"]] == ["体检诊断轻微胃炎最近戒辣"]
    assert rail.filtered_candidates == 1
