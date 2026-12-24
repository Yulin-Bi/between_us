"""Check the messages and actions of a follow-up, without a provider or database."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_reads import DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, MEMOS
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

    async def run(history, message, answer, *, action=None, grant=None, retry=None, memories=None,
                  relationship_id="space", check_defaults=True):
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
            relationship_id=relationship_id, session_id=thread_id, message=message,
            history=history, confirmed_memories=memories or [], chat_memory_version=grant,
        )
        validate_chat_output(result)
        assert calls[0]["tool_choice"] == "auto"
        if not check_defaults:
            return result, calls
        expected_tools = {MEMOS, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO}
        if relationship_id is not None:
            expected_tools.add(DRAFT)
        assert expected_tools <= {t["function"]["name"] for t in calls[0]["tools"]}
        prompt = "\n".join(m["content"] for m in calls[0]["messages"] if m["role"] == "system")
        assert SEARCH_RULES.strip() in prompt
        assert (FOLLOW_UP_RULES in prompt) == bool(history)
        actual = [(m["role"], m["content"]) for m in calls[0]["messages"] if m["role"] != "system"]
        assert actual == [(m["role"], m["content"]) for m in history] + [("user", message)]
        return result, calls

    return run, read


async def test_clarification_and_ordinary_replies_keep_the_models_reply(follow_up):
    run, _ = follow_up
    history = [{"role": "assistant", "content": "已拟好待办草案「寄快递」。"}]
    reply = "你想修改哪一项？"
    for message in ("帮我修改待办", "把这句话改成英文", "修改心意卡"):
        result, _ = await run(history, message, reply)
        assert result.answer == reply and not result.draft_actions


@pytest.mark.parametrize("relationship_id", [None, "space"])
async def test_todo_create_and_update_draft_cards_work_across_solo_and_space_modes(follow_up, relationship_id):
    run, read = follow_up
    first = "周三送电脑去维修，帮我写个待办"
    prior, creation = await run(
        [], first, "帮你拟好了周三的待办草案，确认后才会加入列表。",
        relationship_id=relationship_id,
        action=(DRAFT_NEW_TODO, {"content": "送电脑去维修", "due_date": "2026-12-23"}),
    )
    assert prior.answer == "帮你拟好了周三的待办草案，确认后才会加入列表。"
    assert prior.draft_actions == [{
        "kind": "todo", "title": "送电脑去维修", "detail": "", "dueDate": "2026-12-23", "requires_confirmation": True,
    }]
    tool_names = {t["function"]["name"] for t in creation[0]["tools"]}
    assert {DRAFT_NEW_TODO, DRAFT_UPDATE_TODO} <= tool_names
    assert (DRAFT in tool_names) is (relationship_id is not None)

    read.return_value = {
        "mode": "list", "page": 1, "limit": 8, "has_more": False,
        "rows": [{
            "kind": "todo",
            "content": "送电脑去维修",
            "created_at": "2026-12-20T17:00:00+08:00",
            "due_at": "2026-12-23",
            "completed_at": None,
        }],
    }
    history = [{"role": "user", "content": first}, {"role": "assistant", "content": prior.answer}]
    revised, _ = await run(
        history, "等一下，改成周五吧。", "已拟好改为周五的修改草案，确认后原位更新。",
        relationship_id=relationship_id,
        action=(MEMOS, {"kind": "todo", "status": "open"}),
        retry=(DRAFT_UPDATE_TODO, {"ref": 1, "content": "送电脑去维修", "due_date": "2026-12-25"}),
    )
    assert revised.draft_actions == [{
        "kind": "todo_update",
        "title": "送电脑去维修",
        "detail": "",
        "dueDate": "2026-12-25",
        "previousTitle": "送电脑去维修",
        "previousDueDate": "2026-12-23",
        "previousCreatedAt": "2026-12-20T17:00:00+08:00",
        "requires_confirmation": True,
    }]
    assert not revised.memory_action


async def test_older_details_can_be_checked_again_without_replaying_raw_results(follow_up):
    run, read = follow_up
    first = "我最近记下的两件事是什么？"
    rows = [
        {"kind": "memo", "content": text, "created_at": f"2026-04-{day:02d}T10:00:00+08:00"}
        for day, text in [(8, "换了新门牌"), (7, "修好了水龙头"), (6, "旧画册在走廊壁柜")]
    ]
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
    result, wire = await run([], "住处当时在哪儿？", "在松林路。", action=(MEMOS, {"keywords": ["旅馆", "旅社"]}))
    credential, rpc, args = read.await_args.args
    assert credential == "synthetic" and rpc == "chat_related_items"
    assert args["p_request"] and args["p_token"] and args["p_terms"] == ["旅馆", "旅社"]
    assert "p_filters" not in args and args["p_tool"] == "personal_items"
    body = wire[1]["messages"][-1]["content"]
    assert "松林路" in body and "internal" not in body and "revision" not in body
    assert result.tool_calls == [{"tool": MEMOS, "count": 1}]


async def test_chat_memory_accepts_distilled_fact_from_short_reply(follow_up):
    run, read = follow_up
    history = [
        {"role": "user", "content": "最近学了个新乐器。"},
        {"role": "assistant", "content": "学了什么乐器呀？"},
    ]
    distilled = "我吹了六年长笛。"
    result, wire = await run(history, "长笛，吹了六年", "已经记下。", grant=5,
                             action=("remember", {"content": distilled}))
    assert len(wire) == 2
    assert "accepted" in wire[1]["messages"][-1]["content"]
    assert result.memory_action == {"op": "remember", "content": distilled, "grantVersion": 5}
    assert not result.tool_calls
    read.assert_not_awaited()


async def test_recent_origin_is_available_without_a_read_and_no_grant_hides_remember(follow_up):
    run, read = follow_up
    first = "我有一副新耳机。"
    history = [{"role": "user", "content": first}, {"role": "assistant", "content": "太好了。"}]
    result, wire = await run(history, "我之前提过耳机吗？", "你提到过。")
    system = "".join(m["content"] for m in wire[0]["messages"] if m["role"] == "system")
    assert first not in system and wire[0]["messages"].count(history[0]) == 1
    assert not result.memory_action
    assert "remember" not in {t["function"]["name"] for t in wire[0]["tools"]}
    read.assert_not_awaited()


async def test_distilled_user_statement_is_optional_and_respects_consent(follow_up):
    run, _ = follow_up
    original = "我每年都带妈妈去海边。她喜欢住安静的客栈。"
    summary = "我每年都会带妈妈去海边旅行。"
    result, wire = await run([], original, "明白。", grant=5, action=("remember", {"content": summary}))
    assert wire[0]["tool_choice"] == "auto"
    assert result.memory_action == {"op": "remember", "content": summary, "grantVersion": 5}

    refused, wire2 = await run([], "这次别保存，我平时喜欢喝乌龙茶。", "好的。", grant=5)
    assert not refused.memory_action
    assert "remember" not in {t["function"]["name"] for t in wire2[0]["tools"]}


async def test_ordinary_reply_without_forget_is_not_overwritten(follow_up):
    run, _ = follow_up
    result, _ = await run([], "把之前记下的学校地址忘掉吧。", "我先查一下记录再确认。", grant=5, check_defaults=False)
    assert not result.memory_action
    assert result.answer == "我先查一下记录再确认。"
