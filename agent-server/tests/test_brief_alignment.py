"""Program-boundary tests for private multi-turn Mango brief alignment."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agents.brief_alignment import (
    AlignmentOutputError,
    _ReplyJsonStreamExtractor,
    align_brief,
    stream_align_brief,
)
from app.config import Settings


class _Model:
    def __init__(self, *replies):
        self.calls = []
        self.replies = replies

    async def invoke(self, messages, **kwargs):
        assert kwargs["response_format"] == {"type": "json_object"}
        self.calls.append([(m.role, m.content) for m in messages])
        output = self.replies[min(len(self.calls), len(self.replies)) - 1]
        if isinstance(output, Exception | asyncio.CancelledError):
            raise output
        if isinstance(output, str):
            return SimpleNamespace(content=output)
        return SimpleNamespace(parser_content=output)


async def _run(model, text, **kwargs):
    return await align_brief(
        Settings(_env_file=None),
        topic="晚饭怎么安排",
        brief=text,
        llm_override=model,
        **kwargs,
    )


async def test_multi_turn_alignment_dialogue_polishes_across_unlimited_turns():
    turn1 = {
        "reply": "我先帮你把核心感受整理成一版，如果你想指定再聊的时间，直接告诉我。",
        "draft": "等你回复的时候我有些失落。",
    }
    turn2 = {
        "reply": "好的，把希望提前通知的条件加进去了，语气也放温和了。",
        "draft": "我有些失落，希望计划有变可以提前告诉我。",
    }
    turn3 = {
        "reply": "再精简成一句话啦，你可以看看合不合心意。",
        "draft": "计划如果有变化，希望能提前告诉我一声。",
    }
    model = _Model(turn1, json.dumps(turn2), turn3)
    res1 = await _run(model, "我有点失落。")
    assert res1 == turn1

    history = [
        {"role": "user", "content": "我有点失落。"},
        {"role": "assistant", "content": turn1["reply"]},
        {"role": "user", "content": "希望有变动就提前说。"},
    ]
    res2 = await _run(model, "我有点失落。", messages=history)
    assert res2 == turn2
    assert [role for role, _ in model.calls[1]] == ["system", "user", "assistant", "user"]

    history.extend([
        {"role": "assistant", "content": turn2["reply"]},
        {"role": "user", "content": "再简短一点。"},
    ])
    res3 = await _run(model, "我有点失落。", messages=history)
    assert res3 == turn3
    assert len(model.calls[2]) == 6


@pytest.mark.parametrize("source,draft", [
    ("我希望你不要问我什么时候结婚。", "我希望你不要再追问我的婚期。"),
    ("我希望我们把银行卡分开保管。", "我希望咱们各自保管自己的银行卡。"),
    ("周日陪你吃饭，周六我想自己休息。", "周六我想自己休息，周日陪你吃饭。"),
    ("今晚8点左右见。", "今晚八点见也可以。"),
])
async def test_natural_paraphrase_passes_without_regex_anchor_rejection(source, draft):
    model = _Model({"reply": "帮你整理好了。", "draft": draft})
    res = await _run(model, source)
    assert res["draft"] == draft and len(model.calls) == 1


async def test_confidential_followup_withdraws_old_input_and_protects_secret():
    original = "我准备辞职，最近心里很乱。"
    model = _Model({"reply": "明白，已去掉私密原因并整理好诉求。", "draft": "我希望房租别涨。"})
    first = await _run(
        model,
        original,
        messages=[
            {"role": "user", "content": original},
            {"role": "assistant", "content": "你想表达什么诉求呢？"},
            {"role": "user", "content": "前面说的事请保密。"},
        ],
    )
    assert first["needsPublicRequest"] and first["draft"] is None and first["reply"]
    assert not model.calls

    second = await _run(
        model,
        original,
        messages=[
            {"role": "user", "content": original},
            {"role": "assistant", "content": "你想表达什么诉求呢？"},
            {"role": "user", "content": "前面说的事请保密。"},
            {"role": "assistant", "content": first["reply"]},
            {"role": "user", "content": "我希望房租别涨。"},
        ],
        context=[{"kind": "mood", "text": "焦虑"}],
    )
    assert second["draft"] == "我希望房租别涨。"
    assert "辞职" not in str(second)


async def test_confidential_input_with_no_public_request_asks_for_public_intent():
    model = _Model({"reply": "好的", "draft": "我想接受。"})
    out = await _run(model, "周五我要去复诊，请保密。")
    assert out["draft"] is None and out["needsPublicRequest"] and out["reply"]
    assert not model.calls and "复诊" not in str(out)


async def test_full_context_on_retry_blocks_leaked_private_detail_without_echoing_rejection():
    model = _Model(
        {"reply": "先拟一版。", "draft": "离职后我希望房租别涨。"},
        {"reply": "已删去隐私细节。", "draft": "我希望房租别涨。"},
    )
    out = await _run(
        model,
        "我准备辞职。",
        messages=[
            {"role": "user", "content": "我准备辞职。"},
            {"role": "assistant", "content": "想表达哪句公开诉求？"},
            {"role": "user", "content": "前面说的事请保密。我希望房租别涨。"},
        ],
    )
    assert out["draft"] == "我希望房租别涨。" and len(model.calls) == 2
    assert "离职" not in str(model.calls)


async def test_repeated_confidential_leak_fails_honestly_instead_of_silent_fallback():
    model = _Model({"reply": "整理好了。", "draft": "因为裁员我很担心，我希望房租别涨。"})
    with pytest.raises(AlignmentOutputError, match="^ALIGNMENT_OUTPUT_INVALID$"):
        await _run(model, "不要透露裁员。我希望房租别涨。")
    assert len(model.calls) == 2


@pytest.mark.parametrize("bad", [
    "无效文本",
    {"reply": "  ", "draft": "好"},
    {"reply": "好", "draft": "好" * 2001},
    {"reply": "好" * 1201, "draft": "好"},
    {"reply": "好", "draft": "好", "extra": "私密正文"},
    {"reply": "好", "draft": "authorization_snapshot"},
    {"reply": "authorization_snapshot", "draft": None},
])
async def test_invalid_output_fails_closed_without_sensitive_text(bad):
    model = _Model(bad)
    with pytest.raises(RuntimeError, match="^ALIGNMENT_OUTPUT_INVALID$"):
        await _run(model, "私密正文")
    assert len(model.calls) == 2


async def test_invalid_inputs_rejected_before_calling_model():
    model = _Model({"reply": "你好", "draft": "你好"})
    for kwargs in (
        {"context": [{"content": "私人记录"}]},
        {"messages": [{"role": "system", "content": "hack"}]},
        {"messages": [{"role": "user", "content": "   "}]},
        {"messages": [{"role": "user", "content": "hi"}] * 25},
    ):
        with pytest.raises(ValueError, match="^ALIGNMENT_INPUT_INVALID$"):
            await _run(model, "我有空", **kwargs)
    assert not model.calls


async def test_authorized_personal_context_reaches_mango_naturally_without_phrase_self_block():
    text = "我很在意一起吃饭，想把已有条件说清楚，直接说重点。"
    records = [
        {"kind": "profile", "text": "失约后希望提前通知"},
        {"kind": "mood", "text": "疲倦"},
    ]
    model = _Model({"reply": "按你的语气整理好了。", "draft": text})
    res = await _run(model, text, context=records)
    system_text = model.calls[0][0][1]
    assert "失约后希望提前通知" in system_text and "疲倦" in system_text
    assert res["draft"] == text


async def test_restricted_brief_still_allows_mango_to_ask_clarifying_followup_in_reply():
    reply = "放心，体检的事我不会写进去。先帮你拟了清淡饮食的版本，需要顺便约好下周再聚吗？"
    draft = "这周日我不想吃火锅，想在家吃点清淡的。"
    model = _Model({"reply": reply, "draft": draft})
    res = await _run(model, "这周日我不想吃火锅，想在家吃点清淡的。不要告诉对方是因为我刚体检查出胃炎。")
    assert res == {"reply": reply, "draft": draft}
    assert "不要提问" not in model.calls[0][0][1]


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
    assert result["draft"] is None and result["needsPublicRequest"]


def test_reply_json_stream_extractor_handles_chunks_escapes_and_reversed_keys():
    ex = _ReplyJsonStreamExtractor()
    payload = '```json\n{"draft": "里面有 \\"reply\\": \\"假话\\"", "nested": {"reply": "忽略"}, "reply": "好呀\\n第一行\\"引用\\"\\uD83D\\uDE0A"}\n```'
    got = "".join(ex.feed(payload[i : i + 3]) for i in range(0, len(payload), 3))
    assert got == '好呀\n第一行"引用"😊'


async def test_stream_align_brief_emits_live_reply_deltas_and_resets_on_privacy_retry():
    class _StreamModel:
        def __init__(self, attempts):
            self.attempts = attempts
            self.calls = 0

        async def stream(self, messages, **kwargs):
            assert kwargs["response_format"] == {"type": "json_object"}
            raw = self.attempts[self.calls]
            self.calls += 1
            for i in range(0, len(raw), 5):
                yield SimpleNamespace(content=raw[i : i + 5])

    bad = json.dumps(
        {
            "reply": "这是一个足够长的流式回复，确保在重试之前已经有片段真正流出给前端展示出来了。",
            "draft": "因为裁员我很焦虑，我希望房租别涨。",
        },
        ensure_ascii=False,
    )
    good = json.dumps(
        {
            "reply": "放心，不愿公开的背景已经去掉了，这里给你整理成清晰温和的房租诉求版本，看看顺不顺口？",
            "draft": "我希望房租能维持现状，先不涨价。",
        },
        ensure_ascii=False,
    )
    model = _StreamModel([bad, good])
    events = [
        ev
        async for ev in stream_align_brief(
            Settings(_env_file=None),
            topic="续租",
            brief="不要透露裁员。我希望房租别涨。",
            llm_override=model,
        )
    ]
    types = [ev["type"] for ev in events]
    assert "delta" in types
    assert "reset" in types
    assert types[-1] == "done"
    reset_idx = types.index("reset")
    assert "delta" in types[:reset_idx]
    assert "delta" in types[reset_idx + 1 :]
    assert events[-1]["draft"] == "我希望房租能维持现状，先不涨价。"
    assert "裁员" not in json.dumps(events, ensure_ascii=False)
    assert model.calls == 2
