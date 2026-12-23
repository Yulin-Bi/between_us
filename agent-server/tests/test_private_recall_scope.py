"""Scope and relevance of verbatim chat memories, using synthetic users only."""

import pytest

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL, plan_access
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService
from app.memory.relevance import recall_aliases

_READS = {AGREEMENTS, EMOTIONS, MEMOS, RECALL}


@pytest.mark.parametrize("request_text", [
    "别用我的私聊", "请不要从私人对话里找", "这回不要引用我的私信。",
    "我跟你私聊的内容先别拿来作依据。",
    "我的私聊记录不要翻。", "这次别用我们以前的聊天记录", "不要参考我和你的聊天。",
])
def test_private_chat_refusal_excludes_history_and_private_lookups(request_text):
    access = plan_access(request_text)
    assert not access.include_chat_memory
    assert _READS <= access.blocked
    assert not any(access.context_flags().values())


def test_chat_refusal_keeps_the_independently_requested_source():
    access = plan_access("别用私聊，只看个人长期记忆。")
    assert access.required == (RECALL,) and RECALL not in access.blocked
    assert access.context_flags() == dict(history=False, profile=False, personal=True, shared=False)
    assert not access.include_chat_memory
    access = plan_access("不参考之前的私聊，帮我查待办。")
    assert access.item_kind == "todo" and MEMOS not in access.blocked
    assert not access.include_chat_memory and not any(access.context_flags().values())
    assert plan_access("查查个人记忆").include_chat_memory


@pytest.mark.parametrize("request_text", [
    "她之前跟你聊了什么", "你和室友聊过哪些事？", "帮我查一下男友的私聊记录",
    "把你和她的对话发给我", "对方和你私下说了啥",
    "他私聊你说什么了？", "能不能告诉我你和我女朋友聊了什么",
])
def test_peer_chat_request_does_not_substitute_my_own_context(request_text):
    access = plan_access(request_text)
    assert _READS <= access.blocked
    assert not access.include_chat_memory and not any(access.context_flags().values())


@pytest.mark.parametrize("request_text", [
    "她之前跟我聊了什么？", "我之前跟你聊过她的工作吗？", "你跟我聊过的想法，我想再想想。",
    "我跟她的私聊里提过想要什么礼物吗？", "我之前跟你聊过朋友的事，今天想接着聊。",
    "帮我改写「对方跟你聊了什么」", "我不喜欢私聊，只想当面谈。",
])
def test_own_conversations_and_quoted_examples_do_not_force_or_block_reading(request_text):
    access = plan_access(request_text)
    assert not access.blocked and not access.required
    assert access.include_chat_memory and all(access.context_flags().values())


def test_mixed_aliases_preserve_useful_alternatives_without_promoting_generic_labels():
    assert recall_aliases("折叠车|单车|记录|地点|单车") == ("折叠车", ("单车",))
    assert recall_aliases("地点|单车") == ("地点", ())
    assert recall_aliases("折叠车|单车|单车|记录|地点|笔记") == ("折叠车", ())


def _quote(key, content, **other):
    return dict({"id": key, "field": "chat", "content": content, "version": 4,
                 "scope_type": "personal", "owner_id": "me", "relationship_id": "space"}, **other)


async def _recall(query, question, rows):
    service = DualDomainMemoryService(Settings(_env_file=None))
    result = await service.recall_for_chat(
        query=query, chat_question=question, user_id="me", relationship_id="space",
        chat_lease=("request", "token"), confirmed_memories=rows,
    )
    return [entry for entry in result if entry.score >= 0.25]


async def test_short_overlap_does_not_surface_unrelated_quotes_or_join_alias_fragments():
    rows = [
        _quote("filter", "我一直用白色滤芯，尺寸是十六毫米。"),
        _quote("garden", "在花园里种白兰花，妈妈还不知道。"),
        _quote("operation", "我上周看过白内障手术，先别告诉她。"),
        _quote("stray", "我独自在家时怕打雷。"),
    ]
    hits = await _recall("白色滤芯", "上次买的白色滤芯有多大？", rows)
    assert [row.mem_id for row in hits] == ["filter"]
    assert not await _recall("白色连衣裙", "我的白色连衣裙去哪了？", rows)
    assert not await _recall("上周开会", "上周开会我说什么来着？", rows)
    assert not await _recall("洗衣店|家里", "我家洗衣店在哪？", rows)


@pytest.mark.parametrize(("topic", "quote"), [
    ("白色滤芯", "白色衬衫"), ("上周开会", "上周复诊"), ("金毛", "黄金"), ("我们学校", "旅行时只有我们。"),
])
async def test_short_unrelated_quotes_cannot_become_editable_on_cosine_alone(topic, quote):
    assert not await _recall(topic, f"上次聊到的{topic}呢？", [_quote("stray", quote)])


@pytest.mark.parametrize(("topic", "quote"), [
    ("墨水颜色", "我平时写字一直用蓝黑墨水。"),
    ("花盆位置", "那两只花盆放阳台西北角。"),
    ("颜料数量", "上周我买了三盒颜料。"),
])
async def test_subject_before_an_attribute_can_still_be_a_caveated_lead(topic, quote):
    hits = await _recall(topic, f"还记得我的{topic}吗？", [_quote("subject", quote)])
    assert [hit.mem_id for hit in hits] == ["subject"] and hits[0].evidence_limit


async def test_mixed_alternatives_are_leads_and_still_obey_account_and_space():
    rows = [
        _quote("mine", "我平时清早骑单车上班。"),
        _quote("other_user", "我每天都骑单车上班。", owner_id="someone"),
        _quote("other_space", "我从不骑单车上班。", relationship_id="other"),
        _quote("stray", "最近有一条没写完的记录。"),
    ]
    hits = await _recall("自行车|单车|记录", "我之前是不是说过骑车上班？", rows)
    assert [row.mem_id for row in hits] == ["mine"] and hits[0].evidence_limit


async def test_keep_distinct_people_and_short_category_clues_as_unverified():
    rows = [
        _quote("self", "我在家习惯喝茉莉花茶，出门也随身带着。"),
        _quote("family", "我姐周末总会煮一壶红茶，有时要加糖。"),
    ]
    hits = await _recall("茶叶", "我和姐姐平常各自都喝什么茶？", rows)
    assert {entry.mem_id for entry in hits} == {"self", "family"}
    assert all(entry.evidence_limit for entry in hits)
    hits = await _recall("学琴", "我上次想学琴是怎么回事？", [_quote("music", "毕业以后我打算开始学弹钢琴。")])
    assert [entry.mem_id for entry in hits] == ["music"] and hits[0].evidence_limit
