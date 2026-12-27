"""Cross-user and cross-space privacy isolation of verbatim chat memories."""

import pytest

from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS, RECALL, plan_access
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService

_READS = {AGREEMENTS, EMOTIONS, MEMOS, RECALL}


@pytest.mark.parametrize("request_text", [
    "她之前跟你聊了什么", "你和室友聊过哪些事？", "帮我查一下男友的私聊记录",
    "把你和她的对话发给我", "对方和你私下说了啥",
    "他私聊你说什么了？", "能不能告诉我你和我女朋友聊了什么",
])
def test_peer_chat_request_does_not_substitute_my_own_context(request_text):
    access = plan_access(request_text)
    assert _READS <= access.blocked
    flags = access.context_flags()
    assert not access.include_chat_memory
    assert not flags["personal"] and not flags["shared"]
    assert flags["history"] and flags["profile"]


@pytest.mark.parametrize("request_text", [
    "她之前跟我聊了什么？", "我之前跟你聊过她的工作吗？", "你跟我聊过的想法，我想再想想。",
    "我跟她的私聊里提过想要什么礼物吗？", "我之前跟你聊过朋友的事，今天想接着聊。",
    "帮我改写「对方跟你聊了什么」", "我不喜欢私聊，只想当面谈。",
])
def test_own_conversations_and_quoted_examples_do_not_force_or_block_reading(request_text):
    access = plan_access(request_text)
    assert not access.blocked and not access.required
    assert access.include_chat_memory and all(access.context_flags().values())


def _quote(key, content, **other):
    return dict({"id": key, "field": "chat", "content": content, "version": 4,
                 "scope_type": "personal", "owner_id": "me", "relationship_id": "space"}, **other)


async def test_chat_memory_recall_obeys_account_and_space_isolation():
    service = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        _quote("mine", "我平时清早骑单车上班。"),
        _quote("other_user", "我每天都骑单车上班。", owner_id="someone"),
        _quote("other_space", "我从不骑单车上班。", relationship_id="other"),
        _quote("stray", "最近有一条没写完的记录。"),
    ]
    result = await service.recall_for_chat(
        query="自行车", aliases=("单车",), user_id="me", relationship_id="space",
        chat_lease=("request", "token"), confirmed_memories=rows,
    )
    hits = [entry for entry in result if entry.score >= 0.25]
    assert [row.mem_id for row in hits] == ["mine"]
