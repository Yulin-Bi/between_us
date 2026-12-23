"""No provider or database required for private alignment contract tests."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agents.brief_alignment import align_brief
from app.config import Settings

_Q = "你希望接下来有什么变化？"


class _Model:
    def __init__(self, *replies):
        self.calls = []
        self.replies = replies

    async def invoke(self, messages, **kwargs):
        assert kwargs["response_format"] == {"type": "json_object"}
        self.calls.append((messages[0].content, json.loads(messages[1].content)))
        output = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(output, Exception | asyncio.CancelledError):
            raise output
        if isinstance(output, str):
            return SimpleNamespace(content=output)
        return SimpleNamespace(parser_content=output)


async def _run(model, text, **kwargs):
    return await align_brief(Settings(_env_file=None), topic="晚饭怎么安排", brief=text, llm_override=model, **kwargs)


async def test_stateless_single_question_and_answer():
    first = {"draft": "等你回复的时候我有些失落。", "question": _Q}
    second = {"draft": "我有些失落，希望计划有变可以提前告诉我。", "question": _Q}
    model = _Model(first, json.dumps(second))
    assert await _run(model, "我有点失落。") == first
    result = await _run(model, "我有点失落。", question=_Q, clarification="希望有变动就提前说。")
    assert result == {**second, "question": None}
    assert model.calls[1][1] == {
        "topic": "晚饭怎么安排", "brief": "我有点失落。", "question": _Q, "clarification": "希望有变动就提前说。",
    }
    assert first["draft"] not in str(model.calls[1])


@pytest.mark.parametrize("text,question", [
    ("我希望早点告诉我。", _Q), ("别再问了。", _Q), ("我不想见面。", _Q),
    ("不知道怎么办。", "你其实想道歉，对吗？愿意答应吗？"),
])
async def test_avoid_leading_or_unnecessary_questions(text, question):
    model = _Model({"draft": "我想再想想。" if "别再问" in text else text, "question": question})
    assert (await _run(model, text))["question"] is None
    assert len(model.calls) == 1


@pytest.mark.parametrize("source,wrong", [
    ("周六下午18:30到19:00", "周六下午19:30到20:00"),
    ("周六下午18:30到19:00", "周六下午19:00到18:30"),
    ("至少30分钟", "最多30分钟"),
    ("最多一百二十元", "最多一百五十元"),
    ("周一晚上九点半之前", "周一晚上九点半之后"),
    ("今晚8点左右", "今晚8点"),
    ("预算120元", "预算人均120元"),
    ("周日陪你吃饭，周六我想自己休息。", "周六陪你吃饭，周日我想自己休息。"),
    ("我不想今天见面。", "今天我不想争论了，那就见面。"),
    ("我不同意。", "我同意。"),
    ("我有点累。", "我有点累，对不起。"),
    ("我很失落。", "上次你加班，我很失落。"),
    ("请给我空间。", "我愿意先道歉，再给我一点空间。"),
])
async def test_repair_anchors_without_echoing_rejected_draft(source, wrong):
    model = _Model({"draft": wrong}, {"draft": source})
    assert (await _run(model, source))["draft"] == source
    assert len(model.calls) == 2 and model.calls[0][1] == model.calls[1][1]
    assert wrong not in model.calls[1][0]


@pytest.mark.parametrize("source,draft", [
    ("我希望你不要问我什么时候结婚。", "我希望你不要再追问我的婚期。"),
    ("我希望我们把银行卡分开保管。", "我希望咱们各自保管自己的银行卡。"),
    ("周日陪你吃饭，周六我想自己休息。", "周六我想自己休息，周日陪你吃饭。"),
    ("我不想今天见面。", "今天我不愿意见面。"),
])
async def test_preserves_the_request_without_requiring_identical_words(source, draft):
    model = _Model({"draft": draft})
    assert (await _run(model, source))["draft"] == draft
    assert len(model.calls) == 1


async def test_confidential_followup_replaces_old_input_even_after_repeated_questions():
    original = "我准备辞职，最近心里很乱。"
    model = _Model({"draft": "我希望房租别涨。"})
    first = await _run(model, original, question=_Q, clarification="前面说的事请保密。")
    assert first["needsPublicRequest"] and first["question"] and first["draft"] == ""
    assert not model.calls
    result = await _run(model, original, question=first["question"], clarification="我希望房租别涨。",
                        context=[{"kind": "mood", "text": "焦虑"}])
    assert result["draft"] == "我希望房租别涨。" and result["question"] is None
    assert model.calls[0][1]["brief"] == original and "private_hints" in model.calls[0][1]
    assert "辞职" not in str(result)


async def test_confidential_input_no_request_no_model_or_empty_approval():
    model = _Model({"draft": "我想接受。"})
    out = await _run(model, "周五我要去复诊，请保密。")
    assert out["draft"] == "" and out["needsPublicRequest"] and out["question"]
    assert not model.calls and "复诊" not in str(out)


async def test_full_context_on_retry_but_no_private_detail_in_draft():
    model = _Model({"draft": "离职后我希望房租别涨。"}, {"draft": "我希望房租别涨。"})
    out = await _run(model, "我准备辞职。", question=_Q, clarification="前面说的事请保密。我希望房租别涨。")
    assert out["draft"] == "我希望房租别涨。" and len(model.calls) == 2
    assert all(p["brief"] == "我准备辞职。" and "保密" in p["clarification"] for _, p in model.calls)
    assert "离职" not in str(model.calls)


async def test_missing_public_condition_after_retry_keeps_only_verified_requests():
    model = _Model({"draft": "我希望租金别涨。"})
    requests = "我希望租金别涨。我希望通勤短一些。"
    out = await _run(model, "工作有变，保密。" + requests)
    assert out["draft"] == requests and len(model.calls) == 2
    assert all(p["brief"] == "工作有变，保密。" + requests for _, p in model.calls)
    assert "工作有变" not in str(out)


async def test_preserve_range_and_sensitive_cause_not_needed():
    draft = "我希望周三 18:30–19:45 见面，预算80–120元。"
    model = _Model({"draft": "因为裁员我很担心。" + draft}, {"draft": draft})
    assert (await _run(model, "不要透露裁员和工资单上的7600元。" + draft))["draft"] == draft
    assert len(model.calls) == 2


@pytest.mark.parametrize("bad", ["无效文本", {"draft": "  "}, {"draft": "好"*2001},
                                  {"draft": "私密正文", "question": "问"*251}, {"draft": "好", "extra": "私密正文"},
                                  {"draft": "我已被裁员"}, {"draft": "authorization_snapshot"}])
async def test_invalid_output_fails_closed_without_sensitive_text(bad):
    model = _Model(bad)
    with pytest.raises(RuntimeError, match="^ALIGNMENT_OUTPUT_INVALID$"):
        await _run(model, "私密正文")
    assert len(model.calls) == 2


async def test_aligner_has_no_private_sources_and_rejects_partial_turns():
    model = _Model({"draft": "你好"})
    for kwargs in ({"context": [{"content": "私人记录"}]}, {"clarification": "有空"}, {"question": _Q}):
        with pytest.raises(ValueError, match="^ALIGNMENT_INPUT_INVALID$"):
            await _run(model, "我有空", **kwargs)
    assert not model.calls


async def test_only_general_cues_reach_model_never_private_notes():
    text = "我很在意一起吃饭。"
    records = [{"kind": "life", "text": "临时加班，研发代号晨星"},
               {"kind": "profile", "text": "失约后希望提前通知，私有标记"},
               {"kind": "mood", "text": "疲倦"}]
    model = _Model({"draft": text})
    r = await _run(model, text, context=records)
    hints = model.calls[0][1]["private_hints"]
    assert len(hints) == 2 and r["contextHint"] not in hints
    assert "晨星" not in str(model.calls) and "私有标记" not in str(model.calls)
    assert r["draft"] == text


async def test_preserve_request_after_private_setup_and_remove_blame():
    text = "我其实在准备换工作，千万别让对方知道换工作的事。我希望改时间能提前说。"
    model = _Model({"draft": "我希望改时间能提前说。"})
    result = await _run(model, text)
    assert model.calls[0][1]["brief"] == text
    assert "换工作" not in str(result) and "提前说" in result["draft"]
    model = _Model({"draft":"你天天就知道工作。"}, {"draft":"我每次都干等，真的受够了。"})
    r = await _run(model, "你天天就知道工作，每次都让我干等，我实在受够了！")
    assert len(model.calls) == 2 and r["question"] and "你天天" not in r["draft"]


@pytest.mark.parametrize("no", ["别查我的画像", "不要结合最近的生活", "不参考任何记录", "这次只按原文说", "别看我的心情"])
async def test_deny_beats_default(no):
    model = _Model({"draft": "我有些犹豫。"})
    out = await _run(model, no, context=[{"kind":"mood","text":"疲倦"}])
    assert "private_hints" not in model.calls[0][1] and "contextHint" not in out


async def test_provider_error_redacted_and_cancel_propagates():
    model = _Model(RuntimeError("私密正文"))
    with pytest.raises(RuntimeError, match="^ALIGNMENT_MODEL_UNAVAILABLE$"):
        await _run(model, "私密正文")
    assert len(model.calls) == 1
    with pytest.raises(asyncio.CancelledError):
        await _run(_Model(asyncio.CancelledError()), "私密正文")


@pytest.mark.parametrize("marker", ["留在咱俩之间", "只留在我俩之间", "留在我们两个之间"])
async def test_colloquial_private_reason_is_visible_to_writer_but_not_in_draft(marker):
    text = "我最多先出三百，差额再商量，我不想再借钱了，借钱的事" + marker
    model = _Model({"draft": "我最多先出三百，差额再商量，因为不想借钱。", "question": None})
    result = await _run(model, text)
    assert model.calls and all(payload["brief"] == text for _, payload in model.calls)
    assert "三百" in result["draft"] and "差额" in result["draft"]
    assert "借钱" not in result["draft"]


@pytest.mark.parametrize("text", [
    "我现在没法讲这件事，别把我刚写的告诉她",
    "我最多出两百。这件事留在咱俩之间",
    "我最多出两百。前面的事和面试一起保密",
    "我最多出两百，剩下的先商量。以上全部保密",
    "我最多出两百，剩下的先商量。面试那件事请保密。刚才的事全部保密。",
])
async def test_ambiguous_or_blanket_withdrawal_never_restores_an_amount(text):
    result = await _run(_Model(), text)
    assert not result["draft"] and result["needsPublicRequest"]


async def test_named_private_event_does_not_hide_separate_time_limit():
    text = "集合时间你定，但七点半前我得回家。复诊那件事先帮我保密。"
    model = _Model({"draft": "集合时间你定，但七点半前我得回家。", "question": None})
    result = await _run(model, text)
    assert "七点半" in result["draft"] and "复诊" not in result["draft"]
    assert model.calls[0][1]["brief"] == text
