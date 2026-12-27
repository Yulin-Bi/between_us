"""Program-boundary checks for Mango proactive companion care."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.mango_care import MangoCareEngine
from app.config import Settings

pytestmark = pytest.mark.asyncio

_KIND_NOTE = "今天可以慢一点，你有自己的节奏，不用马上回复我。"
_EVENING = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def _engine(content=_KIND_NOTE, kind="message", should_send=True):
    model = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(
        parser_content={"should_send": should_send, "kind": kind, "content": content},
    )))
    return MangoCareEngine(Settings(_env_file=None), llm_override=model), model.invoke


async def test_no_model_when_all_inputs_are_empty():
    engine, invoke = _engine()
    result = await engine.evaluate(recent_emotions=[{"content": "   "}], open_todos=[])
    assert not result.should_send and result.reason == "no_recent_signals"
    invoke.assert_not_awaited()


async def test_model_receives_authorized_emotion_notes_and_can_decide_not_to_send():
    engine, invoke = _engine(content="", should_send=False)
    result = await engine.evaluate(
        recent_emotions=[{"content": "已经休息好了，今天轻松多了。", "mood": "平静"}],
    )
    assert not result.should_send and not result.content
    invoke.assert_awaited_once()
    prompt = invoke.await_args.args[0][1].content
    data = json.loads(prompt.split("\n", 1)[1])
    assert data["recent_emotions"][0]["content"] == "已经休息好了，今天轻松多了。"
    assert data["recent_emotions"][0]["mood"] == "平静"


@pytest.mark.parametrize("text", ["   ", "来试试吧，" * 24])
async def test_blank_or_overlong_cards_are_dropped(text):
    engine, _ = _engine(text)
    result = await engine.evaluate(recent_emotions=[{"mood": "生气"}])
    assert not result.should_send and not result.content and result.reason == "card_length"


async def test_moderately_longer_warm_card_and_own_note_empathy_pass_in_solo_space():
    note = "今天在会议室改了一整天方案实在太累了，脑子都转不动了。"
    warm = "今天在会议室改了一整天方案确实辛苦了，现在就先合上电脑，给自己倒杯温水慢悠悠歇一会儿吧，洗个热水澡把紧绷的肩膀放松下来，今晚什么都不用急着想，按自己的节奏早点休息。"
    assert 75 < len(warm) <= 110
    engine, _ = _engine(warm)
    result = await engine.evaluate(recent_emotions=[{"mood": "疲倦", "content": note}], now=_EVENING)
    assert result.should_send and result.content == warm


@pytest.mark.parametrize("note", [
    "今天太累了，下班真不想看手机消息。",
    "加班完脑子发胀，不想回微信消息。",
    "实在不想看工作群消息了，只想躺着发呆。",
])
async def test_phone_or_im_notification_venting_does_not_pause_mango_care(note):
    engine, invoke = _engine()
    result = await engine.evaluate(recent_emotions=[{"mood": "疲倦", "content": note}], now=_EVENING)
    assert result.should_send
    invoke.assert_awaited_once()


@pytest.mark.parametrize("text", [
    "今天辛苦了，早点休息吧。",
    "别急着把事情都做完，留点时间给自己也很好。",
    "明天早上想和我出门走几步吗？按自己的节奏就好。",
])
async def test_natural_warm_cards_pass_without_word_ban_interception(text):
    engine, _ = _engine(text)
    result = await engine.evaluate(recent_emotions=[{"mood": "疲倦"}], now=_EVENING)
    assert result.should_send and result.content == text


async def test_open_todos_pass_sanitized_summary_and_recent_cards_for_model_dedup():
    engine, invoke = _engine("如果你愿意，现在要不要和我一起听首喜欢的歌？", "invitation")
    result = await engine.evaluate(
        open_todos=[{"content": "内部安排"}] * 3,
        recent_cards=[{"kind": "invitation", "content": "一起散步吧", "status": "declined"}],
    )
    assert result.should_send
    prompt = invoke.await_args.args[0][1].content
    data = json.loads(prompt.split("\n", 1)[1])
    assert data["open_todo_count"] == 3
    assert data["open_todos"] == ["内部安排"]
    assert data["recent_cards"] == [{"kind": "invitation", "status": "declined", "content": "一起散步吧"}]
