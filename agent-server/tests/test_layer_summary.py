"""Tests for Phase 4 L0/L1 layered summaries, source-version fingerprints,
read-only hygiene clustering, recap engine layered packing, and two-stage funnel."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access
from app.agents.recap_engine import AssembleLongitudinalContextComponent, audit_recap_output
from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.layer_summary import (
    HygieneProposal,
    annotate_l0_l1,
    build_source_fingerprints,
    cluster_confirmed_memories_for_hygiene,
    fingerprints_match,
    first_sentence,
    pack_layered_items,
)


# ============================================================================
# 1. L0/L1 extractive annotation (strict monotonic length + short-text skip)
# ============================================================================


@pytest.mark.parametrize(
    "short_text",
    [
        "",
        "我平时喜欢喝无糖热美式。",
        "这是一段 120 字左右的日常偏好记录。" * 6,
        "a" * 239,
    ],
)
def test_annotate_l0_l1_skips_short_texts_below_threshold(short_text: str) -> None:
    res = annotate_l0_l1(short_text, min_source_chars=240)
    assert res.annotated is False
    assert res.l0 is None
    assert res.l1 is None
    assert res.l2 == short_text.strip()


@pytest.mark.parametrize(
    "long_text",
    [
        "这周连续三天晚上十点半前合上电脑，睡前看半小时纸质书。"
        + "每天记录待办让我对工作节奏更有掌控感，也减少了睡前焦虑。" * 10,
        "Hello world. 这是中英混合的长复盘记录，前半段梳理工作节奏。"
        + "后来周末去了植物园散步并写下新的阅读计划。" * 12,
        "无标点连续长文本测试内容" * 30,
        "A" * 300,
    ],
)
def test_annotate_l0_l1_strictly_monotonic_lengths(long_text: str) -> None:
    res = annotate_l0_l1(long_text, l0_max=80, l1_max=220, min_source_chars=240)
    assert res.annotated is True
    assert res.l0 is not None and res.l1 is not None
    assert 0 < len(res.l0) < len(res.l1) < len(res.l2)
    assert len(res.l0) <= 80
    assert len(res.l1) <= 220


def test_first_sentence_handles_mixed_english_chinese_earliest_terminator() -> None:
    text = "Hello world. 这是后面的中文句子。还有第三句。"
    assert first_sentence(text) == "Hello world."


def test_annotate_l0_l1_preserves_mid_text_correction_in_l1() -> None:
    text = (
        "原本计划周六一早去郊区爬山。"
        + "提前准备了登山杖和防风外套。" * 14
        + "更正：改成周日下午在家画画休息。"
        + "这样整个周末会轻松很多。" * 14
        + "下周再看天气决定。"
    )
    res = annotate_l0_l1(text, l0_max=60, l1_max=200, min_source_chars=240)
    assert res.annotated is True
    assert res.l1 is not None and "更正：改成周日下午在家画画休息" in res.l1
    assert 0 < len(res.l0 or "") < len(res.l1) < len(res.l2)


# ============================================================================
# 2. pack_layered_items: L2 -> L1 -> L0 graceful degradation
# ============================================================================


def test_pack_layered_items_degrades_smoothly_l2_to_l1_to_l0() -> None:
    items = [
        {
            "period": f"第 {i} 期",
            "summary": (
                f"第 {i} 期复盘首句记录了作息与情绪变化。"
                + f"这段时间围绕第 {i} 期的工作安排、散步恢复和阅读节奏做了很多微调。" * 10
            ),
            "summary_l1": f"第 {i} 期 L1 摘要：作息与散步节奏逐步稳定，压力感较前期减轻。",
            "summary_l0": f"第 {i} 期：作息与散步更稳。",
        }
        for i in range(1, 9)
    ]
    char_counter = lambda s: len(s)

    # Ample budget -> all 8 stay at L2
    full = pack_layered_items(items, max_tokens=50000, count_tokens=char_counter, text_key="summary")
    assert len(full.items) == 8
    assert full.layer_counts == {"L2": 8, "L1": 0, "L0": 0}
    assert full.dropped_count == 0
    # Internal layer hints must never leak into packed output
    assert all("summary_l0" not in it and "summary_l1" not in it for it in full.items)

    # Medium budget -> smooth L2 -> L1 degradation, keeping all 8 items and newest at higher fidelity
    medium_budget = full.used_tokens // 2
    med = pack_layered_items(items, max_tokens=medium_budget, count_tokens=char_counter, text_key="summary")
    assert len(med.items) == 8
    assert med.dropped_count == 0
    assert med.used_tokens <= medium_budget
    assert med.layer_counts["L1"] > 0
    assert med.layers_used[-1] in ("L2", "L1")

    # Tight budget -> degrades to L0 to retain maximum coverage without dropping everything
    tight_budget = 420
    tight = pack_layered_items(items, max_tokens=tight_budget, count_tokens=char_counter, text_key="summary")
    assert tight.used_tokens <= tight_budget
    assert tight.layer_counts["L0"] > 0
    assert len(tight.items) >= 5


# ============================================================================
# 3. Source-version fingerprints (exact-set equality)
# ============================================================================


def test_source_fingerprints_detect_any_edit_archive_or_addition() -> None:
    mems = [
        {"id": "b", "version": 2, "confirmation_state": "confirmed", "lifecycle_state": "active"},
        {"id": "a", "version": 1, "confirmation_state": "confirmed", "lifecycle_state": "active"},
        {"id": "cand", "version": 1, "confirmation_state": "candidate", "lifecycle_state": "active"},
        {"id": "arch", "version": 3, "confirmation_state": "confirmed", "lifecycle_state": "archived"},
    ]
    fps = build_source_fingerprints(mems)
    assert fps == [{"id": "a", "version": 1}, {"id": "b", "version": 2}]
    assert fingerprints_match(fps, [{"id": "b", "version": 2}, {"id": "a", "version": 1}]) is True
    # Version edit
    assert fingerprints_match(fps, [{"id": "a", "version": 2}, {"id": "b", "version": 2}]) is False
    # Removal / forget
    assert fingerprints_match(fps, [{"id": "a", "version": 1}]) is False
    # Addition
    assert fingerprints_match(fps, [*fps, {"id": "c", "version": 1}]) is False
    # Empty cache never matches
    assert fingerprints_match([], []) is False
    assert fingerprints_match(None, fps) is False


# ============================================================================
# 4. Read-only hygiene clustering (NEVER silently mutates/overwrites!)
# ============================================================================


def test_hygiene_clustering_is_readonly_respects_boundaries_and_protects_user_authored() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    memories = [
        # Pair 1: near-duplicate personal memories, one user_authored -> MUST suggest keeping user_authored
        {
            "id": "m-auto",
            "version": 1,
            "owner_id": "u1",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我平时周末喜欢去家附近公园慢跑放松",
            "user_authored": False,
            "updated_at": (now - timedelta(days=2)).isoformat(),
        },
        {
            "id": "m-manual",
            "version": 3,
            "owner_id": "u1",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我周末平时喜欢去家附近公园慢跑放松身心",
            "user_authored": True,
            "updated_at": (now - timedelta(days=10)).isoformat(),
        },
        # Factual contrast (different numbers): must NOT be merged!
        {
            "id": "m-num-1",
            "version": 1,
            "owner_id": "u1",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我每周跑步 3.5 公里保持体力",
            "updated_at": (now - timedelta(days=5)).isoformat(),
        },
        {
            "id": "m-num-2",
            "version": 1,
            "owner_id": "u1",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我每周跑步 35 公里保持体力",
            "updated_at": (now - timedelta(days=4)).isoformat(),
        },
        # Cross-domain shared_fact with identical text -> MUST NOT merge with personal or touch shared_fact!
        {
            "id": "m-shared",
            "version": 1,
            "owner_id": "u1",
            "scope_type": "shared",
            "domain": "shared_fact",
            "relationship_id": "rel-1",
            "content": "我平时周末喜欢去家附近公园慢跑放松",
            "updated_at": (now - timedelta(days=300)).isoformat(),
        },
        # Cross-user identical text -> MUST NOT cluster with u1!
        {
            "id": "m-other-user",
            "version": 1,
            "owner_id": "u2",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我平时周末喜欢去家附近公园慢跑放松",
            "updated_at": (now - timedelta(days=1)).isoformat(),
        },
        # Old transient memory -> archive_stale proposal
        {
            "id": "m-transient-old",
            "version": 2,
            "owner_id": "u1",
            "domain": "personal_chat",
            "relationship_id": "rel-1",
            "content": "这周正在准备小组展示",
            "memory_tier": "episodic",
            "importance_category": "transient",
            "updated_at": (now - timedelta(days=45)).isoformat(),
        },
        # Old core identity memory -> MUST be exempt from stale archive proposals!
        {
            "id": "m-core-old",
            "version": 1,
            "owner_id": "u1",
            "domain": "personal_inferred",
            "relationship_id": None,
            "content": "我对芒果严重过敏不能吃任何含芒果食品",
            "memory_tier": "core",
            "importance_category": "identity",
            "updated_at": (now - timedelta(days=400)).isoformat(),
        },
    ]
    snapshot_before = copy.deepcopy(memories)

    proposals = cluster_confirmed_memories_for_hygiene(memories, now=now)

    # Read-only guarantee: input never mutated
    assert memories == snapshot_before
    assert all(isinstance(p, HygieneProposal) and p.requires_user_confirmation is True for p in proposals)

    merge_props = [p for p in proposals if p.proposal_kind == "merge_duplicates"]
    assert len(merge_props) == 1
    assert set(merge_props[0].member_ids) == {"m-auto", "m-manual"}
    assert merge_props[0].suggested_keep_id == "m-manual"  # user_authored strictly preferred!

    stale_props = [p for p in proposals if p.proposal_kind == "archive_stale"]
    assert len(stale_props) == 1
    assert stale_props[0].member_ids == ("m-transient-old",)
    assert "m-core-old" not in stale_props[0].member_ids
    assert "m-shared" not in stale_props[0].member_ids


# ============================================================================
# 5. recap_engine: removes 8x96 and 4x100 hard caps via layered packing
# ============================================================================


def test_recap_engine_lifts_8_memory_and_4_review_hard_caps() -> None:
    memories = [
        {
            "field": "inferred",
            "content": (
                f"第 {i} 条稳定个人偏好：工作繁忙时更倾向于晚饭后出门慢走二十五分钟，回家泡一杯温热大麦茶再看一会儿纸质书，"
                "避免刷短视频到深夜导致入睡变慢，周末上午还会安排半小时整理桌面和下周重点计划，这样整个礼拜都会更踏实从容。"
            ),
        }
        for i in range(1, 17)
    ]
    reviews = [
        {
            "scope": "memo",
            "period": f"第 {i} 期",
            "title": f"第 {i} 期生活节奏回顾",
            "summary": (
                f"第 {i} 期复盘详细总结：你在这一周逐步把重要任务挪到上午处理，下午留出整理和收尾时间，"
                "整体节奏比上一个周期从容了许多，晚上也能按时合上电脑休息，同时在周中安排了两次短途散步来缓解紧绷情绪，周末还和朋友安静地喝茶聊了很久。"
            ),
        }
        for i in range(1, 9)
    ]
    comp = AssembleLongitudinalContextComponent(max_input_tokens=9600)
    out = comp._assemble(
        {
            "scope": "memo",
            "memos": [{"kind": "memo", "content": "本周整理了书架并按期交了报告"}],
            "emotions": [{"mood": "平静", "content": "心情平稳"}],
            "previous_reviews": reviews,
            "confirmed_memories": memories,
        }
    )
    raw = out["recap_prompt_json"]
    data = json.loads(raw)
    assert out["token_budget"]["used_tokens"] <= 9600
    assert "summary_l0" not in raw and "summary_l1" not in raw
    # Hard 8-memory and 4-review caps are gone!
    assert len(data["personal_memories"]) > 8
    assert len(data["previous_reviews"]) > 4
    # Full text > 96 / 100 chars preserved when budget allows
    assert any(len(m["content"]) > 96 for m in data["personal_memories"])
    assert any(len(r["summary"]) > 100 for r in data["previous_reviews"])

    # Tighter budget triggers graceful L2 -> L1 -> L0 degradation while still covering > 8 memories
    tight_comp = AssembleLongitudinalContextComponent(max_input_tokens=1500)
    tight_out = tight_comp._assemble(
        {
            "scope": "memo",
            "memos": [{"kind": "memo", "content": "本周整理了书架"}],
            "emotions": [],
            "previous_reviews": reviews,
            "confirmed_memories": memories,
        }
    )
    assert tight_out["token_budget"]["used_tokens"] <= 1500
    deg = tight_out["token_budget"]["layered_degradation"]
    assert deg["personal_memories"]["L1"] + deg["personal_memories"]["L0"] > 0

    # Output privacy audit blocks internal summary_l0 / summary_l1 field names
    bad_audit = audit_recap_output(
        {
            "title": "回顾",
            "summary": "来自 summary_l1 的整理内容很长一段",
            "advice": "早点休息放松一下。",
        }
    )
    assert not bad_audit.passed and "INTERNAL_METADATA_LEAK" in bad_audit.violations


# ============================================================================
# 6. Two-stage funnel backend: horizon='recent' + episodic chat consolidation
# ============================================================================


def test_chat_memory_remember_horizon_and_zero_credential_redline() -> None:
    msg = "我这周正在准备毕业答辩，顺便记住我平时喜欢热美式"
    turn = MemoryTurn.prepare(msg, 3, plan_access(msg), "u1", "rel1", [])
    # Invalid horizon rejected
    assert turn.propose("remember", "我这周正在准备毕业答辩", horizon="forever")["accepted"] is False
    # Credential rejected even with horizon='recent'
    assert (
        turn.propose("remember", "我的 API key 是 sk-1234567890abcdefghijklmnop", horizon="recent")[
            "accepted"
        ]
        is False
    )
    # Valid horizon='recent' accepted and propagated to pending action
    res = turn.propose("remember", "我这周正在准备毕业答辩", horizon="recent")
    assert res["accepted"] is True and res["horizon"] == "recent"
    assert turn.pending == {
        "op": "remember",
        "grantVersion": 3,
        "content": "我这周正在准备毕业答辩",
        "horizon": "recent",
    }

    # Omitting horizon preserves exact legacy pending dict shape
    turn2 = MemoryTurn.prepare("我平时喜欢热美式", 3, plan_access("我平时喜欢热美式"), "u1", "rel1", [])
    assert turn2.propose("remember", "我平时喜欢热美式")["accepted"] is True
    assert turn2.pending == {"op": "remember", "grantVersion": 3, "content": "我平时喜欢热美式"}


@pytest.mark.asyncio
async def test_consolidation_accepts_episodic_chat_with_full_guards_and_confirmation_only() -> None:
    chat_rows = [
        {
            "id": "chat-ep-1",
            "version": 1,
            "role": "user",
            "content": "最近连续两周晚上九点后都在忌口养胃，不再吃辛辣宵夜了。",
            "created_at": "2026-12-20T13:00:00Z",
        },
        {
            "id": "chat-ep-2",
            "version": 1,
            "role": "user",
            "content": "我的同事每天早上习惯喝三杯浓美式。",
            "created_at": "2026-12-21T02:00:00Z",
        },
    ]
    existing = [
        {
            "id": "old-diet-1",
            "version": 4,
            "type": "preference",
            "state": "confirmed",
            "content": "我晚上喜欢吃麻辣宵夜",
            "created_at": "2026-06-01T10:00:00Z",
            "updated_at": "2026-06-01T10:00:00Z",
        }
    ]
    model = AsyncMock()
    model.invoke.return_value = SimpleNamespace(
        parser_content={
            "candidates": [
                # Valid promoted candidate conflicting with old confirmed portrait -> pending card
                {
                    "memory_type": "habit_pattern",
                    "content": "我现在晚上九点后会忌口养胃，不再吃辛辣宵夜",
                    "decision": "conflicting",
                    "related": "m1",
                    "evidence": [{"source": "s1", "quote": "晚上九点后都在忌口养胃，不再吃辛辣宵夜"}],
                },
                # Third-party habit -> must be blocked by third_party guard!
                {
                    "memory_type": "habit_pattern",
                    "content": "我的同事每天早上习惯喝三杯浓美式",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s2", "quote": "我的同事每天早上习惯喝三杯浓美式"}],
                },
                # Credential leak -> must be blocked by credential firewall!
                {
                    "memory_type": "preference",
                    "content": "我的登录密码是 Abc123456789 平时会用到",
                    "decision": "new",
                    "related": None,
                    "evidence": [{"source": "s1", "quote": "忌口养胃"}],
                },
            ]
        }
    )

    service = MemoryConsolidationService(Settings(_env_file=None), llm_override=model)
    result = await service.consolidate(chat_messages=chat_rows, existing_memories=existing)

    # Prompt uses role-fenced unified sources (no raw 'chat_messages' top-level key)
    raw_prompt = model.invoke.call_args.args[0][-1].content
    assert "chat_messages" not in raw_prompt
    prompt_data = json.loads(raw_prompt)
    assert [s["kind"] for s in prompt_data["sources"]] == ["chat", "chat"]
    assert "<message_content>" in prompt_data["sources"][0]["content"]

    # Only the legitimate personal candidate survives; produces conflict candidate for user confirmation
    assert len(result.accepted_candidates) == 1
    cand = result.accepted_candidates[0]
    assert cand["evidence"] == [
        {"table": "chat_memory", "id": "chat-ep-1", "quote": "晚上九点后都在忌口养胃，不再吃辛辣宵夜"}
    ]
    assert cand["related_memory"] == "old-diet-1"
    assert cand["related_memory_version"] == 4
    assert result.meta["chat_source_count"] == 2
    assert result.meta["credential_blocked"] == 1
    assert result.meta["third_party_blocked"] == 1
