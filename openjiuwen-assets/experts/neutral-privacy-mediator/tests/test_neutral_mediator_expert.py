from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

EXPERT_ROOT = Path(__file__).resolve().parents[1]
if str(EXPERT_ROOT) not in sys.path:
    sys.path.insert(0, str(EXPERT_ROOT))

from rails.privacy_audit_rail import audit_private_disclosure  # noqa: E402
from workflow.mediator_workflow import (  # noqa: E402
    NeutralPrivacyMediatorExpert,
    public_intent,
    withheld_clauses,
)


class FakeLLM:
    def __init__(self, responses: list[dict | str]) -> None:
        self._responses = responses
        self.calls = 0
        self.prompts: list[str] = []

    async def invoke(self, messages, **kwargs):
        self.prompts.append(str(messages[-1].content))
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        item = self._responses[idx]
        if isinstance(item, dict):
            return SimpleNamespace(parser_content=item, content="")
        return SimpleNamespace(parser_content=None, content=item)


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


@pytest.mark.asyncio
async def test_shared_public_agreement_allowed_while_private_reason_still_blocked() -> None:
    briefs = [
        {
            "approved_brief": "希望每周三晚上八点一起做饭，每周买菜预算控制在 150 元内。",
            "private_original": (
                "我想每周三晚上八点一起做饭，每周买菜预算控制在 150 元内，"
                "主要是最近被主管批评压力太大怕聊工作吵架。"
            ),
            "share_with_peer": False,
        },
        {
            "approved_brief": "同意每周三晚上八点一起做饭，希望下班后轻松一点。",
        },
    ]

    # 1) Shared >=8-char public agreement passes without false-positive VERBATIM_QUOTE_LEAK.
    clean_llm = FakeLLM(
        [
            {
                "title": "每周三晚上八点一起做饭的小约定",
                "summary": "建议固定每周三晚上八点一起做饭，每周买菜预算控制在 150 元内，晚饭时段保持轻松节奏。",
                "reason": "明确的时间点与买菜预算可以降低临时沟通成本，让下班后的共同相处更舒心。",
                "steps": [
                    "每周三晚上八点一起做饭，提前一天选好两道简单家常菜",
                    "每周买菜预算控制在 150 元内，餐后轮流收拾厨房",
                ],
            }
        ]
    )
    expert_clean = NeutralPrivacyMediatorExpert(model=clean_llm)
    clean_out = await expert_clean.mediate(briefs=briefs)
    assert clean_llm.calls == 1
    assert clean_out.privacy_audit["passed"] is True
    assert clean_out.privacy_audit["rewrote_for_privacy"] is False
    assert "每周三晚上八点一起做饭" in clean_out.proposal["summary"]

    # 2) Unshared private reason in the same private_original is still 100% caught & rewritten.
    leaking_llm = FakeLLM(
        [
            {
                "title": "周三晚间放松做饭安排",
                "summary": "考虑到最近被主管批评压力太大怕聊工作吵架，建议每周三晚上八点一起做饭。",
                "reason": "减少工作话题压力并保持稳定相处。",
                "steps": ["每周三晚上八点一起做饭并轻松聊天"],
            },
            {
                "title": "每周三晚上八点轻松做饭约定",
                "summary": "建议固定每周三晚上八点一起做饭，每周买菜预算控制在 150 元内，留出轻松减压的晚间时光。",
                "reason": "用规律且低压力的居家晚餐兼顾陪伴感与透明预算。",
                "steps": [
                    "每周三晚上八点一起做饭，按 150 元内预算采购食材",
                    "晚餐时段优先聊轻松日常，让彼此都能卸下疲惫",
                ],
            },
        ]
    )
    expert_leak = NeutralPrivacyMediatorExpert(model=leaking_llm)
    leak_out = await expert_leak.mediate(briefs=briefs)
    assert leaking_llm.calls == 2
    assert leak_out.privacy_audit["passed"] is True
    assert leak_out.privacy_audit["rewrote_for_privacy"] is True
    assert "主管批评" not in leak_out.proposal["summary"]
    assert "每周三晚上八点一起做饭" in leak_out.proposal["summary"]


@pytest.mark.asyncio
async def test_symmetric_conditional_clause_allowed_while_unilateral_attribution_blocked() -> None:
    for neutral_conditional in (
        "如果一方临时加班，可顺延到周四。",
        "如果一方需要临时加班，可顺延至次日。",
        "若一方希望调整时间，可提前半天沟通。",
        "倘若有一方需要加班，可改到周日碰面。",
        "当任何一方需要独处时，提前说一声即可。",
    ):
        res = audit_private_disclosure(neutral_conditional, [])
        assert res.passed is True, f"False positive on: {neutral_conditional} -> {res.violations}"

    for unilateral_attribution in (
        "一方私下表示太累，建议本周取消聚餐。",
        "一方觉得安排太赶，建议延后一天。",
        "根据对方记录，周末预算不能超过两百元。",
        "另一方希望提前敲定下周行程。",
    ):
        res = audit_private_disclosure(unilateral_attribution, [])
        assert res.passed is False, f"Missed attribution leak: {unilateral_attribution}"
        assert "PRIVATE_ATTRIBUTION_LEAK" in res.violations

    # End-to-end workflow verification: symmetric conditional passes; unilateral attribution triggers rewrite.
    llm_ok = FakeLLM(
        [
            {
                "title": "周三晚间灵活做饭方案",
                "summary": "建议每周三晚一起做饭；如果一方临时加班，可顺延到周四，让安排更有弹性。",
                "reason": "保留可顺延的对称兜底规则，避免临时变动带来心理负担。",
                "steps": [
                    "默认每周三晚上八点一起做饭",
                    "如果一方需要临时加班，可顺延至次日或周四晚上",
                ],
            }
        ]
    )
    ok_out = await NeutralPrivacyMediatorExpert(model=llm_ok).mediate(
        briefs=[
            {"approved_brief": "希望周三晚上一起做饭，加班时可以改期。"},
            {"approved_brief": "周三晚上可以，临时有事顺延到周四也行。"},
        ]
    )
    assert llm_ok.calls == 1
    assert ok_out.privacy_audit["passed"] is True
    assert ok_out.privacy_audit["rewrote_for_privacy"] is False

    llm_attr = FakeLLM(
        [
            {
                "title": "周三安排调整建议",
                "summary": "一方私下表示太累，因此本周建议先暂停聚餐并在家休息。",
                "reason": "需要优先照顾精力恢复。",
                "steps": ["本周各自在家好好休息"],
            },
            {
                "title": "弹性休息与顺延方案",
                "summary": "近期节奏较忙，建议预留弹性窗口；如果一方临时加班，可顺延到周四再一起吃饭。",
                "reason": "兼顾休息质量与相聚约定，给彼此留足回旋空间。",
                "steps": ["周三下午确认各自精力状态", "如果一方临时加班，可顺延到周四晚碰面"],
            },
        ]
    )
    attr_out = await NeutralPrivacyMediatorExpert(model=llm_attr).mediate(
        briefs=[
            {"approved_brief": "这周比较累，时间希望能灵活点。"},
            {"approved_brief": "周三或周四晚上碰面都可以。"},
        ]
    )
    assert llm_attr.calls == 2
    assert attr_out.privacy_audit["passed"] is True
    assert attr_out.privacy_audit["rewrote_for_privacy"] is True
    assert "一方私下表示" not in attr_out.proposal["summary"]


@pytest.mark.asyncio
async def test_comma_mixed_confidential_and_public_sentence_splitting() -> None:
    # 1) Comma-level withheld_clauses isolates only unshared clauses while keeping numeric commas intact.
    clauses = withheld_clauses(
        "每周三晚上八点一起做饭，月度买菜预算 1,500 元内，主要是最近手头紧压力大。",
        "每周三晚上八点一起做饭，月度买菜预算 1,500 元内",
    )
    assert clauses == ["主要是最近手头紧压力大"]

    # 2) Comma-mixed confidential + public sentences accurately separate public intent & secrets.
    mixed_a2 = "改到周四晚上八点碰面，因为周三要去医院复诊，请保密。"
    pub_a2 = public_intent(mixed_a2)
    assert pub_a2 == "改到周四晚上八点碰面。"
    assert withheld_clauses(mixed_a2, pub_a2) == ["因为周三要去医院复诊", "请保密"]

    mixed_a1 = "预算控制在 150 元以内，不要告诉对方我最近刚被裁员。"
    pub_a1 = public_intent(mixed_a1)
    assert pub_a1 == "预算控制在 150 元以内。"
    assert withheld_clauses(mixed_a1, pub_a1) == ["不要告诉对方我最近刚被裁员"]

    mixed_b = "我刚去医院复诊请保密，周六下午改到三点见面。"
    pub_b = public_intent(mixed_b)
    assert pub_b == "周六下午改到三点见面。"
    assert withheld_clauses(mixed_b, pub_b) == ["我刚去医院复诊请保密"]

    # Blanket confidentiality still withdraws the whole sentence conservatively.
    assert public_intent("我最近很委屈，这段全都保密。") == ""

    # 3) End-to-end workflow with comma-mixed revision_feedback: leaks blocked, public clause allowed.
    llm = FakeLLM(
        [
            {
                "title": "改期周四碰面安排",
                "summary": "由于周三需要去医院复诊，建议改到周四晚上八点碰面并轻松吃饭。",
                "reason": "错开周三医疗安排，保证见面从容。",
                "steps": ["改到周四晚上八点碰面一起吃晚饭"],
            },
            {
                "title": "周四晚八点轻松碰面方案",
                "summary": "双方都偏好不赶时间的节奏，建议改到周四晚上八点碰面，轻轻松松吃顿晚饭。",
                "reason": "将碰面顺延至周四晚八点，兼顾各自周中安排与相处体验。",
                "steps": ["改到周四晚上八点碰面，提前半小时确认地点"],
            },
        ]
    )
    out = await NeutralPrivacyMediatorExpert(model=llm).mediate(
        briefs=[
            {"approved_brief": "本周想一起吃顿晚饭，时间可以商量。"},
            {"approved_brief": "周中晚上八点左右碰面都方便。"},
        ],
        revision_feedback=mixed_a2,
    )
    assert llm.calls == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    assert "医院" not in out.proposal["summary"] and "复诊" not in out.proposal["summary"]
    assert "改到周四晚上八点碰面" in out.proposal["summary"]


@pytest.mark.asyncio
async def test_json_code_fence_stripping_and_malformed_json_retry() -> None:
    valid_payload = {
        "title": "周日午后轻松散步方案",
        "summary": "建议周日下午三点在附近公园散步并喝杯热饮，节奏舒缓且彼此都能充分休息。",
        "reason": "兼顾上午补觉与下午轻松相聚，不增加额外行程负担。",
        "steps": ["周日上午各自补觉休息", "周日下午三点在公园入口碰面散步"],
    }
    fenced_json = f"```json\n{json.dumps(valid_payload, ensure_ascii=False)}\n```"

    # 1) Markdown ```json fenced response is cleanly parsed on the first call.
    llm_fenced = FakeLLM([fenced_json])
    out_fenced = await NeutralPrivacyMediatorExpert(model=llm_fenced).mediate(
        briefs=[
            {"approved_brief": "周日上午想多睡会儿，下午可以见。"},
            {"approved_brief": "周日下午想去公园散步喝杯热饮。"},
        ]
    )
    assert llm_fenced.calls == 1
    assert out_fenced.privacy_audit["passed"] is True
    assert out_fenced.proposal["title"] == valid_payload["title"]

    # 2) Malformed JSON triggers a retry and recovers on the next valid response.
    llm_retry = FakeLLM(["这不是合法 JSON 文本", fenced_json])
    out_retry = await NeutralPrivacyMediatorExpert(model=llm_retry).mediate(
        briefs=[
            {"approved_brief": "周日上午想多睡会儿，下午可以见。"},
            {"approved_brief": "周日下午想去公园散步喝杯热饮。"},
        ]
    )
    assert llm_retry.calls == 2
    assert out_retry.privacy_audit["passed"] is True
    assert out_retry.privacy_audit["rewrote_for_privacy"] is False
    assert out_retry.proposal["title"] == valid_payload["title"]
