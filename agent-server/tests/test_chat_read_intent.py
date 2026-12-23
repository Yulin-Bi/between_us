"""Everyday statements must not act as tool calls or cancel a real refusal."""

import pytest

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import AGREEMENTS, DRAFT, EMOTIONS, MEMOS, RECALL, plan_access


READS = {MEMOS, RECALL, EMOTIONS, AGREEMENTS}


@pytest.mark.parametrize("statement", [
    "我吃饭一向不碰香菜。",
    "我一直不碰坚果。",
    "我们不动用备用金。",
    "医生劝我这周别碰酒。",
    "同事叮嘱我别动用公共经费。",
    "我特别碰巧赶上末班车了。",
])
def test_clear_personal_statement_leaves_the_decision_to_the_agent(statement):
    access = plan_access(statement)
    assert access == plan_access("我一向喜欢早起。")
    turn = MemoryTurn.prepare(statement, 1, access, "owner", "space", [], disabled=False)
    assert turn.available == {"remember", "update_memory"} and turn.pending is None
    assert not MemoryTurn.prepare(statement, None, access, "owner", "space", [], disabled=False).available


@pytest.mark.parametrize("text", [
    "别碰。", "别动用。", "别碰它。", "不要动用这些。", "你别碰我的东西。",
    "我不想让你碰。", "帮我查备忘，先别碰了。", "你别动用我之前说过的。",
    "我不碰这些。", "我不动用那部分信息。", "我不碰过去的事情。",
    "我不碰了。", "今天我不碰。", "我的都不碰。", "旧的我不碰。",
    "我不碰上次说的。", "我不碰存档。", "我们不动用别人的。",
    "我不动用刚刚给过的。", "我们不动用私密文件。", "别动用备用金。",
    "帮我不碰。", "我不碰。", "别碰到它。", "那部分我不碰。",
    "她嘱咐我别碰她的隐私。", "动用这些资料我不同意，你别碰。",
])
def test_unspecified_commands_and_anaphora_stay_restricted(text):
    access = plan_access(text)
    assert READS <= access.blocked and not access.required
    assert not access.include_preferences and not access.include_chat_memory


@pytest.mark.parametrize("text, expected", [
    ("别碰我的情绪记录。", "别查我的情绪记录。"),
    ("今天不动用任何工具。", "今天不用任何工具。"),
    ("我不碰我的待办。", "我不查我的待办。"),
    ("之前的私聊我不动用。", "之前的私聊我不查。"),
    ("他劝我别碰个人画像。", "别查个人画像。"),
    ("我不动用共同记忆，只查个人记忆。", "别查共同记忆，只查个人记忆。"),
    ("备忘别碰，帮我查待办。", "备忘别查，帮我查待办。"),
    ("我不碰辣，只查随记。", "只查随记。"),
    ("我不动用公款，别查情绪，只看小约定。", "别查情绪，只看小约定。"),
    ("我不碰辣，别查任何记录。", "别查任何记录。"),
    ("我不碰辣也不查。", "不查。"),
    ("我不碰辣，查她最近的备忘。", "查她最近的备忘。"),
    ("我不碰辣。只按本条消息回答。", "只按本条消息回答。"),
])
def test_sources_and_other_restrictions_still_win(text, expected):
    assert plan_access(text) == plan_access(expected)


def test_quoted_words_are_not_an_instruction_and_refusal_to_save_still_wins():
    assert plan_access("把“别碰我的备忘”翻译成英文。").blocked == set()
    statement = "我一向不碰奶制品，别保存。"
    turn = MemoryTurn.prepare(statement, 1, plan_access(statement), "owner", "space", [], disabled=False)
    assert not turn.available and turn.pending is None
    assert READS | {DRAFT} <= plan_access("我不碰奶制品，不要动用任何工具。").blocked
