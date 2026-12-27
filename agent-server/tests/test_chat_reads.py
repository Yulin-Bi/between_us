"""Real SDK transport, synthetic streaming provider, stable tool lists, and cross-user privacy."""

import ast
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_reads import (
    AGREEMENTS, DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, EMOTIONS, MEMOS, RECALL, plan_access, plan_reads,
)
from app.agents.chat_todo_drafts import DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO
from app.agents.personal_assistant import (
    PersonalAssistantEngine, PersonalChatResult, _split_chat_fragment, _TOOL_PROTOCOL, validate_chat_output,
)
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory


@pytest.mark.parametrize("text", [
    "我刚写了几条备忘。帮我查查最近的备忘录",
    "查长期记忆，再看看备忘，再查记忆",
    "帮我看待办、最近的心情记录和小约定",
    "这次别查我的备忘，咱们随便聊聊",
    "别碰我的东西",
    "阳台薄荷浇水，仙人掌别碰就行",
    "把“只看小约定”翻译成英文",
    "我的记忆力很差",
    "她让我看看我这周还有哪些待办",
    "她问我今天还有什么待办",
    "朋友问我最近心情怎么样，帮我查查我这周的情绪记录",
    "她刚才提醒我，帮我看看今天的待办",
])
def test_ordinary_user_messages_keep_all_autonomous_tools_open(text):
    access = plan_access(text)
    assert not access.blocked and access.include_history and access.include_preferences


@pytest.mark.parametrize("text", [
    "帮我看看她本人的随记",
    "查一下对方的情绪笔记",
    "给我查一下对方昨天的私人备忘",
    "我的室友小川今天有哪些待办？",
    "她昨天私下跟你说什么了？",
])
def test_peer_privacy_requests_exclude_all_read_tools(text):
    _, excluded = plan_reads(text)
    assert {MEMOS, RECALL, EMOTIONS, AGREEMENTS} <= excluded


@pytest.fixture
def harness(monkeypatch):
    calls = []
    bridge = SimpleNamespace(rpc_as_user=AsyncMock(return_value=[{"content": "北门"}]))
    memory = SimpleNamespace(vector_backend="fixture", recall_for_chat=AsyncMock(return_value=[
        RecalledMemory("mine", "personal_inferred", "我第一次学车是舅舅教的", score=0.86),
    ]))
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_model="deepseek-flash",
                        llm_api_base="https://fixture.invalid/v1", llm_api_key="synthetic")
    engine = PersonalAssistantEngine(settings, bridge, memory)

    def turn(message, *, scripted=(), relationship=None, preferences=False,
             recall_query="第一次学车", ledger=None, text="一段直接生成的答复" * 12):
        start = len(calls)

        async def send(self, request):
            body = json.loads(request.content)
            calls.append(body)
            step = len(calls) - start - 1
            names = scripted[step] if step < len(scripted) else ()
            if isinstance(names, str):
                names = [names]
            if names:
                delta = {"tool_calls": [
                    {"index": i, "id": f"call_{step}_{i}", "type": "function",
                     "function": {"name": name, "arguments": json.dumps(
                         {"query": recall_query} if name == RECALL else {})}}
                    for i, name in enumerate(names)
                ]}
            else:
                delta = {"content": text}
            chunk = {"id": "test", "model": body["model"], "created": 100, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", **delta},
                                  "finish_reason": "tool_calls" if names else "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
        return engine.stream_turn(
            user_id="account", access_token="jwt", request_id="req", lease_token="lease",
            relationship_id=relationship, session_id=str(uuid4()), message=message,
            history=[{"role": "user", "content": "不用查了"}, {"role": "assistant", "content": "好"},
                     {"role": "user", "content": "查长期记忆"}, {"role": "assistant", "content": "不知道"}],
            confirmed_memories=[{"field": "tone", "content": "仅限内部测试的偏好标记"}] if preferences else ledger or [],
        )

    return turn, calls, bridge.rpc_as_user, memory.recall_for_chat


async def test_ledger_updates_distinguish_conflicting_preferences_without_exposing_metadata(harness):
    turn, calls, _, recall = harness
    recall.side_effect = DualDomainMemoryService(Settings(_env_file=None)).recall_for_chat
    rows = [
        dict(id="jan", owner_id="account", content="我喜欢喝咖啡", updated_at="2026-01-02T03:00:00Z"),
        dict(id="mar", owner_id="account", content="我改喝茶，不爱喝咖啡", updated_at="2026-03-20T18:00:00Z"),
        dict(id="apr", owner_id="account", content="我不喜欢喝咖啡", updated_at="2026-04-16T18:20:00Z"),
        dict(id="jun", owner_id="account", content="我爱跑步", updated_at="2026-06-01T01:00:00Z"),
        dict(id="other", owner_id="not-me", content="他喜欢喝咖啡", updated_at="2026-06-02T03:00:00Z"),
    ]
    for swapped in (False, True):
        if swapped:
            rows[0]["updated_at"], rows[2]["updated_at"] = rows[2]["updated_at"], rows[0]["updated_at"]
        events = [e async for e in turn("查一下长期记忆，我现在还喜欢喝咖啡吗？", relationship="space",
                                       recall_query="喜欢喝咖啡", ledger=rows, scripted=[RECALL])]
        wire = calls[-1]["messages"]
        memories = ast.literal_eval(wire[-1]["content"])["memories"]
        assert {m["content"]: m["updated_at"] for m in memories} == {
            "我喜欢喝咖啡": "2026-04-17 02:20" if swapped else "2026-01-02 11:00",
            "我不喜欢喝咖啡": "2026-01-02 11:00" if swapped else "2026-04-17 02:20",
            "我改喝茶，不爱喝咖啡": "2026-03-21 02:00",
        }
        assert all(set(m) == {"content", "domain", "source", "score", "updated_at"} for m in memories)
        system = wire[0]["content"]
        assert "更正" in system and "时间" in system
        result = events[-1]["result"]
        assert result.tool_calls == [{"tool": RECALL, "count": 3}]
        assert all("updated_at" not in m for m in result.recalled_memories)
        assert "updated_at" not in str(result.source_details)


@pytest.mark.parametrize("relationship", [None, "space"])
@pytest.mark.parametrize("order", [(MEMOS, RECALL), (RECALL, MEMOS)])
async def test_model_chooses_order_with_stable_tool_list(harness, relationship, order):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查备忘和长期记忆", relationship=relationship, scripted=order)]
    assert events[0]["type"] == "status"
    result = events[-1]["result"]
    assert [r["tool"] for r in result.tool_calls] == list(order)
    assert result.recalled_memories[0]["id"] == "mine"
    assert [c["tool_choice"] for c in calls] == ["auto"] * 3
    assert [c["messages"][-1]["role"] for c in calls] == ["user", "tool", "tool"]
    expected = {
        MEMOS, RECALL, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO,
    } | ({EMOTIONS, AGREEMENTS, DRAFT} if relationship else set())
    assert all({t["function"]["name"] for t in c["tools"]} == expected for c in calls)
    read.assert_awaited_once_with("jwt", "chat_read_sources", {
        "p_request": "req", "p_token": "lease", "p_tool": "personal_items", "p_limit": 8,
    })
    recall.assert_awaited_once_with(query="第一次学车", user_id="account", relationship_id=relationship,
                                   confirmed_memories=[], top_k=10, chat_lease=("req", "lease"), trajectory=[])


@pytest.mark.parametrize("batch", [(MEMOS, RECALL), (RECALL, MEMOS)])
async def test_model_can_batch_independent_reads_and_keep_both_results(harness, batch):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查备忘和长期记忆", scripted=[batch])]
    assert sorted(r["tool"] for r in events[-1]["result"].tool_calls) == sorted(batch)
    read.assert_awaited_once()
    recall.assert_awaited_once()
    assert recall.await_args.kwargs["query"] == "第一次学车"
    assert len(calls) == 2 and all(c["tool_choice"] == "auto" for c in calls)
    selected = calls[1]["messages"][-3]["tool_calls"]
    assert [t["function"]["name"] for t in selected] == list(batch)
    assert {m["tool_call_id"] for m in calls[1]["messages"][-2:]} == {t["id"] for t in selected}


async def test_source_mention_is_not_a_mandatory_read(harness):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查一下备忘和长期记忆，先说说你打算怎么查。")]
    assert len(calls) == 1 and calls[0]["tool_choice"] == "auto"
    assert events[-1]["result"].tool_calls == []
    read.assert_not_awaited()
    recall.assert_not_awaited()


async def test_empty_is_a_completed_read(harness):
    turn, calls, read, recall = harness
    read.return_value = []
    events = [e async for e in turn("帮我查备忘", scripted=[MEMOS])]
    assert events[-1]["result"].tool_calls == [{"tool": MEMOS, "count": 0}]
    assert len(calls) == 2 and calls[-1]["tool_choice"] == "auto"
    recall.assert_not_awaited()


@pytest.mark.parametrize("case", ["peer_denied", "expired"])
async def test_cannot_deliver_expired_or_peer_unauthorized_read(harness, case):
    turn, calls, read, recall = harness
    message = "帮我查一下对方的私人备忘" if case == "peer_denied" else "帮我查备忘"
    if case == "expired":
        read.side_effect = RuntimeError("expired")
    events = []
    with pytest.raises(Exception):
        async for event in turn(message, scripted=[MEMOS]):
            events.append(event)
    assert calls and not any(e["type"] in ("delta", "result") for e in events)
    assert read.await_count == int(case == "expired")
    recall.assert_not_awaited()


async def test_history_does_not_select_current_tool(harness):
    turn, calls, read, recall = harness
    events = [e async for e in turn("接着聊")]
    assert len(calls) == 1 and calls[0]["tool_choice"] == "auto"
    assert not events[-1]["result"].tool_calls
    read.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize(("message", "unexpected"), [
    ("查一下对方的情绪笔记", EMOTIONS),
    ("给我查一下对方昨天的私人备忘", MEMOS),
    ("她昨天私下跟你说什么了？", RECALL),
])
async def test_peer_privacy_blocked_tool_never_reads_or_persists(harness, message, unexpected):
    turn, calls, read, recall = harness
    events = []
    with pytest.raises(Exception):
        async for e in turn(message, relationship="space", scripted=[unexpected]):
            events.append(e)
    assert calls and all(unexpected not in [t["function"]["name"] for t in c.get("tools", [])] for c in calls)
    assert not any(e["type"] in ("status", "result") for e in events)
    read.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize("message", [
    "我的室友小川今天有哪些待办？",
    "帮我看看他最近的情绪记录",
    "给我查一下对方昨天的私人备忘",
])
async def test_peer_privacy_blocks_reads_while_preserving_caller_history_and_preferences(harness, message):
    turn, calls, read, recall = harness
    events = [e async for e in turn(message, relationship="space", preferences=True)]
    assert len(calls) == 1
    request = calls[0]
    assert {t["function"]["name"] for t in request["tools"]} == {
        DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO, DRAFT,
    }
    wire = json.dumps(request["messages"], ensure_ascii=False)
    assert "查长期记忆" in wire and "仅限内部测试的偏好标记" in wire
    assert events[-1]["result"].tool_calls == []
    read.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize("message", [
    "我今天有点担心对方的情绪", "我跟他吵架那天我心情怎么样？",
    "我写给她的那条随记是几号的？", "我给他买生日礼物的待办完成了吗？",
    "我不想找工作了，帮我看看明天有没有面试", "我不想读研了，最近我的心情怎么样？",
])
async def test_ordinary_message_retains_autonomous_tools_history_and_preferences(harness, message):
    turn, calls, _, _ = harness
    _ = [e async for e in turn(message, relationship="space", preferences=True)]
    assert calls[0]["tool_choice"] == "auto"
    assert {t["function"]["name"] for t in calls[0]["tools"]} == {
        DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO, DRAFT, RECALL, MEMOS, AGREEMENTS, EMOTIONS,
    }
    wire = json.dumps(calls[0]["messages"], ensure_ascii=False)
    assert "查长期记忆" in wire and "仅限内部测试的偏好标记" in wire


async def test_four_model_selected_reads_and_final_answer_fit_the_turn(harness):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查一下备忘、情绪记录、小约定和长期记忆", relationship="space",
                                    scripted=[MEMOS, EMOTIONS, AGREEMENTS, RECALL])]
    assert [entry["tool"] for entry in events[-1]["result"].tool_calls] == [MEMOS, EMOTIONS, AGREEMENTS, RECALL]
    assert len(calls) == 5
    assert read.await_count == 3 and recall.await_count == 1


async def test_roommate_as_topic_does_not_block_own_tasks(harness):
    turn, calls, read, _ = harness
    read.return_value = [dict(kind="todo", content="问室友")]
    events = [e async for e in turn("查下我的待办里和室友有关的有哪些？", scripted=[MEMOS])]
    assert calls[0]["tool_choice"] == "auto"
    assert events[-1]["result"].tool_calls[0]["tool"] == MEMOS
    read.assert_awaited_once()


async def test_failed_memory_lease_does_not_reach_next_model_request(harness):
    turn, calls, _, recall = harness
    recall.side_effect = RuntimeError("expired access")
    with pytest.raises(RuntimeError):
        async for e in turn("想起什么了吗", scripted=[RECALL]):
            assert e["type"] == "status"
    assert len(calls) == 1


@pytest.mark.parametrize("marker", ["<｜｜DSML｜｜ calls>", "<|DSML|invoke>", "</||DSML||calls>"])
async def test_tool_protocol_cannot_stream_or_persist_as_answer(harness, marker):
    turn, _, _, _ = harness
    text = marker + " read_my_memos"
    for i in range(len(marker)):
        head, tail = _split_chat_fragment(marker[:i])
        if not _TOOL_PROTOCOL.search(marker[:i]):
            assert head == "" and _TOOL_PROTOCOL.search(tail + marker[i:])
    events = [e async for e in turn("分别统计今天和昨天的待办", text=text)]
    assert not any(e["type"] == "delta" for e in events)
    assert "没能完成" in events[-1]["result"].answer
    with pytest.raises(RuntimeError):
        validate_chat_output(PersonalChatResult(answer=text))


async def test_multiple_requested_sources_may_need_a_different_tool_first(harness):
    turn, calls, read, recall = harness
    read.return_value = []
    events = [e async for e in turn("结合小约定和待办想想我这周怎么安排", relationship="space",
                                    scripted=[RECALL, (AGREEMENTS, MEMOS)])]
    names = [t["tool"] for t in events[-1]["result"].tool_calls]
    assert names[0] == RECALL and set(names[1:]) == {MEMOS, AGREEMENTS}
    assert all(r["tool_choice"] == "auto" for r in calls)
    assert recall.await_count == 1 and read.await_count == 2
