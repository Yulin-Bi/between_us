from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from scripts.longitudinal_recap import (  # noqa: E402
    SKILL_VERSION,
    LongitudinalRecapSkill,
    ProfileSummaryCache,
    assemble_recap_summary,
    build_layered_summary,
    compute_rollover_start,
    evaluate_recap_gate,
)


class FakeRecapLLM:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.last_system_prompt = ""
        self.last_prompt = ""

    async def invoke(self, messages, **kwargs):
        self.last_system_prompt = str(messages[0].content)
        self.last_prompt = str(messages[-1].content)
        return SimpleNamespace(parser_content=self._payload, content="")


@pytest.mark.asyncio
async def test_longitudinal_recap_respects_token_budget_and_cross_domain_output() -> None:
    fake = FakeRecapLLM(
        {
            "title": "忙碌缝隙里给自己留了喘息",
            "summary": "这周前半段工作节奏很紧，情绪也在周四晚上明显偏沉；但比起上一周期一直硬扛到周末，这次你已经开始主动提醒自己留出缓冲时间。",
            "advice": "下周中段如果再次遇到连续会议，试着在晚饭后留出 10 分钟什么都不看、只喝杯温水。",
            "cross_domain_connections": ["周二至周四的连续加班待办与周四晚上的疲惫情绪直接同步出现"],
            "longitudinal_trend": "相比前两期，你在高压时自我觉察提前了，开始主动安排放松节点。",
        }
    )
    skill = LongitudinalRecapSkill(model=fake, max_input_tokens=600)
    res = await skill.generate_recap(
        period_label="2026 第 49 周",
        memos=[{"content": f"加班冲刺任务 {i}", "kind": "todo"} for i in range(40)],
        emotions=[{"mood": "疲惫", "content": "周四晚上特别累"}],
        previous_reviews=[
            {"title": "第 47 周", "summary": "连轴转到周末崩溃"},
            {"title": "第 48 周", "summary": "开始尝试提前半小时收工"},
        ],
        strategy_rules=["疲惫时优先建议 10 分钟内的安静休息小行动"],
    )
    assert res.token_budget["used_tokens"] <= 600
    assert res.token_budget["memo_count"] < 40
    assert res.token_budget["previous_review_count"] == 2
    assert len(res.letter["cross_domain_connections"]) == 1
    assert "优先建议 10 分钟内的安静休息小行动" in fake.last_prompt
    assert res.workflow_meta["version"] == SKILL_VERSION == "1.2.0"


@pytest.mark.asyncio
async def test_layered_l2_l1_l0_packing_lifts_hard_caps_and_preserves_corrections() -> None:
    long_note = (
        "周初原计划连续五天去健身房做力量训练，并安排了三次长跑。"
        + "期间整理了大量项目交付材料和周会纪要，每天节奏都安排得很满。" * 4
        + "周四身体偏累，更正：改为每周两次轻松散步，不再强迫夜跑。"
    )
    layered = build_layered_summary(long_note)
    assert layered.compressed is True
    assert 0 < len(layered.l0) < len(layered.l1) < len(layered.l2)
    assert "改为每周两次轻松散步" in layered.l1

    fake = FakeRecapLLM(
        {
            "title": "循序渐进的节奏调整",
            "summary": "多期复盘显示你从硬撑冲刺逐渐转向弹性安排，能够根据体力及时下调负荷并留出恢复窗口。",
            "advice": "继续保持晚间轻散步的习惯，忙季先稳住睡眠底线。",
            "cross_domain_connections": ["高密度会议周与体力透支同步出现"],
            "longitudinal_trend": "连续六期呈现从硬扛到主动调节的正向趋势。",
        }
    )
    skill = LongitudinalRecapSkill(model=fake, max_input_tokens=1800)
    res = await skill.generate_recap(
        period_label="2026 第 50 周",
        previous_reviews=[
            {"title": f"第 {43 + i} 周", "summary": long_note} for i in range(6)
        ],
        confirmed_memories=[f"稳定个人偏好第 {i} 条：喜欢低压力沟通" for i in range(10)],
    )
    assert res.token_budget["used_tokens"] <= 1800
    assert res.token_budget["previous_review_count"] > 4  # Lifted old 4-review hard cap via L1/L0 degradation
    assert res.token_budget["confirmed_memory_count"] > 8  # Lifted old 8-memory hard cap


def test_profile_summary_cache_invalidates_on_source_version_or_revocation() -> None:
    cache = ProfileSummaryCache()
    v1_sources = [{"id": "m1", "version": 1}, {"id": "m2", "version": 1}]
    cache.put("user_a", v1_sources, "温和慢热、偏好先倾听再建议")
    assert cache.get("user_a", v1_sources) == "温和慢热、偏好先倾听再建议"

    # Any edit (version bump) or forget/revoke immediately invalidates cache
    assert cache.get("user_a", [{"id": "m1", "version": 2}, {"id": "m2", "version": 1}]) is None
    cache.put("user_a", v1_sources, "重新生成的画像")
    assert cache.get("user_a", [{"id": "m1", "version": 1}]) is None


def test_evaluate_recap_gate_dual_track_standard_and_deep_entries() -> None:
    # Standard track: >=4 valid records AND >=60 non-whitespace chars
    ok, cnt, chars = evaluate_recap_gate(
        [{"content": "今天整理了周计划并完成了核心模块联调。"} for _ in range(4)]
    )
    assert ok is True
    assert cnt == 4
    assert chars >= 60

    # 4 records but below 60 chars fails
    ok_short, cnt_short, chars_short = evaluate_recap_gate(
        [{"content": "吃午饭了"}, {"content": "去散步了"}, {"content": "早点休息"}, {"content": "喝杯温水"}]
    )
    assert ok_short is False
    assert cnt_short == 4
    assert chars_short < 60

    # Deep-entry track: 2 rich long records (>=180 chars total) pass so low-frequency essays are never dropped
    essay = "这周在反复权衡节奏，把几个长期拖延的事项拆分成了半小时可以落地的小步子，晚上也特意留出了不看手机的放空时间，整个人从紧绷慢慢缓过来了。" * 2
    assert len(essay) >= 90
    ok_deep, cnt_deep, chars_deep = evaluate_recap_gate(
        [{"content": essay}, {"content": essay}, {"content": "嗯"}, {"content": "   "}]
    )
    assert ok_deep is True
    assert cnt_deep == 2
    assert chars_deep >= 180

    # Single essay with >=180 chars still rejected (requires >=2 records)
    ok_single, cnt_single, chars_single = evaluate_recap_gate([{"content": essay * 2}])
    assert ok_single is False
    assert cnt_single == 1
    assert chars_single >= 180

    # Empty or invalid items return (False, 0, 0)
    assert evaluate_recap_gate([None, {}, {"content": "a"}]) == (False, 0, 0)


def test_compute_rollover_start_respects_28_day_cap_and_consent_boundary() -> None:
    utc = timezone.utc
    period_start = datetime(2026, 12, 14, 0, 0, tzinfo=utc)
    consent_old = datetime(2026, 10, 1, 0, 0, tzinfo=utc)

    # Normal rollover from prior 14-day skipped window
    prev_14d = period_start - timedelta(days=14)
    assert compute_rollover_start(period_start, prev_14d, consent_old) == prev_14d

    # Clamped to max_days=28 when prior skipped window is 45 days old
    prev_45d = period_start - timedelta(days=45)
    assert compute_rollover_start(period_start, prev_45d, consent_old, max_days=28) == (
        period_start - timedelta(days=28)
    )

    # Clamped by processing_since consent boundary (never leaks pre-consent records)
    consent_recent = period_start - timedelta(days=5)
    assert compute_rollover_start(period_start, prev_14d, consent_recent, max_days=28) == consent_recent

    # When no prior skipped window exists, preserve effective start (clamped forward by consent if needed)
    assert compute_rollover_start(period_start, None, consent_old) == period_start
    consent_future = period_start + timedelta(days=2)
    assert compute_rollover_start(period_start, prev_14d, consent_future) == consent_future

    # ISO string inputs & explicit period_end anchor matching SQL `cutoff - 28 days`
    rolled_iso = compute_rollover_start(
        "2026-12-14T00:00:00Z",
        "2026-11-20T00:00:00Z",
        "2026-10-01T00:00:00Z",
        max_days=28,
        period_end="2026-12-28T00:00:00Z",
    )
    assert rolled_iso == datetime(2026, 11, 30, 0, 0, tzinfo=utc)


@pytest.mark.asyncio
async def test_scope_differentiation_and_personal_style_guidance() -> None:
    sample_letter = {
        "title": "稳住节奏的一周",
        "summary": "这周把三个积压事项顺手清掉了，周四虽然赶工偏忙但周五主动留出半天做整理，整体步调比上一周期更从容。",
        "advice": "下周初先挑一件十五分钟能收尾的小待办开局，慢慢带起手感。",
        "cross_domain_connections": ["周四集中清项后周五整体松弛了不少"],
        "longitudinal_trend": "相比上期临时抱佛脚，这周提前拆分节点的意识更稳了。",
    }
    fake_memo = FakeRecapLLM(sample_letter)
    skill_memo = LongitudinalRecapSkill(model=fake_memo, max_input_tokens=600)
    res_memo = await skill_memo.generate_recap(
        scope="memo",
        period_label="2026 第 51 周",
        memos=[{"content": f"完成重要任务节点 {i}", "kind": "todo"} for i in range(25)],
        emotions=[{"mood": "平静", "content": f"心情流水记录 {i}"} for i in range(25)],
        previous_reviews=[
            {"scope": "memo", "title": "上期生活回顾", "summary": "节奏紧凑"},
            {"scope": "emotion", "title": "上期情绪回顾", "summary": "情绪略疲惫"},
        ],
        style_guidance=[
            "表达篇幅偏精简凝练，重点直截了当。",
            "泄露字段 owner_id 不应进入提示词",
            "包含 123e4567-e89b-12d3-a456-426614174000 应被拦截",
        ],
    )
    assert "当前视角：memo" in fake_memo.last_system_prompt
    assert "表达篇幅偏精简凝练，重点直截了当。" in fake_memo.last_system_prompt
    assert "owner_id" not in fake_memo.last_system_prompt
    assert "123e4567-e89b-12d3-a456-426614174000" not in fake_memo.last_system_prompt
    assert res_memo.token_budget["scope"] == "memo"
    assert res_memo.token_budget["previous_review_count"] == 1
    assert res_memo.token_budget["memo_count"] > res_memo.token_budget["emotion_count"]

    fake_emo = FakeRecapLLM(sample_letter)
    skill_emo = LongitudinalRecapSkill(model=fake_emo, max_input_tokens=600)
    res_emo = await skill_emo.generate_recap(
        scope="emotion",
        period_label="2026 第 51 周",
        memos=[{"content": f"完成重要任务节点 {i}", "kind": "todo"} for i in range(25)],
        emotions=[{"mood": "平静", "content": f"心情流水记录 {i}"} for i in range(25)],
        previous_reviews=[
            {"scope": "memo", "title": "上期生活回顾", "summary": "节奏紧凑"},
            {"scope": "emotion", "title": "上期情绪回顾", "summary": "情绪略疲惫"},
        ],
    )
    assert "当前视角：emotion" in fake_emo.last_system_prompt
    assert res_emo.token_budget["scope"] == "emotion"
    assert res_emo.token_budget["previous_review_count"] == 1
    assert res_emo.token_budget["emotion_count"] > res_emo.token_budget["memo_count"]

    with pytest.raises(ValueError, match="Unsupported recap scope"):
        await skill_emo.generate_recap(scope="invalid_scope")  # type: ignore[arg-type]


def test_assemble_recap_summary_deduplicates_with_065_bigram_overlap() -> None:
    summary = "周二至周四连续加班赶版本，周四晚上情绪明显疲惫；但比起前两周，你已经开始在晚饭后主动散步缓冲。"
    # Highly overlapping connection (>=0.65 bigram overlap with summary) should be dropped
    dup_conn = "周二至周四连续加班赶版本与周四晚上情绪明显疲惫同步出现"
    # Distinct connection should be kept
    fresh_conn = "周六早晨睡到自然醒后，整天注意力恢复得很快"
    # Near-duplicate of fresh_conn should also be dropped
    dup_second = "周六早晨睡到自然醒后整天注意力恢复很快"
    # Overlapping trend should be dropped
    dup_trend = "比起前两周，你已经开始在晚饭后主动散步缓冲情绪"

    assembled = assemble_recap_summary(
        summary,
        connections=[dup_conn, fresh_conn, dup_second],
        trend=dup_trend,
    )
    assert summary in assembled
    assert "生活与情绪的呼应：" + fresh_conn in assembled
    assert dup_conn not in assembled
    assert dup_second not in assembled
    assert "这段时间的变化：" not in assembled

    # Distinct trend is appended cleanly
    distinct_trend = "连续三期记录里，你应对高压周的恢复速度正在稳步加快。"
    assembled_with_trend = assemble_recap_summary(summary, connections=[fresh_conn], trend=distinct_trend)
    assert "这段时间的变化：" + distinct_trend in assembled_with_trend
