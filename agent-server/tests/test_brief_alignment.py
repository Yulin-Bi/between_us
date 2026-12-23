"""Program-boundary tests for private negotiation brief alignment (no provider or DB)."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agents.brief_alignment import AlignmentOutputError, align_brief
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


@pytest.mark.parametrize("source,draft", [
    ("我希望你不要问我什么时候结婚。", "我希望你不要再追问我的婚期。"),
    ("我希望我们把银行卡分开保管。", "我希望咱们各自保管自己的银行卡。"),
    ("周日陪你吃饭，周六我想自己休息。", "周六我想自己休息，周日陪你吃饭。"),
    ("今晚8点左右见。", "今晚八点见也可以。"),
])
async def test_natural_paraphrase_passes_without_regex_anchor_rejection(source, draft):
    model = _Model({"draft": draft})
    assert (await _run(model, source))["draft"] == draft
    assert len(model.calls) == 1


async def test_confidential_followup_replaces_old_input_and_protects_secret():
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


async def test_confidential_input_with_no_public_request_asks_for_public_intent():
    model = _Model({"draft": "我想接受。"})
    out = await _run(model, "周五我要去复诊，请保密。")
    assert out["draft"] == "" and out["needsPublicRequest"] and out["question"]
    assert not model.calls and "复诊" not in str(out)


async def test_full_context_on_retry_blocks_leaked_private_detail_without_echoing_rejection():
    model = _Model({"draft": "离职后我希望房租别涨。"}, {"draft": "我希望房租别涨。"})
    out = await _run(model, "我准备辞职。", question=_Q, clarification="前面说的事请保密。我希望房租别涨。")
    assert out["draft"] == "我希望房租别涨。" and len(model.calls) == 2
    assert all(p["brief"] == "我准备辞职。" and "保密" in p["clarification"] for _, p in model.calls)
    assert "离职" not in str(model.calls)


async def test_repeated_confidential_leak_fails_honestly_instead_of_silent_fallback():
    model = _Model({"draft": "因为裁员我很担心，我希望房租别涨。"})
    with pytest.raises(AlignmentOutputError, match="^ALIGNMENT_OUTPUT_INVALID$"):
        await _run(model, "不要透露裁员。我希望房租别涨。")
    assert len(model.calls) == 2


@pytest.mark.parametrize("bad", [
    "无效文本", {"draft": "  "}, {"draft": "好" * 2001},
    {"draft": "私密正文", "question": "问" * 251}, {"draft": "好", "extra": "私密正文"},
    {"draft": "authorization_snapshot"},
])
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


@pytest.mark.parametrize("no", ["别查我的画像", "不要结合最近的生活", "不参考任何记录", "这次只按原文说", "别看我的心情"])
async def test_deny_beats_default(no):
    model = _Model({"draft": "我有些犹豫。"})
    out = await _run(model, no, context=[{"kind": "mood", "text": "疲倦"}])
    assert "private_hints" not in model.calls[0][1] and "contextHint" not in out


async def test_provider_error_redacted_and_cancel_propagates():
    model = _Model(RuntimeError("私密正文"))
    with pytest.raises(RuntimeError, match="^ALIGNMENT_MODEL_UNAVAILABLE$"):
        await _run(model, "私密正文")
    assert len(model.calls) == 1
    with pytest.raises(asyncio.CancelledError):
        await _run(_Model(asyncio.CancelledError()), "私密正文")


@pytest.mark.parametrize("text", [
    "我现在没法讲这件事，别把我刚写的告诉她",
    "我最多出两百。这件事留在咱俩之间",
    "我最多出两百。前面的事和面试一起保密",
    "我最多出两百，剩下的先商量。以上全部保密",
])
async def test_blanket_withdrawal_never_restores_an_amount(text):
    result = await _run(_Model(), text)
    assert not result["draft"] and result["needsPublicRequest"]
