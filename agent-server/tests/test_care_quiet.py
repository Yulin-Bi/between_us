"""Mango honors direct quiet requests locally before sending any signals."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.mango_care import MangoCareEngine
from app.config import Settings


def _engine():
    model = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(
        parser_content={"should_send": True, "content": "要不要找个舒服的角落，听一会儿喜欢的音乐？"},
    )))
    return MangoCareEngine(Settings(_env_file=None), llm_override=model), model.invoke


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [
    "别打扰我。", "不希望，你再 打扰。", "不要恢复关怀", "暂时别再发消息", "请勿打扰", "暂停主动关怀",
    "今天 不 想 被 打 扰", "别再给我发卡片", "不需要再来关心我", "我想一个人静静",
])
async def test_no_model_for_quiet_request_outside_prompt_sample(refusal):
    engine, invoke = _engine()
    for prefix in ([], [{"content": "新话题"}] * 8):
        decision = await engine.evaluate(
            recent_emotions=[*prefix, {"content": "合" * 250 + refusal, "mood": "疲倦"}],
            open_todos=[{"content": "任务"}] * 3,
        )
        assert not decision.should_send and decision.reason == "quiet_requested"
    invoke.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "先不要取消免打扰", "不要恢复主动关怀", "可以恢复关怀？", "“恢复关怀”", "今晚感觉好累",
])
async def test_pause_requires_unambiguous_resume(message):
    engine, invoke = _engine()
    decision = await engine.evaluate(
        recent_emotions=[{"content": message}, {"content": "不要打扰我"}],
    )
    assert not decision.should_send and decision.reason == "quiet_requested"
    invoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_bounded_emotion_themes_reach_model_after_resume():
    engine, invoke = _engine()
    decision = await engine.evaluate(
        recent_emotions=[
            {"content": "小张的事让我有点累。", "mood": "自定义心情", "created_at": "2026-12-20T09:20:00Z"},
            {"content": "请恢复主动关怀。"}, {"content": "不要打扰我"},
        ],
        recent_chat=[{"content": "私人聊天"}],
        open_todos=[{"content": "任务原文"}] * 10,
    )
    assert decision.should_send
    invoke.assert_awaited_once()
    prompt = invoke.await_args.args[0][1].content
    data = json.loads(prompt.split("\n", 1)[1])
    assert data["recent_emotions"][0] == {"time": "12-20 17:20", "themes": ["疲惫"]}
    assert data["open_todo_count"] == 8
    assert not any(token in prompt for token in ("小张", "自定义心情", "私人聊天", "任务原文", "关怀", "打扰我"))
