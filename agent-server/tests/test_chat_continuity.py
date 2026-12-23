"""Check the messages and actions of a follow-up, without a provider or database."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import DRAFT, MEMOS, plan_access
from app.agents.chat_search import FOLLOW_UP_RULES, SEARCH_RULES
from app.agents.personal_assistant import PersonalAssistantEngine, _system_prompt, validate_chat_output
from app.config import Settings


@pytest.fixture
def follow_up(monkeypatch):
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_model="deepseek-flash",
                        llm_api_base="https://fixture.invalid/v1", llm_api_key="synthetic")
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    read = AsyncMock()
    engine = PersonalAssistantEngine(settings, SimpleNamespace(rpc_as_user=read), SimpleNamespace(vector_backend="test"))
    thread_id = str(uuid4())

    async def run(history, message, answer, *, action=None, grant=None, retry=None, memories=None, check_defaults=True):
        calls = []

        async def respond(self, request):
            body = json.loads(request.content)
            calls.append(body)
            call = {1: action, 2: retry}.get(len(calls))
            if call:
                name, args = call
                fn = {"name": name, "arguments": json.dumps(args)}
                delta = {"tool_calls": [{"index": 0, "id": f"call_{len(calls)}", "type": "function", "function": fn}]}
            else:
                delta = {"content": answer}
            chunk = {"id": "test", "model": body["model"], "created": 10, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", **delta},
                                  "finish_reason": "tool_calls" if call else "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
        result = await engine.run_turn(
            user_id="owner", access_token="synthetic", request_id=str(uuid4()), lease_token=str(uuid4()),
            relationship_id="space", session_id=thread_id, message=message,
            history=history, confirmed_memories=memories or [], chat_memory_version=grant,
        )
        validate_chat_output(result)
        assert calls[0]["tool_choice"] == "auto"
        if not check_defaults:
            return result, calls
        assert {DRAFT, MEMOS} <= {t["function"]["name"] for t in calls[0]["tools"]}
        prompt = "\n".join(m["content"] for m in calls[0]["messages"] if m["role"] == "system")
        assert SEARCH_RULES.strip() in prompt
        assert (FOLLOW_UP_RULES in prompt) == bool(history)
        actual = [(m["role"], m["content"]) for m in calls[0]["messages"] if m["role"] != "system"]
        assert actual == [(m["role"], m["content"]) for m in history] + [("user", message)]
        return result, calls

    return run, read


async def test_todo_clarification_and_unrelated_edits_keep_the_models_reply(follow_up):
    run, _ = follow_up
    history = [{"role": "assistant", "content": "已添加待办「寄快递」。"}]
    reply = "你想修改哪一项？"
    for message in ("帮我修改待办", "把这句话改成英文", "修改心意卡"):
        result, calls = await run(history, message, reply)
        assert result.answer == reply and not result.todo_action
        tools = [t["function"]["name"] for t in calls[0]["tools"]]
        assert ("manage_todo" in tools) == ("待办" in message)


async def test_create_then_reschedule_uses_the_actual_open_item(follow_up):
    run, read = follow_up
    first = "周三送电脑去维修，帮我写个待办"
    prior, creation = await run([], first, "好的。", action=("manage_todo", {
        "operation": "create", "content": "送电脑去维修", "due_date": "2026-12-23",
    }))
    assert not prior.draft_actions and "已添加待办" in prior.answer
    assert prior.todo_action == {"op": "create", "content": "送电脑去维修", "due": "2026-12-23"}
    create_fields = next(t["function"]["parameters"]["properties"] for t in creation[0]["tools"]
                         if t["function"]["name"] == "manage_todo")
    assert create_fields["operation"]["enum"] == ["create"] and "ref" not in create_fields
    history = [{"role": "user", "content": first}, {"role": "assistant", "content": prior.answer}]
    read.return_value = [{"kind": "todo", "created_at": "2026-12-20T11:00:00+08:00",
                          "due_at": "2026-12-23", "content": "送电脑去维修", "completed_at": None}]
    result, calls = await run(history, "等一下，改成周五吧。", "已改好",
        action=(MEMOS, {}), retry=("manage_todo", {"operation": "update", "ref": 1,
                                                   "due_date": "2026-12-25"}))
    assert "todo_ref" in str(calls[1]["messages"][-1])
    update_fields = next(t["function"]["parameters"]["properties"] for t in calls[0]["tools"]
                         if t["function"]["name"] == "manage_todo")
    assert update_fields["operation"]["enum"] == ["update"] and "ref" in update_fields
    assert result.todo_action["target"]["text"] == "送电脑去维修"
    assert "2026-12-25" in result.answer and result.todo_action["content"] == "送电脑去维修"
    assert not result.draft_actions and not result.memory_action


@pytest.mark.parametrize("operation, ref", [("update", 5), ("create", 0)])
async def test_unavailable_target_cannot_turn_into_a_new_todo(follow_up, operation, ref):
    run, _ = follow_up
    result, _ = await run([], "把待办“取车”改到周五", "已改好",
        action=("manage_todo", {"operation": operation, "ref": ref, "content": "取车", "due_date": "2026-12-25"}))
    assert not result.todo_action and not result.draft_actions and "已改好" not in result.answer


async def test_older_details_can_be_checked_again_without_replaying_raw_results(follow_up):
    run, read = follow_up
    first = "我最近记下的两件事是什么？"
    rows = [
        {"kind": "memo", "content": text, "created_at": f"2026-04-{day:02d}T10:00:00+08:00"}
        for day, text in [(8, "换了新门牌"), (7, "修好了水龙头"), (6, "旧画册在走廊壁柜")]
    ]
    # A model may see more results than the user asked it to present.
    read.return_value = rows
    prior, wire = await run([], first, "换了新门牌，还修好了水龙头。", action=(MEMOS, {"limit": 10}))
    assert "走廊壁柜" in wire[1]["messages"][-1]["content"]
    history = [{"role": "user", "content": first}, {"role": "assistant", "content": prior.answer}]
    read.reset_mock()
    read.return_value = dict(rows=rows[2:], mode="list", page=2, has_more=False, limit=2)
    result, calls = await run(history, "还有更早的吗？", "之前写过旧画册在走廊壁柜。",
                              action=(MEMOS, {"limit": 2, "page": 2}))
    read.assert_awaited_once()
    assert read.await_args.args[2]["p_filters"] == {"page": 2}
    assert "走廊壁柜" not in str(calls[0]["messages"])
    assert "走廊壁柜" in calls[1]["messages"][-1]["content"]
    assert not result.draft_actions


def test_followup_guidance_does_not_expose_unavailable_tools():
    assert SEARCH_RULES.strip() not in _system_prompt(False, {DRAFT})
    assert "草案" not in _system_prompt(False, {MEMOS})


async def test_related_read_is_optional_and_stays_inside_the_leased_tool(follow_up):
    run, read = follow_up
    read.return_value = dict(
        rows=[{"id": "internal", "revision": 77, "kind": "memo", "content": "旅社安排在松林路"}],
        mode="list", limit=8, page=1, has_more=False,
    )
    result, wire = await run([], "住处当时在哪儿？", "在松林路。", action=(MEMOS, {"topic": "旅馆|旅社"}))
    credential, rpc, args = read.await_args.args
    assert credential == "synthetic" and rpc == "chat_related_items"
    assert args["p_request"] and args["p_token"] and args["p_terms"] == ["旅馆", "旅社"]
    assert "p_filters" not in args and args["p_tool"] == "personal_items"
    body = wire[1]["messages"][-1]["content"]
    assert "松林路" in body and "internal" not in body and "revision" not in body
    assert result.tool_calls == [{"tool": MEMOS, "count": 1}]


async def test_chat_memory_rejects_paraphrase_then_accepts_source_text(follow_up):
    run, read = follow_up
    original = "我吹了六年长笛。"
    result, wire = await run([], original, "已经记下。", grant=5,
                             action=("remember", {"quote": "我吹了6年长笛。"}),
                             retry=("remember", {"quote": original}))
    assert len(wire) == 3
    assert "accepted" in wire[1]["messages"][-1]["content"]
    assert result.memory_action == {"op": "remember", "quote": original, "grantVersion": 5}
    assert not result.tool_calls
    read.assert_not_awaited()


async def test_recent_origin_is_available_even_without_a_read(follow_up):
    run, read = follow_up
    first = "我有一副新耳机。"
    history = [{"role": "user", "content": first}, {"role": "assistant", "content": "太好了。"}]
    result, wire = await run(history, "我之前提过耳机吗？", "你提到过。")
    system = "".join(m["content"] for m in wire[0]["messages"] if m["role"] == "system")
    assert first not in system and wire[0]["messages"].count(history[0]) == 1
    assert not result.memory_action
    assert "remember" not in {t["function"]["name"] for t in wire[0]["tools"]}
    read.assert_not_awaited()


@pytest.mark.parametrize(("grant", "owner", "space", "message", "cue"), [
    (1, "owner", "space", "这回给阳台花架上什么漆比较好？", True),
    (None, "owner", "space", "这回给阳台花架上什么漆比较好？", False),
    (1, "other", "space", "这回给阳台花架上什么漆比较好？", False),
    (1, "owner", "elsewhere", "这回给阳台花架上什么漆比较好？", False),
    (1, "owner", "space", "你觉得晚饭吃点什么好？", False),
    (1, "owner", "space", "别参考私聊，但可以查个人记忆。阳台花架怎么刷？", False),
])
async def test_chat_topics_are_optional_non_content_hints(follow_up, grant, owner, space, message, cue):
    run, read = follow_up
    excerpt = "阳台花架我一直喜欢橄榄绿。"
    item = dict(field="chat", scope_type="personal", owner_id=owner, relationship_id=space,
                id=str(uuid4()), version=1, content=excerpt)
    _, calls = await run([], message, "还有其他要求吗？", grant=grant, memories=[item], check_defaults=False)
    assert calls[0]["tool_choice"] == "auto"
    wire = json.dumps(calls[0], ensure_ascii=False)
    assert ("当前话题可能有" in wire) == cue
    assert "橄榄绿" not in wire
    read.assert_not_awaited()


@pytest.mark.parametrize("grant", [None, 1])
async def test_routine_cue_does_not_require_a_tool(follow_up, grant):
    run, read = follow_up
    message = "我平时一到周末就睡懒觉。"
    expected = MemoryTurn.prepare(message, 1, plan_access(message), "u", "r", [], disabled=False).routine_hint()
    assert expected.strip()
    result, calls = await run([], message, "难得放松一下。", grant=grant)
    assert any(expected.strip() in m["content"] for m in calls[0]["messages"]) == bool(grant)
    assert len(calls) == 1 and result.memory_action is None
    read.assert_not_awaited()


@pytest.mark.parametrize(("answer", "same"), [
    ("好的，我已经帮你记下了。", False),
    ("书房用暖光，记住了！", False),
    ("你喜欢暖光，这个我记下了。", False),
    ("你之前说过“我记住了”，对吧？", True),
    ("她说“放心，已经记住了。”", True),
    ("上次提到过这件事。", True),
])
async def test_do_not_confirm_a_write_without_a_proposal(follow_up, answer, same):
    run, _ = follow_up
    result, _ = await run([], "书房我喜欢暖光。", answer, grant=1)
    assert (result.answer == answer) == same
    if not same:
        assert result.answer.strip() and "记住了" not in result.answer and "记下了" not in result.answer

@pytest.mark.parametrize("original,accepted", [
    ("我每年都带妈妈去海边。她喜欢住安静的客栈。", True),
    ("我每年都带妈妈去海边吗？", False),
    ("我还没决定去哪里。", False),
])
async def test_whole_user_statement_is_optional_and_still_validated(follow_up, original, accepted):
    run, _ = follow_up
    result, wire = await run([], original, "明白。", grant=5, action=("remember", {"whole": True}))
    assert wire[0]["tool_choice"] == "auto"
    assert bool(result.memory_action) is accepted
    if accepted:
        assert result.memory_action["quote"] == original


async def test_rejected_deletion_cannot_be_reported_as_complete(follow_up):
    run, _ = follow_up
    result, _ = await run([], "把之前记下的学校地址忘掉吧。", "学校地址已删除。", grant=5, check_defaults=False)
    assert not result.memory_action
    assert "没有删除" in result.answer and "学校地址" not in result.answer
