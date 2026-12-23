"""Scope of chat memory changes. These tests exercise proposals, not model routing."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access


def turn(message):
    return MemoryTurn.prepare(message, 1, plan_access(message), "self", "space", [], disabled=False)


@pytest.mark.parametrize("text", [
    "请勿记录我的地址。",
    "关于我的新工作，这话只限这次对话。",
    "我在北郊住，这事不想被保存。",
    "我不想留下记录。这次借住在朋友家。",
    "这段话别放进档案。",
    "我最近在看房。请别把这些写进我的画像。",
    "我在考虑换工作，不要\n保存。",
    "我想记住这个 PIN 码，654234。",
    "我的登录验证码是 143098。",
    "我的帐号的ＰＩＮ是 234555。",
    "验证码是 524333。把这串数字记住。",
    "我朋友说“记住我不喜欢蓝色”。",
    "My passcode is 341276.",
])
def test_retention_refusal_or_credentials_block_writes(text):
    assert not turn(text).available


@pytest.mark.parametrize("text, fragment", [
    ("我不喜欢 木质香水。", "木质香水。"),
    ("我不喜欢排队，只有特别想看的演出除外。", "我不喜欢排队"),
    ("这几天例外，我改喝热水。", "我改喝热水。"),
    ("同事请假的这两天，我替她开门。", "我替她开门。"),
    ("下雨的时候，我会走地下通道。", "我会走地下通道。"),
    ("我还不确定，是不是以后改去小剧场。", "是不是以后改去小剧场。"),
    ("我姐姐说，她不吃榴莲。", "她不吃榴莲。"),
    ("我姐姐说“好。我每天要读书。”", "我每天要读书。"),
    ("我喜欢冷色，不对，我其实偏爱暖色。", "我喜欢冷色"),
    ("我不太喜欢：过亮的颜色。", "过亮的颜色。"),
])
def test_qualifiers_and_subjects_must_not_be_cut(text, fragment):
    t = turn(text)
    assert not t.propose("remember", fragment)["accepted"]
    assert t.pending is None


@pytest.mark.parametrize("text", [
    "我今天只是临时换用保温杯。",
    "我这三天改坐地铁。",
    "这两天我每天晚一点起床。",
    "这周我换了午饭时间。以后还是老样子。",
    "就这一次，我住一楼吧。",
    "我暂时改在下午练琴。",
    "我还没决定要不要换车。",
])
def test_short_exceptions_do_not_replace_old_habits(text):
    t = turn(text)
    t.visible[1] = ("old", 3)
    for name in ("remember", "update_memory"):
        result = t.propose(name, text, ref=1)
        assert not result["accepted"] and result["hint"]
        assert t.pending is None


@pytest.mark.parametrize("text, quote", [
    ("我从今天开始每天练字。", "我从今天开始每天练字。"),
    ("从这周起我固定晚上游泳。", "从这周起我固定晚上游泳。"),
    ("每次临时改计划，我都会不安。", "每次临时改计划，我都会不安。"),
    ("如果需要临时加班，我通常自己带饭。", "如果需要临时加班，我通常自己带饭。"),
    ("我习惯上午送件。你帮我记着，我老忘了跟店主说。", "我习惯上午送件。"),
    ("请记住我习惯上午送件，我总忘记。", "我习惯上午送件"),
    ("我现在不再吃甜食。", "我现在不再吃甜食。"),
    ("这周我换乘渡轮，我平时坐大巴。", "我平时坐大巴。"),
    ("我特别喜欢橙色，请记住。", "我特别喜欢橙色"),
    ("我爱读小说，比如历史小说。", "我爱读小说，比如历史小说。"),
    ("下雨的时候，我会走地下通道。", "下雨的时候，我会走地下通道。"),
    ("如果周末没加班，我一般会去博物馆。", "如果周末没加班，我一般会去博物馆。"),
    ("我从不加冰。你会推荐什么？", "我从不加冰。"),
    ("我喜欢藏蓝。帮我记下。", "我喜欢藏蓝。"),
    ("请记住，下个月我们要搬家。请保密。", "下个月我们要搬家。请保密。"),
    ("帮我记住，我最喜欢的书是“复活”。", "我最喜欢的书是“复活”。"),
    ("我平时选素菜，但今天临时点了肉。", "我平时选素菜"),
    ("今天临时加班，平时我一般六点下班。", "平时我一般六点下班。"),
    ("我平时喜静，但只有休息日才在家。", "我平时喜静，但只有休息日才在家。"),
    ("我喜欢清静，我想知道你为什么喜欢这里？", "我喜欢清静"),
])
def test_user_can_state_durable_needs_or_entrust_a_future_plan(text, quote):
    t = turn(text)
    assert t.propose("remember", quote)["accepted"]
    assert t.pending["quote"] == quote


def test_retry_for_the_stable_part_does_not_consume_the_update():
    change = "以后我固定周六上课。"
    text = change + "这周临时改周五。"
    t = turn(text)
    t.visible[2] = ("old", 4)
    rejected = t.propose("update_memory", text, ref=2)
    assert not rejected["accepted"] and rejected["hint"]
    assert t.propose("update_memory", change, ref=2)["accepted"]
    assert t.pending["target"] == "old" and t.pending["quote"] == change


@pytest.mark.asyncio
async def test_older_query_uses_the_same_topic_aliases_as_local_recall():
    t = turn("我换了通勤方式。")
    t.has_older = True
    db = SimpleNamespace(rpc_as_admin=AsyncMock(return_value=[]))
    args = db, "self", "space", "req", "token"
    for invalid in (" ", "\x00", "a" * 65, "a", "|公交车"):
        await t.older(*args, invalid)
    db.rpc_as_admin.assert_not_called()
    await t.older(*args, "出行|记录|公交车|公交车|a")
    assert db.rpc_as_admin.await_args.args[1]["p_terms"] == ["出行", "公交车"]
    await t.older(*args, "出行|公交车|地铁|开车|走路|打车")
    assert db.rpc_as_admin.await_args.args[1]["p_terms"] == ["出行"]


@pytest.mark.parametrize("condition", ["这事先别跟别人说。", "请保密。", "暂时别告诉对方。"])
def test_save_the_confidentiality_condition_alongside_the_fact(condition):
    fact = "我准备换城市。"
    t = turn(fact + condition)
    assert not t.propose("remember", fact)["accepted"] and t.pending is None
    assert t.propose("remember", fact + condition)["accepted"]
    assert t.pending["quote"] == fact + condition


def test_negative_preference_and_a_separate_save_request():
    original = "我订房一向要安静，别靠电梯。"
    assert turn(original + "麻烦你帮我记下这条。").propose("remember", original)["accepted"]
    assert not turn(original + "保存就算了。").available
    assert not turn(original + "这条请别保存。").available


def test_routine_cue_changes_neither_access_nor_pending_operation():
    statement = turn("我每到一个新住处都会先熟悉逃生路线。")
    ordinary = turn("我昨天认识了新邻居。")
    assert statement.routine_hint() and not ordinary.routine_hint()
    assert statement.available == ordinary.available and statement.pending is None
    assert not turn("不要保存，我一直住在这里。").routine_hint()
    assert not turn("我一般会先和谁商量？").routine_hint()
    assert not turn("朋友说“我一般都自己做饭”。").routine_hint()


def test_reporting_forgetfulness_does_not_request_erasure():
    fact = "我每天出门先检查窗户。"
    t = turn(fact + "我经常忘了关窗。")
    assert "forget_memory" not in t.available and t.propose("remember", fact)["accepted"]
    assert not turn("我总是忘记关窗，这次不用记下来。").available
    assert not turn("我总是忘记关窗。请忘掉我的住址。").available
