"""Regression tests for Batch 2A: Consolidation, Recap, and Background Workers UX fixes."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import recap_engine
from app.agents.recap_engine import (
    AssembleLongitudinalContextComponent,
    CrossDomainRecapEngine,
    audit_recap_output,
)
from app.config import Settings
from app.memory import consolidation as consolidation_mod
from app.memory.conflict_resolver import classify_conflict
from app.memory.consolidation import (
    MemoryConsolidationService,
    _match_evidence_quote,
    is_pathological_diagnosis_label,
)
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.extraction_guards import is_third_party_habit
from app.workers.background import (
    BackgroundWorkerOrchestrator,
    assemble_recap_summary,
    evaluate_recap_record_gate,
)

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)


class _ScriptedLLM:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def invoke(self, messages, **_kwargs):
        self.calls.append(
            [{"role": type(m).__name__, "content": getattr(m, "content", "")} for m in messages]
        )
        if not self._responses:
            raise AssertionError("ScriptedLLM exhausted")
        nxt = self._responses.pop(0)
        return SimpleNamespace(parser_content=nxt, content=json.dumps(nxt, ensure_ascii=False))


# ============================================================================
# 1. consolidation.py
# ============================================================================


@pytest.mark.asyncio
async def test_conflict_timestamps_ignore_late_confirm_refresh_and_respect_user_authored_and_memo_edit():
    # Case A: Existing memory had source_occurred_at Dec 1, created Dec 2, confirmed late on Dec 22.
    # A genuine preference change recorded on Dec 10 MUST NOT be dropped as older.
    llm_a = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "现在改为晚上喝温热大麦茶，不再喝冰美式",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "改为晚上喝温热大麦茶，不再喝冰美式"}],
                    }
                ]
            }
        ]
    )
    svc_a = MemoryConsolidationService(Settings(_env_file=None), llm_override=llm_a)
    res_a = await svc_a.consolidate(
        memos=[
            {
                "id": "memo-dec10",
                "kind": "memo",
                "content": "最近胃不太舒服，改为晚上喝温热大麦茶，不再喝冰美式了。",
                "created_at": "2026-12-10T08:00:00Z",
            }
        ],
        existing_memories=[
            {
                "id": "mem-old-coffee",
                "version": 2,
                "type": "preference",
                "state": "confirmed",
                "content": "平时晚上习惯喝冰美式提神",
                "source_occurred_at": "2026-12-01T08:00:00Z",
                "created_at": "2026-12-02T08:00:00Z",
                "updated_at": "2026-12-22T08:00:00Z",  # late confirm click
                "user_authored": False,
            }
        ],
    )
    assert len(res_a.accepted_candidates) == 1
    assert res_a.accepted_candidates[0]["conflict_kind"] == "temporal_correction"
    assert res_a.meta["stale_conflict_blocked"] == 0

    # Case B: Even without source_occurred_at, non-user_authored falls back to created_at before updated_at.
    llm_b = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "现在改为晚上喝温热大麦茶，不再喝冰美式",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "改为晚上喝温热大麦茶"}],
                    }
                ]
            }
        ]
    )
    res_b = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm_b).consolidate(
        memos=[
            {
                "id": "memo-dec10",
                "kind": "memo",
                "content": "改为晚上喝温热大麦茶。",
                "created_at": "2026-12-10T08:00:00Z",
            }
        ],
        existing_memories=[
            {
                "id": "mem-old-coffee",
                "version": 2,
                "type": "preference",
                "state": "confirmed",
                "content": "平时晚上习惯喝冰美式提神",
                "created_at": "2026-12-02T08:00:00Z",
                "updated_at": "2026-12-22T08:00:00Z",
            }
        ],
    )
    assert len(res_b.accepted_candidates) == 1

    # Case C: user_authored=True DOES use updated_at (user's manual edit time), blocking older memo.
    llm_c = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "平时晚上习惯喝冰美式提神",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "晚上习惯喝冰美式"}],
                    }
                ]
            }
        ]
    )
    res_c = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm_c).consolidate(
        memos=[
            {
                "id": "memo-dec10",
                "kind": "memo",
                "content": "晚上习惯喝冰美式。",
                "created_at": "2026-12-10T08:00:00Z",
            }
        ],
        existing_memories=[
            {
                "id": "mem-manual",
                "version": 3,
                "type": "preference",
                "state": "confirmed",
                "content": "现在晚上改喝温水",
                "source_occurred_at": "2026-12-01T08:00:00Z",
                "created_at": "2026-12-02T08:00:00Z",
                "updated_at": "2026-12-22T08:00:00Z",
                "user_authored": True,
            }
        ],
    )
    assert res_c.accepted_candidates == []
    assert res_c.meta["stale_conflict_blocked"] == 1

    # Case D: Edited memo uses max(updated_at, created_at) so edit time wins over older creation time.
    llm_d = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "habit_pattern",
                        "content": "现在改为每周四晚上去游泳",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "改为每周四晚上去游泳"}],
                    }
                ]
            }
        ]
    )
    res_d = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm_d).consolidate(
        memos=[
            {
                "id": "memo-edited",
                "kind": "memo",
                "content": "运动计划：改为每周四晚上去游泳。",
                "created_at": "2026-10-01T08:00:00Z",
                "updated_at": "2026-12-23T08:00:00Z",
            }
        ],
        existing_memories=[
            {
                "id": "mem-swim",
                "version": 2,
                "type": "habit_pattern",
                "state": "confirmed",
                "content": "每周二晚上去跑步",
                "source_occurred_at": "2026-12-10T08:00:00Z",
            }
        ],
    )
    assert len(res_d.accepted_candidates) == 1
    assert res_d.accepted_candidates[0]["conflict_kind"] == "temporal_correction"


@pytest.mark.asyncio
async def test_pathological_diagnosis_prefilter_drops_only_offending_candidate_and_allows_ordinary_notes():
    for blocked in (
        "用户患有抑郁症需要长期干预",
        "近期确诊抑郁症并服药",
        "在亲密关系中属于焦虑型依恋",
        "存在边缘型人格障碍特征",
        "临床诊断有明显精神疾病倾向",
    ):
        assert is_pathological_diagnosis_label(blocked) is True

    for allowed in (
        "体检诊断轻微胃炎最近戒辣",
        "平时喜欢看心理学播客放松",
        "连续加班容易导致晚间睡眠焦虑",
        "对花生过敏点餐需要避开",
    ):
        assert is_pathological_diagnosis_label(allowed) is False

    llm = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "emotional_trigger",
                        "content": "用户患有抑郁症且属于焦虑型依恋",
                        "decision": "new",
                        "related": None,
                        "evidence": [{"source": "s1", "quote": "最近心情很低落"}],
                    },
                    {
                        "memory_type": "preference",
                        "content": "体检诊断轻微胃炎最近戒辣，平时吃清淡饮食",
                        "decision": "new",
                        "related": None,
                        "evidence": [{"source": "s2", "quote": "体检诊断轻微胃炎最近戒辣"}],
                    },
                    {
                        "memory_type": "preference",
                        "content": "通勤和睡前喜欢看心理学播客来放松",
                        "decision": "new",
                        "related": None,
                        "evidence": [{"source": "s3", "quote": "喜欢看心理学播客"}],
                    },
                ]
            }
        ]
    )
    res = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm).consolidate(
        memos=[
            {"id": "m1", "kind": "memo", "content": "最近心情很低落，想多晒太阳"},
            {"id": "m2", "kind": "memo", "content": "体检诊断轻微胃炎最近戒辣，晚饭多喝粥"},
            {"id": "m3", "kind": "memo", "content": "最近通勤喜欢看心理学播客放松心情"},
        ]
    )
    assert len(llm.calls) == 1
    assert res.meta["pathological_blocked"] == 1
    assert len(res.accepted_candidates) == 2
    assert all("抑郁症" not in c["content"] for c in res.accepted_candidates)
    assert any("轻微胃炎" in c["content"] for c in res.accepted_candidates)
    assert any("心理学播客" in c["content"] for c in res.accepted_candidates)


@pytest.mark.asyncio
async def test_consolidation_uses_max_tokens_2400(monkeypatch):
    captured: dict = {}

    def fake_build_llm(settings, **kwargs):
        captured.update(kwargs)
        return _ScriptedLLM([{"candidates": []}])

    monkeypatch.setattr(consolidation_mod, "build_llm", fake_build_llm)
    svc = MemoryConsolidationService(Settings(_env_file=None))
    await svc.consolidate(memos=[{"id": "m1", "kind": "memo", "content": "晚上散步半小时"}])
    assert captured["task"] == "memory"
    assert captured["max_tokens"] == 2400


@pytest.mark.asyncio
async def test_retry_triggered_when_dropped_candidate_masked_by_redundant_and_quote_boundary_tolerance():
    # Attempt 0: 1 valid redundant + 1 new item with mismatched quote -> valid_count=1, accepted=0, dropped=1.
    # Must trigger retry on attempt 1 so the new item recovers!
    llm = _ScriptedLLM(
        [
            {
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "平时点饮品偏好无糖口味",
                        "decision": "redundant",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "点奶茶还是要了无糖"}],
                    },
                    {
                        "memory_type": "habit_pattern",
                        "content": "每晚十点半习惯泡脚听播客放松",
                        "decision": "new",
                        "related": None,
                        "evidence": [{"source": "s2", "quote": "十点半泡脚听音频"}],  # drifted quote
                    },
                ]
            },
            {
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "平时点饮品偏好无糖口味",
                        "decision": "redundant",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "点奶茶还是要了无糖"}],
                    },
                    {
                        "memory_type": "habit_pattern",
                        "content": "每晚十点半习惯泡脚听播客放松",
                        "decision": "new",
                        "related": None,
                        "evidence": [{"source": "s2", "quote": "“晚上十点半泡脚听播客很舒服”"}],  # wrapped quotes
                    },
                ]
            },
        ]
    )
    res = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm).consolidate(
        memos=[
            {"id": "m1", "kind": "memo", "content": "今天点奶茶还是要了无糖。"},
            {"id": "m2", "kind": "memo", "content": "最近晚上十点半泡脚听播客很舒服。"},
        ],
        existing_memories=[
            {"id": "old-1", "version": 1, "content": "平时点饮品偏好无糖口味", "type": "preference", "state": "confirmed"}
        ],
    )
    assert len(llm.calls) == 2
    assert len(res.accepted_candidates) == 1
    assert res.accepted_candidates[0]["evidence"][0]["quote"] == "晚上十点半泡脚听播客很舒服"

    # Clean 80-char substring wrapped in quotes/ellipsis or minor internal whitespace overflow still maps cleanly.
    src_80 = (
        "我平时工作日的早上习惯七点起床先喝一杯温水，然后整理当天最重要的三件事，"
        "晚上十点半前合上电脑看半小时纸质书，这样整个礼拜都会睡得特别安稳和踏实，第二天醒来精力也很充沛。"
    )
    assert len(src_80) >= 82
    exact_80 = src_80[:80]
    assert len(exact_80) == 80
    matched = _match_evidence_quote(f"“{exact_80}”", src_80)
    assert matched == exact_80
    assert matched is not None and 2 <= len(matched) <= 80 and matched in src_80

    spaced_src = "早上七点起床，先喝一杯温水，然后整理当天最重要的三件事，  晚上十点半前合上电脑看半小时纸质书，  这样整个礼拜都会睡得特别安稳，  醒来精力充沛。"
    tight_quote = spaced_src.replace("  ", "")[:80]
    matched_spaced = _match_evidence_quote(tight_quote, spaced_src)
    assert matched_spaced is not None and 2 <= len(matched_spaced) <= 80 and matched_spaced in spaced_src

    # Fabricated paraphrase is still strictly rejected.
    assert _match_evidence_quote("周末阳台阅读喝手冲", "周末在阳台喝手冲咖啡看书") is None


@pytest.mark.asyncio
async def test_consolidation_stops_extra_waves_once_max_candidates_reached():
    part1 = "第一段：" + "；".join(f"习惯事项{i}每晚坚持十分钟" for i in range(1, 6)) + "。" + ("补充记录。" * 60)
    part2 = "第二段：" + ("后续补充记录内容。" * 60)
    part3 = "第三段：" + ("末尾补充记录内容。" * 60)
    long_memo = f"{part1}\n\n{part2}\n\n{part3}"

    five_items = [
        {
            "memory_type": "habit_pattern",
            "content": f"我习惯每天坚持第{i}项晚间十分钟放松练习",
            "decision": "new",
            "related": None,
            "evidence": [{"source": "s1", "quote": f"习惯事项{i}每晚坚持十分钟"}],
        }
        for i in range(1, 6)
    ]
    llm = _ScriptedLLM([{"candidates": five_items}])
    res = await MemoryConsolidationService(Settings(_env_file=None), llm_override=llm).consolidate(
        memos=[{"id": "long-1", "kind": "memo", "content": long_memo}],
        max_chunk_chars=360,
    )
    assert len(llm.calls) == 1
    assert res.meta["chunks_processed"] == 1
    assert len(res.accepted_candidates) == 5


# ============================================================================
# 2. extraction_guards.py
# ============================================================================


@pytest.mark.parametrize(
    "beneficiary_text",
    [
        "伴侣喜欢在我难过时给我泡热茶安抚我",
        "家人平时习惯晚饭后陪我散步缓解压力",
        "对象习惯出门前帮我检查钥匙并提醒我带伞",
        "朋友在我焦虑时会耐心倾听我并支持我",
        "伴侣喜欢在天冷时替我提前温好牛奶照顾我",
    ],
)
def test_user_beneficiary_care_expressions_are_not_blocked_as_third_party_habits(beneficiary_text: str):
    assert is_third_party_habit(beneficiary_text) is False


@pytest.mark.parametrize(
    "pure_third_party",
    [
        "伴侣喜欢吃辣",
        "室友每天晚上11点跑步",
        "同事每晚十点半打游戏",
        "朋友习惯周末早上7点半去游泳",
        "家人平时不喝咖啡",
    ],
)
def test_pure_third_party_habits_remain_strictly_blocked(pure_third_party: str):
    assert is_third_party_habit(pure_third_party) is True


# ============================================================================
# 3. conflict_resolver.py
# ============================================================================


@pytest.mark.parametrize(
    ("prev_text", "cand_text"),
    [
        ("工作日习惯去公园跑步", "周末最近喜欢在家做瑜伽"),
        ("工作日早上在公司喝黑咖啡", "目前周末习惯在家喝热乌龙茶"),
        ("夏天平时习惯喝冰拿铁", "现在冬天更偏爱喝热红茶"),
        ("独处时喜欢安静看纸质书", "以后和朋友聚会喜欢一起去爬山"),
    ],
)
def test_everyday_time_adverbs_do_not_override_different_scope_coexistence(prev_text: str, cand_text: str):
    res = classify_conflict(
        {"content": cand_text},
        {"content": prev_text},
        "2026-12-20T08:00:00Z",
        "2026-12-01T08:00:00Z",
        now=NOW,
    )
    assert res.allow_candidate is True
    assert res.conflict_kind == "both_valid_different_scope"
    assert res.recommended_action == "review_keep_both"


@pytest.mark.parametrize(
    ("prev_text", "cand_text"),
    [
        ("以前习惯早起喝美式", "以前喜欢喝美式，现在习惯喝热乌龙茶"),
        ("工作日习惯去公园跑步", "现在改为周末在家做瑜伽，不再去公园跑步"),
        ("平时喜欢吃辣火锅", "从爱吃重辣变成偏好清淡饮食"),
        ("晚上习惯喝浓茶", "最近彻底戒掉晚上喝浓茶了"),
    ],
)
def test_explicit_shift_phrases_still_classify_as_temporal_correction(prev_text: str, cand_text: str):
    res = classify_conflict(
        {"content": cand_text},
        {"content": prev_text},
        "2026-12-20T08:00:00Z",
        "2026-12-01T08:00:00Z",
        now=NOW,
    )
    assert res.allow_candidate is True
    assert res.conflict_kind == "temporal_correction"


# ============================================================================
# 4. recap_engine.py
# ============================================================================


def test_recap_keeps_full_520_char_records_within_budget_and_only_degrades_when_exceeding():
    # 8 records of ~470 chars fit comfortably in 9,600 tokens -> ZERO truncation!
    body_470 = "这周记录：" + ("每天晚饭后去河边慢走二十分钟，回来顺手整理书桌和明日清单，睡前读几页纸质书让思绪慢慢静下来。" * 10)
    assert 450 <= len(body_470) <= 520
    memos_8 = [
        {"kind": "memo", "content": f"第{i}条 " + body_470[:470], "created_at": f"2026-12-{i:02d}T10:00:00+08:00"}
        for i in range(1, 9)
    ]
    comp = AssembleLongitudinalContextComponent(max_input_tokens=9600)
    assembled = comp._assemble({"scope": "memo", "memos": memos_8, "emotions": []})
    data = json.loads(assembled["recap_prompt_json"])
    assert assembled["token_budget"]["used_tokens"] <= 9600
    assert len(data["memos"]) == 8
    assert all(len(m["content"]) > 450 and "…" not in m["content"] for m in data["memos"])

    # Dense 30 records of 510 chars with mid-text correction exceed 9,600 tokens -> degrades cleanly within budget
    # while preserving mid-text correction clauses!
    corr_memo = (
        "原计划周六早起进山徒步准备好了装备。" * 7
        + "更正：因降温取消徒步改为在家休息。"
        + "其余时间准备安静看电影喝热茶休息。" * 7
    )[:510]
    memos_30 = [
        {"kind": "memo", "content": f"第{i:02d}笔 " + corr_memo[:500], "created_at": f"2026-12-{(i % 25) + 1:02d}T10:00:00+08:00"}
        for i in range(30)
    ]
    dense = comp._assemble({"scope": "memo", "memos": memos_30, "emotions": []})
    dense_data = json.loads(dense["recap_prompt_json"])
    assert dense["token_budget"]["used_tokens"] <= 9600
    assert any("更正：因降温取消徒步" in m["content"] for m in dense_data["memos"])
    assert any(len(m["content"]) <= 360 for m in dense_data["memos"])


@pytest.mark.asyncio
async def test_recap_cleans_unsupported_blocks_before_audit_and_retries_once_on_compliance_failure():
    # 1. Unsupported longitudinal_trend / cross_domain_connections echoing internal field names
    # are cleaned FIRST, so the clean letter succeeds on attempt 1 without false RECAP_OUTPUT_BLOCKED!
    llm_clean_first = _ScriptedLLM(
        [
            {
                "title": "平稳收尾的一周",
                "summary": "这周你按部就班推进了手头的整理计划，还记得在睡前给自己留出安静的阅读时间。",
                "advice": "下周继续按自己舒服的步调慢慢来就好。",
                "cross_domain_connections": ["因为缺少 emotions 和 space_group 暂无法分析"],
                "longitudinal_trend": "由于 previous_reviews 为空暂无跨周期对比",
            }
        ]
    )
    res_ok = await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm_clean_first).generate_recap(
        scope="memo",
        period_label="最近两周",
        memos=[{"kind": "memo", "content": "每天睡前看半小时纸质书"}],
        emotions=[],
        previous_reviews=[],
    )
    assert len(llm_clean_first.calls) == 1
    assert res_ok.privacy_audit["passed"] is True
    assert res_ok.letter["cross_domain_connections"] == []
    assert res_ok.letter["longitudinal_trend"] == ""

    # 2. Compliance violation in summary triggers 1 rewrite retry; clean rewrite succeeds!
    llm_retry_ok = _ScriptedLLM(
        [
            {
                "title": "慢慢缓过气的一周",
                "summary": "在 space_group 1 里的记录显示你这周有些疲惫，但周末散步后轻松了不少。",
                "advice": "忙碌间隙记得起身倒杯温水歇几分钟。",
                "cross_domain_connections": [],
                "longitudinal_trend": "",
            },
            {
                "title": "慢慢缓过气的一周",
                "summary": "这周忙碌时你感到有些疲惫，不过到了周末去户外散步后整个人松弛了不少。",
                "advice": "忙碌间隙记得起身倒杯温水歇几分钟。",
                "cross_domain_connections": [],
                "longitudinal_trend": "",
            },
        ]
    )
    res_rewritten = await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm_retry_ok).generate_recap(
        scope="emotion",
        period_label="最近两周",
        emotions=[{"mood": "疲惫", "content": "周末散步后轻松了不少", "is_companion": True}],
    )
    assert len(llm_retry_ok.calls) == 2
    assert "合规改写" in llm_retry_ok.calls[1][0]["content"]
    assert res_rewritten.privacy_audit["passed"] is True
    assert "space_group" not in res_rewritten.letter["summary"]

    # 3. Persistent compliance violation after 1 retry still raises RECAP_OUTPUT_BLOCKED.
    bad = {
        "title": "情绪回顾",
        "summary": "在 space_kind 和 updated_at 里能看到你这周很忙。",
        "advice": "这周末多睡一会儿好好休息。",
    }
    llm_fail = _ScriptedLLM([bad, bad])
    with pytest.raises(PermissionError, match="RECAP_OUTPUT_BLOCKED"):
        await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm_fail).generate_recap(
            scope="emotion",
            period_label="最近两周",
            emotions=[{"mood": "累", "content": "这周有点累"}],
        )
    assert len(llm_fail.calls) == 2


def test_recap_persona_prompt_and_emotion_space_kind_anonymization():
    prompt = recap_engine._RECAP_SYSTEM_PROMPT
    assert "狗猫" in prompt
    assert "不要写署名或英文落款" in prompt
    assert "不要把同一句话或同一件事在三个字段里反复复述" in prompt

    assembled = AssembleLongitudinalContextComponent()._assemble(
        {
            "scope": "emotion",
            "emotions": [
                {
                    "mood": "平静",
                    "content": "一个人在家泡茶看书很安心",
                    "space": "11111111-2222-3333-4444-555555555555",
                    "space_name": "秘密独处小屋",
                    "is_companion": True,
                    "created_at": "2026-12-20T10:00:00Z",
                },
                {
                    "mood": "开心",
                    "content": "一起做饭聊天很放松",
                    "space": "66666666-7777-8888-9999-000000000000",
                    "space_name": "我们的共享小家",
                    "is_companion": False,
                    "created_at": "2026-12-21T10:00:00Z",
                },
                {
                    "mood": "释然",
                    "content": "晚风吹过舒服很多",
                    "space_kind": "solo",
                    "created_at": "2026-12-22T10:00:00Z",
                },
            ],
        }
    )
    raw = assembled["recap_prompt_json"]
    assert "11111111-" not in raw and "66666666-" not in raw
    assert "秘密独处小屋" not in raw and "我们的共享小家" not in raw
    items = json.loads(raw)["emotions"]
    assert [e.get("space_kind") for e in items] == ["solo", "shared", "solo"]

    # Internal field name space_kind must never leak into user-facing recap output
    leak_audit = audit_recap_output(
        {
            "title": "近期小回顾",
            "summary": "在 space_kind 为 solo 的时候你明显放松了许多。",
            "advice": "周末继续留一点独处时间。",
        }
    )
    assert leak_audit.passed is False and "INTERNAL_METADATA_LEAK" in leak_audit.violations


# ============================================================================
# 5. background.py
# ============================================================================


def test_dual_track_recap_threshold_and_non_redundant_summary_assembly():
    # Standard track: 4 records, >= 60 chars -> eligible
    ok_std, cnt_std, chars_std = evaluate_recap_record_gate(
        [{"content": "这周坚持早起十分钟拉伸身体感觉轻松"} for _ in range(4)]
    )
    assert ok_std is True and cnt_std == 4 and chars_std >= 60

    # Deep track: 2 long records totaling >= 180 chars -> eligible
    deep_entry = "这周认真梳理了工作和生活的边界，发现每当连续加班超过两天时情绪就容易紧绷，后来试着在晚上十点半前合上电脑去楼下走一圈，睡眠踏实了许多。"
    ok_deep, cnt_deep, chars_deep = evaluate_recap_record_gate(
        [{"content": deep_entry * 2}, {"content": deep_entry * 2}]
    )
    assert ok_deep is True and cnt_deep == 2 and chars_deep >= 180

    # Low volume: 2 short items MUST still skip!
    ok_short, _, _ = evaluate_recap_record_gate([{"content": "买牛奶"}, {"content": "去散步"}])
    assert ok_short is False

    # Single huge item (only 1 record) MUST still skip!
    ok_one, _, _ = evaluate_recap_record_gate([{"content": deep_entry * 5}])
    assert ok_one is False

    # 3 medium items totaling < 180 chars MUST still skip!
    ok_three, _, _ = evaluate_recap_record_gate([{"content": "今天整理了桌面和衣柜心情挺平静" * 2} for _ in range(3)])
    assert ok_three is False

    # Non-redundant summary assembly skips paraphrased duplicates and keeps genuinely distinct additions
    summary = "这两周你坚持每周三次夜跑，晚上睡眠质量踏实了很多，整个人的生活节奏慢慢稳住了。"
    dup_conn = "坚持每周三次夜跑后，晚上睡眠质量踏实了很多"
    fresh_conn = "白天的待办集中处理后，傍晚焦虑感明显回落"
    dup_trend = "每周三次夜跑让你的晚上睡眠质量踏实了很多，节奏慢慢稳住"
    fresh_trend = "相比前三期经常在周中疲惫中断，这一期你更能顺应体感微调节奏。"

    merged_dedup = assemble_recap_summary(summary, [dup_conn, fresh_conn, fresh_conn + "。"], dup_trend)
    assert "生活与情绪的呼应：" + fresh_conn in merged_dedup
    assert dup_conn not in merged_dedup
    assert "这段时间的变化：" not in merged_dedup

    merged_full = assemble_recap_summary(summary, [fresh_conn], fresh_trend)
    assert "生活与情绪的呼应：" + fresh_conn in merged_full
    assert "这段时间的变化：" + fresh_trend in merged_full


@pytest.mark.asyncio
async def test_run_recap_cycle_honors_dual_track_with_legacy_sql_gate_and_dedups_output():
    claimed = False
    finished_payload = None
    long_a = "这周在项目上线前连续开了三天复盘会，原本觉得节奏特别紧绷、整个人像绷紧的弦，但周四晚上决定提前一小时收工去河边散步吹风，回来后发现思路反而清晰很多，晚上也顺利在十一点前安心睡着了。"
    long_b = "周末刻意没有把日程排太满，上午慢慢煮了手冲咖啡整理书桌，把搁置了两周的报销单、体检报告和旅行照片一并分类归档，下午在阳台晒着太阳读完了半本小说，整个人恢复了不少能量和久违的踏实感。"
    assert len(long_a) + len(long_b) >= 180

    class DualTrackSupabase:
        async def rpc_as_admin(self, fn_name: str, params: dict):
            nonlocal claimed, finished_payload
            if fn_name == "claim_review_job":
                if claimed:
                    return None
                claimed = True
                return {"id": "rev-deep-1", "token": "tok-deep-1"}
            if fn_name == "review_job_context":
                return {
                    "scope": "memo",
                    "period_start": "2026-12-01T00:00:00Z",
                    "period_end": "2026-12-15T00:00:00Z",
                    "records": [{"content": long_a}, {"content": long_b}],
                    # Legacy SQL gate computed n>=4 and chars>=60 -> False, even though deep track qualifies.
                    "gate": {
                        "min_records": 4,
                        "min_chars": 60,
                        "valid_records": 2,
                        "valid_chars": len(long_a) + len(long_b),
                        "eligible": False,
                    },
                    "previous_review": None,
                    "relationship_ids": [],
                    "confirmed_memories": [],
                }
            if fn_name == "review_job_cross_domain_enrichment":
                return {
                    "companion_scope": "emotion",
                    "companion_allowed": True,
                    "companion_records": [{"mood": "平静", "content": "散步和晒太阳让心情稳了很多"}],
                    "previous_reviews": [],
                }
            if fn_name == "finish_review_job":
                finished_payload = params
                return None
            raise AssertionError(fn_name)

    class FakeRecap:
        async def generate_recap(self, **_kwargs):
            return SimpleNamespace(
                letter={
                    "title": "给忙碌留出呼吸感的两周",
                    "summary": "这两周你在高强度的项目节奏里学会了主动刹车，去河边散步和周末整理书桌让你重新找回了踏实感。",
                    "advice": "下周期继续在周中给自己留一个不用赶进度的傍晚吧。",
                    "cross_domain_connections": [
                        "高强度的项目节奏里主动去河边散步找回了踏实感",  # covered by summary
                        "周末放下赶进度后情绪恢复得更快",  # distinct
                    ],
                    "longitudinal_trend": "",
                }
            )

    settings = Settings(_env_file=None, llm_api_key="fake-llm")
    orch = BackgroundWorkerOrchestrator(
        settings,
        DualTrackSupabase(),  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        FakeRecap(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    stats = await orch.run_recap_cycle()
    assert stats == {"done": 1, "skipped": 0, "failed": 0}
    assert finished_payload is not None and finished_payload["result"] is not None
    saved_summary = finished_payload["result"]["summary"]
    assert "周末放下赶进度后情绪恢复得更快" in saved_summary
    assert "高强度的项目节奏里主动去河边散步找回了踏实感" not in saved_summary


@pytest.mark.asyncio
async def test_mango_drain_continues_on_full_page_and_stops_on_tail_or_all_failures():
    pages = [
        [
            {"user_id": f"u-{i}", "relationship_id": f"r-{i}", "source_watermark": "wm", "source_refs": []}
            for i in range(5)
        ],
        [
            {"user_id": "u-5", "relationship_id": "r-5", "source_watermark": "wm", "source_refs": []},
            {"user_id": "u-6", "relationship_id": "r-6", "source_watermark": "wm", "source_refs": []},
        ],
    ]
    list_calls = 0
    sent_users: list[str] = []
    marked_users: list[str] = []

    class MangoBacklogSupabase:
        async def rpc_as_admin(self, fn_name: str, params: dict):
            nonlocal list_calls
            if fn_name == "worker_lease":
                return True
            if fn_name == "list_mango_care_candidates":
                list_calls += 1
                return pages.pop(0) if pages else []
            if fn_name == "read_mango_care_candidate":
                return {
                    "relationship_id": params["p_relationship"],
                    "source_watermark": params["p_source_watermark"],
                    "source_refs": [],
                    "recent_emotions": [{"mood": "疲倦", "content": "有点累"}],
                    "open_todos": [],
                    "recent_cards": [],
                }
            if fn_name == "send_mango_care_card":
                sent_users.append(params["p_user"])
                return f"card-{params['p_user']}"
            if fn_name == "mark_mango_care_evaluated":
                marked_users.append(params["p_owner"])
                return True
            raise AssertionError(fn_name)

    class AlternatingCare:
        async def evaluate(self, **_kwargs):
            # Alternate send vs skip so page 1 has 3 sent + 2 skipped (total 5 == p_limit)
            idx = len(sent_users) + len(marked_users)
            if idx % 2 == 0:
                return SimpleNamespace(should_send=True, kind="message", content="辛苦啦，今晚早点歇一歇吧。")
            return SimpleNamespace(should_send=False, kind="message", content="")

    settings = Settings(
        _env_file=None,
        llm_api_key="fake-llm",
        mango_care_window_hours_cst="0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23",
    )
    orch = BackgroundWorkerOrchestrator(
        settings,
        MangoBacklogSupabase(),  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        AlternatingCare(),  # type: ignore[arg-type]
    )
    await orch._drain("mango")
    assert list_calls == 2
    assert not pages
    assert len(sent_users) + len(marked_users) == 7

    # Guard against spin loop when every item in a full batch throws an error
    error_calls = 0

    class FailingMangoSupabase:
        async def rpc_as_admin(self, fn_name: str, params: dict):
            nonlocal error_calls
            if fn_name == "worker_lease":
                return True
            if fn_name == "list_mango_care_candidates":
                error_calls += 1
                return [
                    {"user_id": f"e-{i}", "relationship_id": f"re-{i}", "source_watermark": "wm", "source_refs": []}
                    for i in range(5)
                ]
            if fn_name == "read_mango_care_candidate":
                raise TimeoutError("transient outage")
            raise AssertionError(fn_name)

    orch_fail = BackgroundWorkerOrchestrator(
        settings,
        FailingMangoSupabase(),  # type: ignore[arg-type]
        DualDomainMemoryService(settings),
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        AlternatingCare(),  # type: ignore[arg-type]
    )
    await orch_fail._drain("mango")
    assert error_calls == 1
