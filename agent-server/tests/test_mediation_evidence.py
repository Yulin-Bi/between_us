"""Local controls for private edits, authorized clocks and conditional spending."""
import json
from types import SimpleNamespace

import pytest

from app.agents.brief_alignment import _issue, align_brief
from app.agents.mediation_evidence import spending, split
from app.agents.neutral_mediator import (
    NeutralMediatorEngine, SanitizeBriefsComponent, _boundaries, _clocks, _grounding_issue, _numbers,
)
from app.config import Settings


class Responses:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.turns = []

    async def invoke(self, messages, **kwargs):
        self.turns.append([m.content for m in messages])
        return SimpleNamespace(parser_content=next(self.replies))


@pytest.mark.parametrize("question", ["能不能", "可不可以"])
async def test_polite_question_does_not_require_a_spurious_refusal(question):
    text = question + "先别发照片，等我挑好再说。"
    safe = {"draft": "先别发照片，等我挑好再说。", "question": None}
    model = Responses({"draft": "现在就可以发照片。"}, safe)
    result = await align_brief(Settings(_env_file=None), topic="旅行照片", brief=text, llm_override=model)
    assert result == safe and len(model.turns) == 2
    assert _issue("能不能见面？", "不能见面。")
    assert _issue("可以公开。", "可不可以先等等，我不能公开。")


async def test_blame_can_be_rewritten_without_losing_the_request():
    text = "你一生气就不听我讲，我受够了。希望让我讲完。"
    safe = {"draft": "我没能讲完，真的很难受。希望让我讲完。", "question": None}
    model = Responses({"draft": text}, safe)
    result = await align_brief(Settings(_env_file=None), topic="沟通", brief=text, llm_override=model)
    assert result == safe and len(model.turns) == 2
    assert model.turns[0][1] == model.turns[1][1]
    assert text not in model.turns[1][0]
    assert all("一句可执行的第一人称请求" in turn[0] for turn in model.turns)


def test_polite_question_and_actual_boundary_are_distinct():
    assert _issue("现在可以见面。", "我可能不能见面。")
    assert "电话" in _boundaries("只要不要打电话就好。")
    assert _boundaries("能不能再商量，我不能见面。") == {"见面", "视频"}


@pytest.mark.parametrize("source,times", [
    ("下午五点半至六点", {(17, 30), (18, 0)}),
    ("傍晚六点—七点半", {(18, 0), (19, 30)}),
    ("晚上八点，明天九点", {(20, 0), (9, 0)}),
    ("下午三点到十七点", {(15, 0), (17, 0)}),
])
def test_time_period_applies_only_to_adjacent_range_endpoint(source, times):
    assert _clocks(_numbers(source)) == times


def test_event_time_and_opening_hours_are_independent_evidence():
    current = _numbers("我最早下午四点出发")
    shared = _numbers("展馆上午十点到十八点开门")
    assert not _grounding_issue(current, "开放时间10:00–18:00，16:00以后再考虑。", set(), shared)
    for bad in ["可以在16:00前出发", "可以在19:00出发", "可在20:00以后出发"]:
        assert _grounding_issue(current, bad, set(), shared + "\n旧展20:00开放", recent=shared)


_PLAN = "这周交通最多花九百"
_PAID = "本周交通已支出350元"
_SAFE = "本周上限900元，已花350元，还余550元。先核对往返价格，超过余额就改期。"


@pytest.mark.parametrize("fact", [
    "上周交通已用350元", "本周餐饮已用350元", "这周交通已用350美元",
    "这周交通已支出350元吗？", "本周交通已用350元，后来更正为390元。",
    "这周交通已用350元\n本周交通已支出400元", "本周交通预计支出350元",
])
def test_no_balance_from_unrelated_or_ambiguous_amounts(fact):
    assert spending(_numbers(_PLAN), _numbers(fact)) is None
    assert _grounding_issue(_numbers(_PLAN), _SAFE, set(), _numbers(fact))


def test_spending_requires_consistent_scope_and_correct_remainder():
    current = _numbers(_PLAN)
    assert not _grounding_issue(current, _SAFE, set(), _PAID)
    for draft in [
        _SAFE + "这次最多花900元。", _SAFE.replace("550", "650"),
        _SAFE.replace("本周上限", "单次上限"), _SAFE + "每人花550元。",
        "本周上限900元，已花550元，还余350元。",
    ]:
        assert _grounding_issue(current, draft, set(), _PAID)
    assert _grounding_issue(current, "这次最多花900元。", set())
    assert _numbers("最多花两小时，最多出三次，最多出一半。") == "最多花2小时，最多出三次，最多出一半。"


async def test_recent_authorized_operand_only_and_both_versions_still_in_prompt():
    first = {"approved_brief": _PLAN, "original_brief": "这个月交通最多花3000元，我怕失业。"}
    second = {"approved_brief": "想去郊外", "original_brief": "我想去郊外看花"}
    for allow, older in [(True, True), (False, False), (True, False)]:
        result = await SanitizeBriefsComponent().invoke({
            "briefs": [dict(first, reference_context=allow), second],
            "shared_facts": [{"content": _PAID, "older": older}],
        }, None, None)
        payload = json.loads(result["mediator_prompt_json"])
        for source, view in zip((first, second), payload["perspectives"], strict=True):
            assert source["original_brief"] == view["private_original"]
            assert source["approved_brief"] == view["approved_brief"]
        assert ("verified_limits" in payload) == (allow and not older)
        if not allow:
            assert _PAID not in str(payload)
        assert "3000" not in str(payload.get("verified_limits", []))


async def test_bad_spending_step_does_not_escape_a_correct_summary():
    draft = dict(title="出发前比价", summary=_SAFE, reason="留出预算空间，避免提前订票。", steps=["看一下往返车票。"])
    model = Responses({**draft, "steps": ["订票最多花900元。"]}, draft)
    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=model).generate_proposal(
        briefs=[_PLAN, "想坐车去郊外。"], shared_facts=[_PAID],
    )
    assert out.proposal == draft and len(model.turns) == 2
    assert "订票最多花900元" not in model.turns[1][0]


def test_equal_split_is_conditional_and_never_inferred_from_caps_alone():
    source = _numbers("我可以出一半，不过我最多付一百八十。两人合计不超过四百五十。")
    good = "合计上限450元，先确认分担方式，个人最多承担180元，若平分则合计不超过360元。"
    assert not _grounding_issue(source, good, _boundaries(source))
    assert not _grounding_issue(source, "合计上限450元，个人最多付180元，先确认分担方式。", set())
    assert _grounding_issue(source, good.replace("360", "450"), set())
    assert _grounding_issue(source, "个人最多180元，按合计450元预订。", set())
    assert split(source.replace("我可以出一半", "我不想平分")) is None
    assert split(source.replace("我可以出一半", "我可以讨论")) is None
    assert split(source.replace("我最多付", "我最多垫付")) is None
    assert split("车费我出一半，我最多出180元。饭钱两人总共不超过600元。") is None
    assert _grounding_issue(source, "个人最多出180元，先确认分担方式。若平分，合计450元。", set())


def test_checking_an_unpriced_quote_does_not_change_budget_basis():
    current = "活动预算最多320元"
    for query in ("询问入场的总费用", "先核实总价含哪些项目", "问清每人怎么分摊"):
        assert not _grounding_issue(current, "上限320元。" + query, set())
    for claim in ("确认总额320元", "按人均320元订", "核对合计三百二十元"):
        assert _grounding_issue(current, "保留320元上限。" + claim, set())


def test_implied_units_need_matching_evidence():
    from app.agents.neutral_mediator import _budget_units
    position = "本周交通最多用四百"
    ledger = "这周交通已花90元"
    assert _budget_units(position, ledger) == "本周交通最多用400元"
    assert not _grounding_issue(position, "本周交通上限400元，已用90元，最多还剩310元。", set(), ledger)
    assert _grounding_issue(position, "本周交通上限400元，已用90元，最多还剩320元。", set(), ledger)
    for other in ("本周车票已花90元", "本月交通已花90元", "本周交通已花90元吗", ""):
        assert _budget_units(position, other) == position
    assert _budget_units(position + "分钟", ledger) == position + "分钟"


def test_feedback_identifies_only_a_position_without_repeating_private_strings():
    from app.agents.neutral_mediator import _rewrite_focus
    prompt = {"perspectives": [
        {"needs_summary": "周日可以一起去游泳"},
        {"needs_summary": "改天再约", "private_original": "考试准备得不充分，不想解释"},
    ]}
    hint = _rewrite_focus(prompt, ["考试准备得不充分"])
    assert "第2份原稿" in hint and "考试" not in hint and "改天" not in hint
    assert _rewrite_focus(prompt, ["不在输入中"]) == ""


async def test_retry_focus_is_data_not_a_system_instruction_and_cannot_allow_an_echo():
    phrase = "想找周围比较安静的图书馆"
    echo = dict(title="周末安排", summary=phrase, reason="安静的环境方便两个人一起阅读。", steps=["先查开放时间"])
    safe = dict(echo, summary="优先找一间安静的自习室。")
    model = Responses(echo, safe)
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=model)
    result = await engine.generate_proposal(briefs=[{"approved_brief": phrase}, {"approved_brief": "想一起看书"}])
    assert result.proposal == safe
    assert len(model.turns) == 2 and "avoid_copy" not in model.turns[0][1]
    assert phrase[:8] not in model.turns[1][0]
    assert '"avoid_copy":["' + phrase[:8] + '"]' in model.turns[1][1]
    model = Responses(echo, echo, echo)
    with pytest.raises(PermissionError):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=model).generate_proposal(
            briefs=[{"approved_brief": phrase}, {"approved_brief": "想一起看书"}],
        )
    assert len(model.turns) == 3


def test_action_deadline_does_not_change_the_accounting_period():
    limit = spending("本季度差旅上限5000元", "本季度差旅已用1200元")
    summary = "本季度差旅上限5000元，已用1200元，剩余3800元。"
    assert limit and not limit.issue(summary + "这周订票，先查本季度剩余额度。")
    assert not limit.issue(summary + "这周按本季度预算订票。")
    assert limit.issue(summary + "先看本月可用预算。")
    assert limit.issue(summary + "核对下季度差旅余额。")
