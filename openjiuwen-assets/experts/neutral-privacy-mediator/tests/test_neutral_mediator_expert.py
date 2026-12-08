from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

EXPERT_ROOT = Path(__file__).resolve().parents[1]
if str(EXPERT_ROOT) not in sys.path:
    sys.path.insert(0, str(EXPERT_ROOT))

from workflow.mediator_workflow import NeutralPrivacyMediatorExpert  # noqa: E402


class FakeLLM:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = responses
        self.calls = 0
        self.prompts: list[str] = []

    async def invoke(self, messages, **kwargs):
        self.prompts.append(str(messages[-1].content))
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return SimpleNamespace(parser_content=self._responses[idx], content="")


@pytest.mark.asyncio
async def test_neutral_mediator_expert_produces_clean_proposal() -> None:
    llm = FakeLLM(
        [
            {
                "title": "周六先各自充电，傍晚一起散步吃饭",
                "summary": "双方既需要把一周忙碌后的精力补回来，也珍惜彼此相伴的轻松时光，建议白天充分休息、傍晚再碰面。",
                "reason": "把休息与相聚错开在同一天的不同时段，既不赶行程也不牺牲陪伴。",
                "steps": [
                    "周六上午不设闹钟，各自按舒服的节奏补觉与放空",
                    "傍晚 17:30 碰面，一起散步 30 分钟后吃一顿轻松晚饭",
                ],
            }
        ]
    )
    expert = NeutralPrivacyMediatorExpert(model=llm)
    out = await expert.mediate(
        briefs=[
            {"approved_brief": "连续加班快撑不住了，周六白天只想一个人睡到自然醒"},
            {"approved_brief": "好久没一起出去玩了，希望周六至少能一起吃顿饭散散步"},
        ],
        shared_facts=["双方都希望周末节奏轻松"],
    )
    assert llm.calls == 1
    assert "周六白天只想一个人睡到自然醒" in llm.prompts[0]
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is False
    assert len(out.proposal["steps"]) == 2


@pytest.mark.asyncio
async def test_neutral_mediator_expert_auto_rewrites_leaked_draft() -> None:
    llm = FakeLLM(
        [
            {
                "title": "排期折中方案",
                "summary": "一方抱怨测试时间完全不够用，另一方希望提前上线。",
                "reason": "需要在交付节奏与质量保障之间寻找平衡。",
                "steps": ["周三前冻结核心需求范围"],
            },
            {
                "title": "分阶段冻结与灰度验证方案",
                "summary": "各方既重视按期交付，也同样看重线上稳定性，建议将核心能力与边缘优化分两批发布。",
                "reason": "通过提前锁定主干范围与灰度验证，同时照顾进度节奏与质量底线。",
                "steps": ["周三 18:00 前冻结主干范围", "周四起预留 24 小时灰度回归窗口"],
            },
        ]
    )
    expert = NeutralPrivacyMediatorExpert(model=llm)
    out = await expert.mediate(
        briefs=[
            "测试时间完全不够用，强行上线风险太大",
            "业务方催着下周一演示，希望尽量按期交付",
        ]
    )
    assert llm.calls == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    assert "灰度" in out.proposal["title"]
