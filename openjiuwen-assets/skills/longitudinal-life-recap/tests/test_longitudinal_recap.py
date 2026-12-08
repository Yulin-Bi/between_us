from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from scripts.longitudinal_recap import LongitudinalRecapSkill  # noqa: E402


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
    assert res.token_budget["memo_count"] < 40  # Token budget trimmed excess memos cleanly
    assert res.token_budget["previous_review_count"] == 2
    assert len(res.letter["cross_domain_connections"]) == 1
    assert "优先建议 10 分钟内的安静休息小行动" in fake.last_prompt
