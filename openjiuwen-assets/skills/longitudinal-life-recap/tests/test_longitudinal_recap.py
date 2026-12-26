from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from scripts.longitudinal_recap import (  # noqa: E402
    LongitudinalRecapSkill,
    ProfileSummaryCache,
    build_layered_summary,
)


class FakeRecapLLM:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.last_prompt = ""

    async def invoke(self, messages, **kwargs):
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
