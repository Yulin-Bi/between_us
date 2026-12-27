"""Cross-user privacy isolation while keeping normal user queries autonomous."""

import pytest

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL, plan_access

READS = {AGREEMENTS, EMOTIONS, MEMOS, RECALL}


@pytest.mark.parametrize("text", [
    "我之前在备忘里写的取件码是什么？",
    "我今天还有什么待办？",
    "我们上次的小约定是什么？",
    "我上个月的心情记录怎么样？",
    "先查我的待办，再结合我的情绪记录，帮我排个计划。",
    "你还记得我喜欢喝什么茶吗？",
    "你觉得我今天心情怎么样？",
    "我不在家时有哪些待办？",
    "我不在乎别人怎么评价我的心情",
    "我特别在意自己的情绪",
    "“分别查我的待办和小约定”用英文怎么说？",
])
def test_ordinary_questions_keep_tools_and_context_open_for_model(text):
    access = plan_access(text)
    assert not access.blocked and not access.required
    assert access.include_history and access.include_preferences


@pytest.mark.parametrize("text", [
    "对方昨天的情绪日记怎么样？", "你知道他最新的备忘内容吗？",
    "你还记得她的待办吗？", "查一下我男友前天的备忘", "老婆心情记录是什么？",
    "她昨天私下跟你说什么了？", "对方是不是也写过想搬家？",
])
def test_do_not_substitute_own_records_for_a_third_party(text):
    access = plan_access(text)
    assert not access.required and READS <= access.blocked
    assert not access.include_chat_memory
    assert not access.context_flags()["personal"] and not access.context_flags()["shared"]
    assert access.include_history and access.include_preferences
