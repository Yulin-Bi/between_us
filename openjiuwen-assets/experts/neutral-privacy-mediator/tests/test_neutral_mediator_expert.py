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


@pytest.mark.asyncio
async def test_neutral_mediator_allows_confirmed_public_and_shared_original_while_shielding_private() -> None:
    llm = FakeLLM(
        [
            {
                "title": "周六滨江公园散步与咖啡",
                "summary": "周六下午两点在滨江公园散步吹吹风，顺路喝杯咖啡，预算按人均不超过 150 元掌握。",
                "reason": "既照顾到轻松透气的节奏，又稳稳守住双方确认的地点与 150 元预算上限。",
                "steps": [
                    "周六下午两点在滨江公园入口碰面",
                    "散步吹风后按各自状态决定是否顺路喝杯咖啡，总花销控制在人均 150 元内",
                ],
            }
        ]
    )
    expert = NeutralPrivacyMediatorExpert(model=llm)
    out = await expert.mediate(
        briefs=[
            {
                "approved_brief": "希望周六下午两点在滨江公园散步，人均预算不超过 150 元。",
                "original_brief": "这周加班太累只想去滨江公园吹吹风，周六下午两点见。",
                "share_with_peer": True,
                "share_original": True,
            },
            {
                "approved_brief": "同意周六下午两点在滨江公园，想顺便喝杯咖啡，预算 150 元内可以。",
                "private_original": "最近打算秘密报班学摄影，先别告诉对方，预算别超就行。",
                "share_with_peer": False,
            },
        ],
    )
    assert llm.calls == 1
    assert "shared_original" in llm.prompts[0]
    assert "private_context_only" in llm.prompts[0]
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is False
    assert "滨江公园" in out.proposal["summary"] and "150" in out.proposal["summary"]


@pytest.mark.asyncio
async def test_neutral_mediator_catches_odd_offset_private_original_and_revision_feedback_leak() -> None:
    llm = FakeLLM(
        [
            {
                "title": "周末短途放松方案",
                "summary": "考虑到打算秘密报班学摄影的开销压力，建议本周选免费公园散步。",
                "reason": "平衡双方预算和休息节奏。",
                "steps": ["周六下午公园散步一小时"],
            },
            {
                "title": "周末低成本轻松散步方案",
                "summary": "双方都偏好轻松且开销透明的安排，建议周六下午选择免费公园散步并灵活安排简餐。",
                "reason": "用低成本、可随时调整节奏的近郊安排同时照顾放松心情与预算上限。",
                "steps": ["周六下午两点在就近公园散步", "按预算上限灵活选择简餐或饮品"],
            },
        ]
    )
    expert = NeutralPrivacyMediatorExpert(model=llm)
    out = await expert.mediate(
        briefs=[
            {
                "approved_brief": "希望控制周末花销在 150 元内。",
                "private_original": "我打算秘密报班学摄影，这月要省钱。",
                "share_with_peer": False,
            },
            {"approved_brief": "周末想出去透气放松一下。"},
        ],
        revision_feedback="希望下午两点后再出门，上午想多睡一会儿。",
    )
    assert llm.calls == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    assert "摄影" not in out.proposal["summary"]
