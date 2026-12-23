"""Care quality checks with a model deliberately ignoring its instructions."""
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


def _engine(content=_KIND_NOTE, kind="message"):
    model = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(
        parser_content={"should_send": True, "kind": kind, "content": content},
    )))
    return MangoCareEngine(Settings(_env_file=None), llm_override=model), model.invoke


@pytest.mark.parametrize("notes", [
    [{"content": "最近没有失眠，也不焦虑。"}],
    [{"content": "我不再难过了。"}, {"content": "昨天很难过"}],
    [{"content": "已经恢复，好多了。", "mood": "疲倦"}, {"content": "昨天好累"}],
    [{"content": "今天轻松了。"}, {"content": "以前很焦虑"}],
    [{"content": "失眠已经好了。"}, {"content": "昨晚失眠"}],
    [{"content": "今天去图书馆。"}] * 8 + [{"content": "好累"}],
])
async def test_no_model_when_prompt_has_no_current_signal(notes):
    engine, invoke = _engine()
    result = await engine.evaluate(recent_emotions=notes)
    assert not result.should_send and not result.content
    invoke.assert_not_awaited()


@pytest.mark.parametrize(("notes", "present", "absent"), [
    (["失眠已经好了，但还是很焦虑。"], "紧张", "睡眠困扰"),
    (["最近没再失眠，但仍然很累。", "昨天有点失眠"], "疲惫", "睡眠困扰"),
    (["我没有焦虑。", "昨晚又睡不着。"], "睡眠困扰", "紧张"),
    (["失眠好多了。", "昨天生气又失眠了"], "生气", "睡眠困扰"),
    (["现在还是很难过。", "前几天好多了。", "以前好累"], "难过", "疲惫"),
    (["没有加班，只是很累。"], "疲惫", "难过"),
])
async def test_recovery_only_suppresses_the_resolved_issue(notes, present, absent):
    engine, invoke = _engine()
    result = await engine.evaluate(recent_emotions=[{"content": n} for n in notes])
    assert result.should_send and result.content == _KIND_NOTE
    prompt = invoke.await_args.args[0][1].content
    data = json.loads(prompt.split("\n", 1)[1])
    themes = {t for row in data["recent_emotions"] for t in row["themes"]}
    assert present in themes and absent not in themes and notes[0] not in prompt


@pytest.mark.parametrize(("old", "new"), [
    ("陪我散步十分钟吗？", "要不要一起去楼下走走？路上可以看看树影。"),
    ("陪我听一会儿音乐？", "要不要放一首歌？喜欢的旋律可以陪你一会儿。"),
    ("要不要一起拉伸？", "试着活动一下肩膀吧，给自己留一点放空的时间。"),
])
async def test_paraphrased_declined_invitation_is_not_reissued(old, new):
    engine, invoke = _engine(new, "invitation")
    history = [{"kind": "invitation", "content": old, "status": "declined"}]
    result = await engine.evaluate(recent_emotions=[{"mood": "疲倦"}], recent_cards=history)
    assert not result.should_send and not result.content and result.reason == "declined_activity"
    assert old not in invoke.await_args.args[0][1].content


@pytest.mark.parametrize(("hour", "text", "expected"), [
    (12, "今早和我出门走几步，给自己几分钟慢下来的时间吧。", False),
    (12, "明天早上想和我出门走几步吗？按自己的节奏就好。", True),
    (12, "明天下午要不要放一首喜欢的歌，轻轻跟着哼两句？", True),
    (3, "夜深了，要不要找个舒服的姿势闭上眼睛，晚安。", False),
    (3, "中午要不要放一首喜欢的歌，轻轻跟着哼两句？", True),
])
async def test_current_beijing_time_is_used_without_banning_tomorrow(hour, text, expected):
    engine, _ = _engine(text, "invitation")
    result = await engine.evaluate(recent_emotions=[{"mood": "纠结"}], now=_EVENING.replace(hour=hour))
    assert result.should_send is expected
    if not expected:
        assert not result.content and result.reason == "wrong_time"


@pytest.mark.parametrize("text", [
    "检测到你近期状态有波动，我给你送来一份温暖。",
    "记得立刻回复我，告诉我你今天到底发生了什么。",
    "喝杯温水吧，不然我真的会很担心你现在的状态。",
    "   ",
    "来试试吧，" * 20,
])
async def test_high_pressure_or_out_of_range_cards_are_dropped(text):
    engine, _ = _engine(text)
    result = await engine.evaluate(recent_emotions=[{"mood": "生气"}])
    assert not result.should_send and not result.content


@pytest.mark.parametrize("text", [
    "今天辛苦了，早点休息吧。",
    "别急着把事情都做完，留点时间给自己也很好。",
])
async def test_brief_support_without_a_claim_about_task_status(text):
    engine, _ = _engine(text)
    result = await engine.evaluate(recent_emotions=[{"mood": "疲倦"}])
    assert result.should_send and result.content == text


async def test_open_tasks_still_allow_an_unrelated_optional_invitation():
    engine, invoke = _engine("如果你愿意，现在要不要和我一起听首喜欢的歌？", "invitation")
    result = await engine.evaluate(
        open_todos=[{"content": "内部安排"}] * 3,
        recent_cards=[{"kind": "invitation", "content": "一起散步吧", "status": "declined"}],
    )
    assert result.should_send
    prompt = invoke.await_args.args[0][1].content
    assert '"open_todo_count":3' in prompt and "内部安排" not in prompt and "一起散步吧" not in prompt


@pytest.mark.parametrize("text", [
    "昨晚又加班到很晚吧，今天可以稍微放慢些脚步。",
    "是不是刚才开会太紧张了，给自己倒杯温水吧。",
    "已经连续三天睡不好了吧，试试闭眼靠一会儿。",
])
async def test_general_mood_cannot_support_specific_events_or_duration(text):
    engine, invoke = _engine(text)
    result = await engine.evaluate(recent_emotions=[{"content": "这几天太累了。"}])
    assert not result.should_send and not result.content and result.reason == "unsupported_scene"
    invoke.assert_awaited_once()


async def test_open_tasks_do_not_establish_anxiety():
    engine, _ = _engine("最近一定很焦虑吧，要不要一起去楼下走几步？", "invitation")
    result = await engine.evaluate(open_todos=[{"content": "待办"}] * 3)
    assert not result.should_send and result.reason == "unsupported_scene"
