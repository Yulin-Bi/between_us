"""Real SDK transport, synthetic streaming provider and leased read tools."""

import ast
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_reads import AGREEMENTS, DRAFT, EMOTIONS, MEMOS, RECALL, plan_access, plan_reads
from app.agents.personal_assistant import (
    PersonalAssistantEngine, PersonalChatResult, _split_chat_fragment, _TOOL_PROTOCOL, validate_chat_output,
)
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory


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
        assert all(set(m) == {"content", "domain", "score", "updated_at"} for m in memories)
        system = wire[0]["content"]
        assert "更正" in system and "更新时间" in system and "相关度" in system
        result = events[-1]["result"]
        assert result.tool_calls == [{"tool": RECALL, "count": 3}]
        assert all("updated_at" not in m for m in result.recalled_memories)
        assert "updated_at" not in str(result.source_details)


@pytest.mark.parametrize("relationship", [None, "space"])
@pytest.mark.parametrize("order", [(MEMOS, RECALL), (RECALL, MEMOS)])
async def test_model_chooses_order_without_hiding_tools(harness, relationship, order):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查备忘和长期记忆", relationship=relationship, scripted=order)]
    assert events[0]["type"] == "status"
    result = events[-1]["result"]
    assert [r["tool"] for r in result.tool_calls] == list(order)
    assert result.recalled_memories[0]["id"] == "mine"
    assert [c["tool_choice"] for c in calls] == ["auto"] * 3
    assert [c["messages"][-1]["role"] for c in calls] == ["user", "tool", "tool"]
    expected = {MEMOS, RECALL, DRAFT} | ({EMOTIONS, AGREEMENTS} if relationship else set())
    assert all({t["function"]["name"] for t in c["tools"]} == expected for c in calls)
    read.assert_awaited_once_with("jwt", "chat_read_sources", {
        "p_request": "req", "p_token": "lease", "p_tool": "personal_items", "p_limit": 8,
    })
    recall.assert_awaited_once_with(query="第一次学车", user_id="account", relationship_id=relationship,
                                   confirmed_memories=[], top_k=10, chat_lease=("req", "lease"))


@pytest.mark.parametrize("batch", [(MEMOS, RECALL), (RECALL, MEMOS)])
async def test_model_can_batch_independent_reads_and_keep_both_results(harness, batch):
    turn, calls, read, recall = harness
    events = [e async for e in turn("只查备忘和长期记忆", scripted=[batch])]
    assert sorted(r["tool"] for r in events[-1]["result"].tool_calls) == sorted(batch)
    read.assert_awaited_once()
    recall.assert_awaited_once()
    assert recall.await_args.kwargs["query"] == "第一次学车"
    assert len(calls) == 2 and all(c['tool_choice'] == 'auto' for c in calls)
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
    events = [e async for e in turn("不查长期记忆，只查备忘", scripted=[MEMOS])]
    assert events[-1]["result"].tool_calls == [{"tool": MEMOS, "count": 0}]
    assert len(calls) == 2 and calls[-1]["tool_choice"] == "auto"
    assert all(RECALL not in [t["function"]["name"] for t in c["tools"]] for c in calls)
    recall.assert_not_awaited()


@pytest.mark.parametrize("case", ["denied", "expired"])
async def test_cannot_deliver_expired_or_unauthorized_read(harness, case):
    turn, calls, read, recall = harness
    message = "不查备忘" if case == "denied" else "帮我查备忘"
    if case == "expired":
        read.side_effect = RuntimeError("expired")
    scripted = [MEMOS]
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


@pytest.mark.parametrize(("message", "expected"), [
    ("仅查看最近的情绪记录", [EMOTIONS]),
    ("我只想看看我的心情记录", [EMOTIONS]),
    ("请只看小约定", [AGREEMENTS]),
    ("请查情绪记录和共同约定", [EMOTIONS, AGREEMENTS]),
    ("帮我查一下待办、最近的心情记录和小约定", [MEMOS, EMOTIONS, AGREEMENTS]),
    ("只查情绪，别查别的", [EMOTIONS]),
    ("只从备忘里找答案", [MEMOS]),
    ("你能不能查一下我的备忘", [MEMOS]),
    ("别查情绪，帮我查一下备忘", [MEMOS]),
    ("请不要参考之前的聊天，只看心情", [EMOTIONS]),
    ("不用查备忘和情绪，只看小约定", [AGREEMENTS]),
    ("只查看待办和备忘，不查情绪", [MEMOS]),
    ("查一下情绪，算了别看了，不要调用工具", []),
    ("查一下对方的情绪记录", []),
    ("把“只看小约定”翻译成英文", []),
    ("今天的情绪怎么样", []),
])
def test_read_restrictions_in_this_turn(message, expected):
    assert plan_reads(message)[0] == expected


@pytest.mark.parametrize("message", [
    "仅用本条消息", "请只根据本条信息回答", "只依据我刚才这一句话回答", "仅参考当前问题",
    "只按当前消息回答", "仅根据本次消息回答", "只用本轮消息", "仅根据本条消息翻译：查备忘",
])
def test_current_message_only_does_not_use_context_or_tools(message):
    access = plan_access(message)
    assert not access.include_history and not access.include_preferences and not access.required
    assert access.blocked == {MEMOS, RECALL, EMOTIONS, AGREEMENTS, DRAFT}


@pytest.mark.parametrize(("message", "selection", "table"), [
    ("这次只查情绪记录", EMOTIONS, "private_notes"),
    ("仅查看小约定", AGREEMENTS, "lightweight_agreements"),
    ("别查其他记录，只看小约定", AGREEMENTS, "lightweight_agreements"),
    ("不查待办，只读备忘", MEMOS, "personal_items_memo"),
    ("不看备忘，只看待办", MEMOS, "personal_items_todo"),
    ("只查备忘和待办", MEMOS, "personal_items"),
    ("不要从待办里找，只查备忘", MEMOS, "personal_items_memo"),
    ("别拿长期记忆当参考，只查小约定", AGREEMENTS, "lightweight_agreements"),
])
async def test_only_registered_scope_is_read_and_seed_context_is_removed(harness, message, selection, table):
    turn, calls, read, recall = harness
    if table.startswith("personal_items"):
        read.return_value = [{"kind": "memo", "content": "备忘标记"}, {"kind": "todo", "content": "待办标记"}]
    events = [e async for e in turn(message, relationship="space", preferences=True, scripted=[selection])]
    assert len(calls) == 2
    assert calls[0]["tool_choice"] == "auto"
    assert calls[1]["tool_choice"] == "auto"
    assert all([t["function"]["name"] for t in c["tools"]] == [selection] for c in calls)
    assert read.await_count == 1 and read.await_args.args[2]["p_tool"] == table
    result = events[-1]["result"]
    assert result.context_stats["history_turns_loaded"] == 0
    assert result.tool_calls == [{"tool": selection, "count": 2 if table == "personal_items" else 1}]
    wire = json.dumps(calls, ensure_ascii=False)
    assert "查长期记忆" not in wire and "仅限内部测试的偏好标记" not in wire
    if table.endswith(("_memo", "_todo")):
        assert ("备忘标记" in wire) == table.endswith("_memo")
        assert ("待办标记" in wire) == table.endswith("_todo")
    recall.assert_not_awaited()


@pytest.mark.parametrize(("message", "unexpected"), [
    ("不要查备忘和情绪记录", EMOTIONS),
    ("只查情绪", MEMOS),
    ("请只看小约定", RECALL),
    ("不要调用任何工具", DRAFT),
    ("不要从长期记忆里找答案", RECALL),
    ("别在我的备忘里找答案", MEMOS),
    ("别拿我的长期记忆当参考", RECALL),
    ("仅参考当前消息", MEMOS),
    ("查一下对方的情绪笔记", EMOTIONS),
])
async def test_forbidden_provider_choice_never_reads_or_persists(harness, message, unexpected):
    turn, calls, read, recall = harness
    events = []
    with pytest.raises(Exception):
        async for e in turn(message, relationship="space", scripted=[unexpected]):
            events.append(e)
    assert calls and all(unexpected not in [t["function"]["name"] for t in c.get("tools", [])] for c in calls)
    assert not any(e["type"] in ("status", "result") for e in events)
    read.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize(("message", "history", "draft"), [
    ("请只根据本条消息回答，不要参考历史", False, False),
    ("不要调用任何工具", True, False),
    ("这次不能调用你的工具", True, False),
    ("只根据当前对话回答", True, False),
    ("只根据你和我的聊天回答，刚才说了什么？", True, False),
    ("我的室友小川今天有哪些待办？", False, True),
    ("不用查任何记录，继续聊", True, True),
    ("我不希望你查我的记录", True, True),
    ("帮我看看他最近的情绪记录", False, True),
    ("给我查一下对方昨天的私人备忘", False, True),
])
async def test_no_reads_has_separate_history_and_draft_boundaries(harness, message, history, draft):
    turn, calls, read, recall = harness
    events = [e async for e in turn(message, relationship="space", preferences=True)]
    assert len(calls) == 1
    request = calls[0]
    if draft:
        assert [t["function"]["name"] for t in request["tools"]] == [DRAFT]
    else:
        assert "tools" not in request and "tool_choice" not in request
    wire = json.dumps(request["messages"], ensure_ascii=False)
    assert ("查长期记忆" in wire) == history and "仅限内部测试的偏好标记" not in wire
    assert events[-1]["result"].tool_calls == []
    read.assert_not_awaited()
    recall.assert_not_awaited()


@pytest.mark.parametrize("message", ["请勿查我的备忘", "不想让你查我的备忘", "不同意你擅自查看备忘"])
def test_indirect_refusals_cover_memos_and_recall(message):
    required, blocked = plan_reads(message)
    assert not required and {MEMOS, RECALL} <= blocked


@pytest.mark.parametrize("message", ["最近压力挺大", "我今天有点担心对方的情绪"])
async def test_ordinary_message_retains_autonomous_tools_history_and_preferences(harness, message):
    turn, calls, _, _ = harness
    _ = [e async for e in turn(message, relationship="space", preferences=True)]
    assert calls[0]["tool_choice"] == "auto"
    assert {t["function"]["name"] for t in calls[0]["tools"]} == {DRAFT, RECALL, MEMOS, AGREEMENTS, EMOTIONS}
    wire = json.dumps(calls[0]["messages"], ensure_ascii=False)
    assert "查长期记忆" in wire and "仅限内部测试的偏好标记" in wire


async def test_four_model_selected_reads_and_final_answer_fit_the_turn(harness):
    turn, calls, read, recall = harness
    events = [e async for e in turn("帮我查一下备忘、情绪记录、小约定和长期记忆", relationship="space",
                                    scripted=[MEMOS, EMOTIONS, AGREEMENTS, RECALL])]
    assert [entry["tool"] for entry in events[-1]["result"].tool_calls] == [MEMOS, EMOTIONS, AGREEMENTS, RECALL]
    assert len(calls) == 5 and "tool_choice" not in calls[-1] and "tools" not in calls[-1]
    assert read.await_count == 3 and recall.await_count == 1


@pytest.mark.parametrize("message,required,scope", [
    ("先别用我的画像和过往聊天，看看我最近的待办。", (MEMOS,), None),
    ("查查我对象的待办。", (), None),
    ("我的另一半最近写了几条随记？", (), None),
    ("只查个人长期记忆，周末搬家怎么安排？", (RECALL,), "personal"),
    ("只查共同记忆，周末搬家怎么安排？", (RECALL,), "shared"),
    ("不要看个人记忆，查共同记忆。", (RECALL,), "shared"),
    ("别看随记，查一下我的待办。", (MEMOS,), None),
])
def test_turn_context_projection(message,required,scope):
    policy = plan_access(message)
    assert policy.required == required and policy.memory_scope == scope
    flags = policy.context_flags()
    assert not flags["history"] and not flags["profile"]
    assert flags["shared"] == (scope == "shared") and flags["personal"] == (scope == "personal")
    if "随记" in message and required:
        assert policy.item_kind == "todo"


def test_exclusive_thread_and_noninstruction():
    flags = plan_access("请只看本轮聊天内容").context_flags()
    assert flags == dict(history=True, profile=False, shared=False, personal=False)
    assert all(plan_access("请把“别用我的画像和聊天”翻译成英语。").context_flags().values())


async def test_roommate_as_topic_does_not_block_own_tasks(harness):
    turn, calls, read, _ = harness
    read.return_value = dict(mode="list", page=1, limit=8, has_more=False, rows=[dict(kind="todo", content="问室友")])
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
    read.return_value = dict(mode="list", page=1, limit=8, has_more=False, rows=[])
    events = [e async for e in turn("结合小约定和待办想想我这周怎么安排", relationship="space",
                                    scripted=[RECALL, (AGREEMENTS, MEMOS)])]
    names = [t["tool"] for t in events[-1]["result"].tool_calls]
    assert names[0] == RECALL and set(names[1:]) == {MEMOS, AGREEMENTS}
    assert all(r["tool_choice"] == "auto" for r in calls)
    assert recall.await_count == 1 and read.await_count == 2
