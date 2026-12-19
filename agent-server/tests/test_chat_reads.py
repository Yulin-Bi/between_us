"""Real SDK transport, synthetic streaming provider and leased read tools."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_reads import MEMOS, RECALL, plan_reads
from app.agents.personal_assistant import PersonalAssistantEngine
from app.config import Settings
from app.memory.dual_domain import RecalledMemory


@pytest.mark.parametrize(("text", "expected"), [
    ("请用查阅近期个人备忘的工具查一下我的最新备忘，修伞店说哪天去取伞？", [MEMOS]),
    ("请用回忆工具检索我的长期记忆，第一次学骑单车是跟谁学的？", [RECALL]),
    ("请从我的长期记忆里查一下小时候去过的灯塔叫什么？", [RECALL]),
    ("请重新查一次我的最新备忘，看看胸牌要戴什么颜色？", [MEMOS]),
    ("我刚写了几条备忘。帮我查查最近的备忘录", [MEMOS]),
    ("帮我从我的个人长期记忆中回忆一下，小时候最爱吃什么？", [RECALL]),
    ("帮我查一下待办和长期记忆", [MEMOS, RECALL]),
    ("查长期记忆，再看看备忘，再查记忆", [RECALL, MEMOS]),
    ("请查看备忘里的“今晚聚会”", [MEMOS]),
    ("帮我在个人长期记忆中找找关于上次出游的记录", [RECALL]),
    ("请把备忘和长期记忆都查一遍", [MEMOS, RECALL]),
    ("请用一下你的记忆工具看看我常买的茶", [RECALL]),
    ("告诉我长期记忆里有什么", [RECALL]),
    ("备忘里有什么？", [MEMOS]),
    ("帮我查一下备忘里有没有提到长期记忆，不用解释", [MEMOS]),
    ("帮我查一下最新备忘，如果有更新请告诉我", [MEMOS]),
    ("请检查我的记忆力", []),
    ("查对方的私人备忘", []),
    ("不用查，随便聊聊", []),
    ("提醒我明天查备忘", []),
    ("帮我记一条备忘", []),
    ("查备忘是怎么实现的？", []),
    ("把“请查备忘，检索长期记忆”翻译成英语", []),
    ("我刚查了备忘", []),
    ("我没让你查记录", []),
    ("我的记忆力很差", []),
    ("今天好累", []),
])
def test_explicit_only(text, expected):
    assert plan_reads(text)[0] == expected


@pytest.mark.parametrize(("text", "required", "blocked"), [
    ("不要查备忘，只检索我的长期记忆", [RECALL], [MEMOS]),
    ("只查备忘，不要检索长期记忆", [MEMOS], [RECALL]),
    ("请查备忘。算了，不用查了。", [], [MEMOS, RECALL]),
    ("不用查任何记录", [], [MEMOS, RECALL]),
    ("我没让你查备忘", [], [MEMOS]),
    ("不要调用任何工具", [], [MEMOS, RECALL]),
    ("只查备忘", [MEMOS], [RECALL]),
    ("只查备忘，不用回忆", [MEMOS], [RECALL]),
    ("不用解释，查备忘", [MEMOS], []),
])
def test_refusal_excludes_tools(text, required, blocked):
    jobs, excluded = plan_reads(text)
    assert jobs == required and set(blocked) <= excluded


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

    def turn(message, *, scripted=None, relationship=None):
        async def send(self, request):
            body = json.loads(request.content)
            calls.append(body)
            choice = body["tool_choice"]
            name = choice["function"]["name"] if isinstance(choice, dict) else None
            if scripted is not None:
                name = scripted
            if name:
                args = {"query": "第一次学车"} if name == RECALL else {}
                delta = {"tool_calls": [{"index": 0, "id": f"call_{len(calls)}", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(args)}}]}
            else:
                delta = {"content": "一段直接生成的答复" * 12}
            chunk = {"id": "test", "model": body["model"], "created": 100, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", **delta},
                                  "finish_reason": "tool_calls" if name else "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
        return engine.stream_turn(
            user_id="account", access_token="jwt", request_id="req", lease_token="lease",
            relationship_id=relationship, session_id=str(uuid4()), message=message,
            history=[{"role": "user", "content": "不用查了"}, {"role": "assistant", "content": "好"},
                     {"role": "user", "content": "查长期记忆"}, {"role": "assistant", "content": "不知道"}],
            confirmed_memories=[],
        )

    return turn, calls, bridge.rpc_as_user, memory.recall_for_chat


@pytest.mark.parametrize("relationship", [None, "space"])
async def test_two_reads_require_real_results_then_restore_auto(harness, relationship):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查备忘和长期记忆", relationship=relationship)]
    assert events[0]["type"] == "status"
    result = events[-1]["result"]
    assert [r["tool"] for r in result.tool_calls] == [MEMOS, RECALL]
    assert result.recalled_memories[0]["id"] == "mine"
    assert [c["tool_choice"] for c in calls] == [
        {"type": "function", "function": {"name": MEMOS}},
        {"type": "function", "function": {"name": RECALL}}, "auto",
    ]
    assert [c["messages"][-1]["role"] for c in calls] == ["user", "tool", "tool"]
    assert all(c["tools"] == calls[0]["tools"] for c in calls)
    read.assert_awaited_once_with("jwt", "chat_read_sources", {
        "p_request": "req", "p_token": "lease", "p_tool": "personal_items", "p_limit": 8,
    })
    recall.assert_awaited_once_with(query="第一次学车", user_id="account", relationship_id=relationship,
                                   confirmed_memories=[], top_k=10, chat_lease=("req", "lease"))


async def test_empty_is_a_completed_read(harness):
    turn, calls, read, recall = harness
    read.return_value = []
    events = [e async for e in turn("不查长期记忆，只查备忘")]
    assert events[-1]["result"].tool_calls == [{"tool": MEMOS, "count": 0}]
    assert len(calls) == 2 and calls[-1]["tool_choice"] == "auto"
    assert all(RECALL not in [t["function"]["name"] for t in c["tools"]] for c in calls)
    recall.assert_not_awaited()


@pytest.mark.parametrize("case", ["ignored", "wrong", "denied", "expired"])
async def test_cannot_deliver_missing_or_unauthorized_read(harness, case):
    turn, calls, read, recall = harness
    message = "不查备忘" if case == "denied" else "帮我查备忘"
    if case == "expired":
        read.side_effect = RuntimeError("expired")
    scripted = {"ignored": "", "wrong": RECALL, "denied": MEMOS}.get(case)
    events = []
    with pytest.raises(Exception):
        async for event in turn(message, scripted=scripted):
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
