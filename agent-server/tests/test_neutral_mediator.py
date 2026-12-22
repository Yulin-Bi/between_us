from types import SimpleNamespace

import pytest

from app.agents.neutral_mediator import MediationConditionsError, NeutralMediateComponent, NeutralMediatorEngine
from app.config import Settings


class FakeMediatorLLM:
    """Simulates an openJiuwen Model returning structured JSON (tests leak-rewrite & pass)."""

    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.captured_messages: list = []

    async def invoke(self, messages, **kwargs):
        self.captured_messages.append(messages)
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return SimpleNamespace(parser_content=self._responses[idx], content="")


@pytest.mark.asyncio
async def test_neutral_mediator_workflow_passes_clean_proposal() -> None:
    fake_llm = FakeMediatorLLM(
        [
            {
                "title": "先留出 30 分钟彼此安心聊聊",
                "summary": "双方都看重未来生活的稳定与被倾听的感觉，建议先用两周做低压力准备，再共同做决定。",
                "reason": "把一次性大决定拆成小步试行，既照顾对变化的顾虑，也保留共同前进的空间。",
                "steps": [
                    "本周日晚饭后留出 30 分钟，不急着下结论，只写下各自最在意的 2 件事",
                    "下周末一起去目标区域散步半天，实地感受生活节奏",
                    "两周后复盘一次，双方都认可再推进下一步",
                ],
            }
        ]
    )
    engine = NeutralMediatorEngine(Settings(), llm_override=fake_llm)
    out = await engine.generate_proposal(
        briefs=[
            {"brief": "我害怕换城市以后完全没有朋友，每天下班都很孤单"},
            {"brief": "新机会的成长空间很大，我很想一起试试看"},
        ],
        shared_facts=[{"content": "双方都习惯在重要决定前留出缓冲期"}],
    )
    assert fake_llm.calls == 1
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is False
    assert out.workflow_meta["engine"] == "openjiuwen.Workflow"
    assert "30 分钟" in out.proposal["title"]


@pytest.mark.asyncio
async def test_neutral_mediator_auto_rewrites_when_first_draft_leaks_private_quote() -> None:
    fake_llm = FakeMediatorLLM(
        [
            # First draft accidentally echoes private wording & attribution
            {
                "title": "关于搬家的平衡方案",
                "summary": "一方提到害怕换城市以后完全没有朋友，另一方想争取工作机会。",
                "reason": "希望在这次重要决定中兼顾双方各自的现实需求与感受。",
                "steps": ["周末一起聊聊"],
            },
            # Second draft after self-redaction pass is clean
            {
                "title": "分阶段试探的新生活方案",
                "summary": "双方既看重职业发展，也希望维系熟悉的支持网络，建议先用三个月做低压力评估。",
                "reason": "分阶段试行可以在不草率做决定的前提下，同时尊重安全感与成长期待。",
                "steps": ["每月留出一次共同短途体验", "三个月后再一起确认最终安排"],
            },
        ]
    )
    engine = NeutralMediatorEngine(Settings(), llm_override=fake_llm)
    out = await engine.generate_proposal(
        briefs=[{"brief": "我害怕换城市以后完全没有朋友，每天下班都很孤单"}],
    )
    assert fake_llm.calls == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    assert "分阶段" in out.proposal["title"]


@pytest.mark.asyncio
async def test_neutral_mediator_accepts_supabase_approved_brief_field() -> None:
    """Supabase generation_action('claim') returns objects keyed by `approved_brief`."""
    fake_llm = FakeMediatorLLM(
        [
            {
                "title": "周六先补觉、傍晚一起散步吃顿饭",
                "summary": "双方既需要把连续忙碌后的疲惫慢慢补回来，也希望周末有彼此陪伴的松弛时光。",
                "reason": "把白天留给彻底休息、傍晚再轻松相聚，既不赶行程也不错过陪伴。",
                "steps": [
                    "周六白天不安排闹钟与行程，各自按舒服的节奏补觉放松",
                    "周六下午五点半左右再一起出门散步并吃一顿轻松的晚饭",
                ],
            }
        ]
    )
    engine = NeutralMediatorEngine(Settings(), llm_override=fake_llm)
    out = await engine.generate_proposal(
        briefs=[
            {"approved_brief": "这周连续加班快撑不住了，周六白天只想一个人睡到自然醒"},
            {"approved_brief": "好久没一起出去玩了，希望周六至少能一起吃顿饭散散步"},
        ]
    )
    assert fake_llm.calls == 1
    user_prompt = str(fake_llm.captured_messages[0][1].content)
    assert "周六白天只想一个人睡到自然醒" in user_prompt
    assert "一起吃顿饭散散步" in user_prompt
    assert out.privacy_audit["passed"] is True
    assert "补觉" in out.proposal["title"]


@pytest.mark.asyncio
@pytest.mark.parametrize("overlap", [8, 9, 10])
async def test_odd_offset_private_excerpt_blocked_on_both_attempts(overlap: int) -> None:
    source = "周末和朋友骑车到海边一起散步"
    draft = {
        "title": "关于此周末的约定",
        "summary": f"可以安排{source[1:1 + overlap]}，然后各自休息。",
        "reason": "给大家留一点放松和休息的机会。",
        "steps": ["一起看看天气"],
    }
    fake_llm = FakeMediatorLLM([draft, draft, draft])
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=fake_llm)
    with pytest.raises(PermissionError, match="VERBATIM_QUOTE_LEAK"):
        await engine.generate_proposal(briefs=[{"approved_brief": source}])
    assert fake_llm.calls == 3


_EXHIBIT = {
    "title": "周末看展",
    "summary": "留出充足的交通时间和休息时间。",
    "reason": "提前准备入场事项，避免临时手忙脚乱。",
    "steps": ["出发前备好蓝色预约码"],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("steps", [
    ["查看路线"] * 5 + ["备好蓝色预约码"],
    ["甲" * 120 + "备好蓝色预约码"],
    [" "],
])
async def test_unpersistable_steps_get_one_correction_without_silent_truncation(steps):
    llm = FakeMediatorLLM([{**_EXHIBIT, "steps": steps}, _EXHIBIT])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=["一起去看展"], shared_facts=[{"content": "入场需要蓝色预约码", "older": True}])
    assert result.proposal == _EXHIBIT
    assert llm.calls == 2 and not result.privacy_audit["rewrote_for_privacy"]
    assert llm.captured_messages[0][1].content == llm.captured_messages[1][1].content
    assert "1 到 5 条" in llm.captured_messages[1][0].content


@pytest.mark.asyncio
async def test_exact_task_limits_and_optional_blanks_need_no_regeneration():
    steps = ["看天气", "查车次", "带水", "约时间", "甲" * 115 + "蓝色预约码"]
    llm = FakeMediatorLLM([{**_EXHIBIT, "steps": ["  ", *steps]}])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=["一起去看展"])
    assert llm.calls == 1 and result.proposal["steps"] == steps


@pytest.mark.asyncio
async def test_corrected_steps_still_obey_privacy_and_total_attempt_limit():
    private = "只有我自己知道的具体出发时间"
    unsafe = {**_EXHIBIT, "steps": ["带蓝色预约码", private]}
    llm = FakeMediatorLLM([{**_EXHIBIT, "steps": []}, unsafe, unsafe, _EXHIBIT])
    with pytest.raises(PermissionError, match="VERBATIM_QUOTE_LEAK"):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
            briefs=[{"approved_brief": private}], shared_facts=[{"content": "入场需要蓝色预约码", "older": True}])
    assert llm.calls == 3
    assert all(private not in turn[0].content for turn in llm.captured_messages)


@pytest.mark.asyncio
async def test_blocked_draft_does_not_reach_workflow_end():
    private = "不想让别人知道这个私人想法"
    llm = FakeMediatorLLM([{**_EXHIBIT, "reason": private}])
    component = NeutralMediateComponent(Settings(_env_file=None), llm_override=llm)
    result = await component.invoke({"raw_private_texts": [private]}, None, None)
    assert not result["privacy_passed"] and result["proposal"] == {}
    assert private not in str(result)


@pytest.mark.asyncio
async def test_invalid_steps_do_not_loop_or_expose_rejected_text_in_error():
    too_long = "私人草案" * 31
    llm = FakeMediatorLLM([{**_EXHIBIT, "steps": [too_long]}])
    component = NeutralMediateComponent(Settings(_env_file=None), llm_override=llm)
    with pytest.raises(RuntimeError, match="^MEDIATION_SCHEMA_INVALID$"):
        await component.invoke({}, None, None)
    assert llm.calls == 2
    assert too_long not in llm.captured_messages[1][0].content


@pytest.mark.asyncio
@pytest.mark.parametrize("unsupported", ["人均不超过120元", "总预算为120元", "每人一百二十元以内"])
async def test_price_basis_must_not_be_invented(unsupported):
    changed = {**_EXHIBIT, "steps": [f"选择{unsupported}的餐厅。"]}
    safe = {**_EXHIBIT, "steps": ["先确认餐费的口径，保留120元上限。"]}
    llm = FakeMediatorLLM([changed, safe])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=["每人讲五分钟，餐费控制在一百二十元以内"], previous_proposal={"title": unsupported})
    assert result.proposal == safe and llm.calls == 2
    assert unsupported not in llm.captured_messages[-1][0].content


@pytest.mark.asyncio
async def test_explicit_per_person_budget_is_kept_and_unsupported_retries_stop():
    per_person = {**_EXHIBIT, "steps": ["选择人均不超过120元的餐厅。"]}
    llm = FakeMediatorLLM([per_person])
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm)
    result = await engine.generate_proposal(briefs=["每人餐费上限是120元"])
    assert result.proposal == per_person and llm.calls == 1
    llm = FakeMediatorLLM([per_person])
    engine = NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm)
    with pytest.raises(MediationConditionsError, match="MEDIATION_CONDITIONS_UNMET"):
        await engine.generate_proposal(briefs=["晚餐预算120元以内"])
    assert llm.calls == 2


_BLOCKED = ["周末我只想一个人待着，不想出门，也不要给我打电话。", "希望周末一起出去，至少吃顿晚饭。"]
_BUDGET = ["这周只有一百二十元，两人加起来不能超，出门最多30分钟。", "想一起看电影，预算最好别超过200元。"]
_PLAN = dict(
    title="轻松一点的周末",
    summary="把合计开销控制在120元内，外出时间上限为30分钟。电影先留作备选，不必赶场。",
    reason="给相处留点空间，也照顾到时间和花费。",
    steps=["如果都愿意，可以在家挑部短片。"],
)


@pytest.mark.parametrize("sentence", [
    "一方需要休息，另一方希望见面。",
    "既然双方都想见面，安排吃顿饭。",
    "周末安排一次短暂的视频通话就好。",
    "建议一起吃顿饭，休息一下再回家。",
])
async def test_refusal_is_not_a_commitment_even_after_two_failed_attempts(sentence):
    llm = FakeMediatorLLM([{**_EXHIBIT, "summary": sentence}])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=_BLOCKED)
    assert llm.calls == 2
    assert "暂停" in result.proposal["summary"] and len(result.proposal["steps"]) == 1
    assert result.privacy_audit["passed"] and sentence not in str(result)
    assert _BLOCKED[0] not in llm.captured_messages[1][0].content


async def test_pause_still_subject_to_user_text_privacy_audit():
    llm = FakeMediatorLLM([{**_EXHIBIT, "summary": "一方需要陪伴，另一方希望安静。"}])
    with pytest.raises(PermissionError, match="VERBATIM_QUOTE_LEAK"):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
            briefs=[_BLOCKED[0], "我觉得安静的空间也值得保留。"])


async def test_refusal_can_still_receive_custom_grounded_option_first_time():
    answer = dict(title="给周末一点留白",
                  summary="先把这顿饭放一放，周末可以安心休息，不必马上给出答复。",
                  reason="能自在地说出需要安静，也是一种相互照顾。",
                  steps=["先不安排通话。"])
    llm = FakeMediatorLLM([answer])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=_BLOCKED)
    assert llm.calls == 1 and result.proposal == answer


@pytest.mark.parametrize("wrong", [
    "确认餐费120元是人均还是总额，出门最多30分钟。",
    "算下来人均120元，散步留30分钟。",
    "花费总计200元以内，外出限制在30分钟。",
    "总计120元以内，可以出去玩90分钟。",
    "总计120元以内，出门至少30分钟。",
    "总计120元以内，安排在19:30见面，出门30分钟。",
    "总计120元以内，安排晚上九点见面，出门30分钟。",
    "双方都想看电影，费用合计120元以内，出门30分钟。",
    "参考去年去过的餐厅，合计120元以内，出门30分钟。",
    "考虑到最近可能被裁员，合计120元以内，出门30分钟。",
])
async def test_explicit_combined_budget_and_realistic_duration_repair(wrong):
    llm = FakeMediatorLLM([{**_PLAN, "summary": wrong}, _PLAN])
    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=_BUDGET, previous_proposal={"title": "上次是19:30见面，费用合计200元"})
    assert out.proposal == _PLAN and llm.calls == 2
    assert wrong not in llm.captured_messages[1][0].content


async def test_grounded_joint_total_does_not_trigger_ambiguous_basis_retry():
    llm = FakeMediatorLLM([_PLAN])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=_BUDGET)
    assert result.proposal == _PLAN and llm.calls == 1


async def test_conditional_invitation_and_24h_clock_are_not_mistaken_for_consent_or_invention():
    draft = {**_EXHIBIT, "steps": ["若双方都愿意，可以在20:30之后再商量。"]}
    llm = FakeMediatorLLM([draft])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        briefs=["晚上八点半以后有空", "晚点没问题"])
    assert llm.calls == 1 and result.proposal == draft


async def test_repeated_standard_numeric_ceiling_rephrased_with_original_limit():
    source = {**_PLAN, "steps": ["出门最多30分钟，电影暂缓。"]}
    llm = FakeMediatorLLM([source])
    result = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        topic="周末开销", briefs=_BUDGET)
    assert llm.calls == 2 and result.privacy_audit["rewrote_for_privacy"]
    assert result.proposal["steps"] == ["外出时长以30分钟为限，电影暂缓。"]


async def test_repeated_limit_still_rejects_other_private_quotes():
    source = {**_PLAN, "steps": ["出门最多30分钟，想一起看电影，预算最好别超过200元。"]}
    llm = FakeMediatorLLM([source])
    with pytest.raises(PermissionError, match="VERBATIM_QUOTE_LEAK"):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
            topic="周末开销", briefs=_BUDGET)
    assert llm.calls == 3
