"""Exercise real openJiuwen schemas and responses without provider/database traffic."""

import ast
import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_context import TOOL_TOKENS, ToolBudget
from app.agents.chat_reads import AGREEMENTS, EMOTIONS, MEMOS
from app.agents.chat_search import record_page, record_query
from app.agents.personal_assistant import PersonalAssistantEngine
from app.config import Settings


@pytest.fixture
def model_turn(monkeypatch):
    settings = Settings(_env_file=None, llm_provider="DeepSeek", llm_model="deepseek-flash",
                        llm_api_base="https://fixture.invalid/v1", llm_api_key="synthetic")
    read = AsyncMock()
    engine = PersonalAssistantEngine(settings, SimpleNamespace(rpc_as_user=read), SimpleNamespace(vector_backend="test"))
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})

    async def run(message, tool_name, args, payload, *, resume=None, space="scope"):
        requests = []
        read.return_value = payload

        async def send(self, request):
            body = json.loads(request.content)
            requests.append(body)
            steps = args if isinstance(args, list) else [args]
            if len(requests) <= len(steps):
                assert body["tool_choice"] == "auto"
                fn = {"name": tool_name, "arguments": json.dumps(steps[len(requests) - 1])}
                delta = {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": fn}]}
            else:
                delta = {"content": "已核对本轮查询范围"}
            chunk = {"id": "test", "model": body["model"], "created": 10, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", **delta},
                                  "finish_reason": "tool_calls" if "tool_calls" in delta else "stop"}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        result = await engine.run_turn(
            user_id="actor", access_token="jwt", request_id="req", lease_token="lease",
            relationship_id=space, session_id=str(uuid4()), message=message, search_resume=resume,
            history=[{"role": "user", "content": "历史对话"}],
            confirmed_memories=[{"field": "tone", "content": "偏好标记"}],
        )
        return result, requests, read

    return run


def _wire(calls, tool):
    assert len(calls) == 2 and calls[1]["messages"][-1]["role"] == "tool"
    spec = next(t["function"] for t in calls[0]["tools"] if t["function"]["name"] == tool)
    assert {"q", "start_date", "end_date", "page", "mode", "limit"} <= spec["parameters"]["properties"].keys()
    wire = json.dumps(calls, ensure_ascii=False)
    assert all(secret not in wire for secret in ("原始标识", "越界内容"))
    return ast.literal_eval(calls[1]["messages"][-1]["content"])


async def test_model_filters_and_kind_filter_reach_search_cleanly(model_turn):
    answer, calls, read = await model_turn(
        "找2026年12月1日到2026年12月3日的“旅游”随记，第2页每页3条",
        MEMOS,
        dict(kind="memo", q="旅游", start_date="2026-12-01", end_date="2026-12-03", mode="list", page=2, limit=3),
        dict(mode="list", page=2, limit=3, has_more=True, rows=[
            dict(content="海边旅游", kind="memo", created_at="2026-11-30T16:00:00Z", id="原始标识", revision=2),
            dict(content="越界内容", kind="todo"),
        ]), space=None,
    )
    read.assert_awaited_once_with("jwt", "chat_search_sources", {
        "p_request": "req", "p_token": "lease", "p_tool": "personal_items", "p_limit": 3,
        "p_filters": dict(kind="memo", q="旅游", start_date="2026-12-01", end_date="2026-12-03", page=2),
    })
    page = _wire(calls, MEMOS)
    assert page["items"] == [dict(content="海边旅游", kind="memo", created_at="2026-12-01T00:00:00+08:00")]
    assert page["has_more"] and page["page"] == 2
    assert answer.tool_calls == [dict(tool=MEMOS, count=1)]


@pytest.mark.parametrize(("message", "tool", "filters", "unit"), [
    ("2026年11月有多少天疲倦？", EMOTIONS,
     dict(mode="days", mood="疲倦", start_date="2026-11-01", end_date="2026-11-30"), "天数"),
    ("2026年11月有多少天心情不好？", EMOTIONS,
     dict(mode="days", mood="distress", start_date="2026-11-01", end_date="2026-11-30"), "天数"),
    ("小约定2026年完成了多少个？", AGREEMENTS,
     dict(mode="count", status="done", start_date="2026-01-01", end_date="2026-12-31"), "条"),
    ("待办已逾期的有多少条？", MEMOS, dict(mode="count", status="overdue", kind="todo"), "条"),
])
async def test_statistics_send_exact_total_and_unit_but_no_rows(model_turn, message, tool, filters, unit):
    answer, calls, read = await model_turn(
        message, tool, dict(limit=3, **filters),
        dict(mode=filters["mode"], page=1, limit=3, has_more=False, rows=[], total=23),
    )
    assert read.await_args.args[2]["p_filters"] == filters
    output = _wire(calls, tool)
    assert output["total"] == 23 and unit in output["unit"]
    assert answer.tool_calls == [dict(tool=tool, count=0)]


async def test_continuation_uses_only_approved_prior_query(model_turn):
    filters = dict(page=5, kind="memo", q="海边", mode="list")
    resume = dict(tool=MEMOS, filters=filters, limit=2, has_more=True)
    answer, calls, read = await model_turn(
        "继续往前查，还有吗？", MEMOS, dict(kind="todo", page=1, mode="count", q="覆盖", limit=8),
        dict(mode="list", page=5, limit=2, has_more=False, rows=[dict(kind="memo", content="海边")]),
        resume=resume,
    )
    assert read.await_args.args[2]["p_filters"] == filters and read.await_args.args[2]["p_limit"] == 2
    output = _wire(calls, MEMOS)
    assert not output["has_more"] and output["page"] == 5
    assert answer.context_stats["history_turns_loaded"] == 0


@pytest.mark.parametrize(("name", "more", "question", "space", "expected"), [
    ("", False, "下一页", "r", "没有可以"),
    (MEMOS, False, "下一页", "r", "最后一页"),
    (MEMOS, True, "查一下对方的备忘", "r", "没有可以"),
    (EMOTIONS, True, "下一页", None, "没有可以"),
])
async def test_no_widening_when_resume_cannot_be_used(model_turn, name, more, question, space, expected):
    answer, calls, read = await model_turn(question, name or MEMOS, {}, None, space=space, resume=dict(
        tool=name, filters={"page": 2}, limit=8, has_more=more,
    ))
    assert expected in answer.answer and not calls and not answer.tool_calls
    read.assert_not_awaited()


async def test_invalid_model_date_returns_tool_error_without_broad_read(model_turn):
    result, calls, read = await model_turn(
        "2026年2月30日有几条情绪记录？", EMOTIONS,
        dict(start_date="2026-02-30", end_date="2026-02-30", mode="count"),
        [],
    )
    read.assert_not_awaited()
    assert not result.tool_calls and len(calls) == 2
    assert "error" in calls[1]["messages"][-1]["content"]


@pytest.mark.parametrize("filters", [
    dict(page=0), dict(page=10001), dict(page=2, mode="days"),
    dict(q="a" * 201), dict(kind="memo", status="done"), dict(status="open", date_field="completed"),
    dict(start_date="2026-03-05", end_date="2026-03-01"), dict(owner_id="another"),
])
def test_bad_filters_do_not_expand_scope(filters):
    with pytest.raises(ValueError):
        record_query(MEMOS, "想听听你的建议", date(2026, 11, 2), 8, filters, None, None)


def test_invalid_mood_label_is_rejected_and_canonical_mood_passes():
    with pytest.raises(ValueError, match="INVALID_SEARCH_FILTER"):
        record_query(EMOTIONS, "查心情", date(2026, 11, 2), 6, {"mood": "随口编的"}, None, None)
    q = record_query(EMOTIONS, "查心情", date(2026, 11, 2), 6, {"mood": "CPU烧了"}, None, None)
    assert q.filters == {"mood": "CPU烧了"}


@pytest.mark.parametrize("message, query", [
    ("帮我看看随记里的快递单号是多少？", "快递单号"),
    ("看看随记里订酒店预付了多少？", "酒店"),
])
def test_value_in_a_record_is_not_the_number_of_records(message, query):
    request = record_query(MEMOS, message, date.today(), 8, {"q": query}, None, None)
    assert request.filters == {"q": query}


def test_model_can_use_supported_filters_without_an_explicit_search_command():
    filters = dict(q="旅行", status="open", page=2, date_field="due", end_date="2026-12-31")
    query = record_query(MEMOS, "旅行要准备什么？", date(2026, 11, 2), 50, filters, None, None)
    assert query.limit == 15 and query.filters == {**filters, "kind": "todo"}


def test_statistic_must_not_include_body_or_lose_zero():
    query = record_query(EMOTIONS, "情绪一共有几条？", date(2026, 11, 2), 6, {"mode": "count"}, None, None)
    payload = dict(mode="count", page=1, limit=6, total=0, has_more=False, rows=[])
    assert record_page(EMOTIONS, query, payload)[1]["total"] == 0
    with pytest.raises(RuntimeError):
        record_page(EMOTIONS, query, {**payload, "rows": [{"content": "unexpected"}]})


def test_long_pages_keep_each_position_and_search_snippet_within_turn_budget():
    budget = ToolBudget()
    rows = [dict(content="字" * 1800 + "旅游" + str(i) + "后" * 90, kind="memo") for i in range(15)]
    for pending in (2, 1):
        page = budget.page("items", rows, {"has_more": True}, keyword="旅游", pending=pending)
        assert len(page["items"]) == 15 and page["truncated"] and page["has_more"]
        assert all("旅游" + str(i) in row["content"] for i, row in enumerate(page["items"]))
    assert 0 < budget.used <= TOOL_TOKENS


async def test_model_can_issue_separate_period_counts_with_beijing_calendar_anchor(model_turn, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 22, 20, tzinfo=tz)

    monkeypatch.setattr("app.agents.personal_assistant.datetime", Clock)
    days = ["2026-12-21", "2026-12-22"]
    result, calls, read = await model_turn(
        "分别统计今天和昨天创建的待办各有多少条？", MEMOS,
        [dict(kind="todo", start_date=d, end_date=d, mode="count", date_field="created") for d in days],
        dict(mode="count", page=1, limit=8, has_more=False, rows=[], total=2),
    )
    assert len(calls) == 3
    assert "本周是 2026-12-21 至 2026-12-27" in str(calls[0]["messages"])
    filters = [a.args[2]["p_filters"] for a in read.await_args_list]
    assert [(f["start_date"], f["end_date"]) for f in filters] == [(d, d) for d in days]
    assert len(result.tool_calls) == 2


async def test_empty_agreement_count_reports_only_the_result(model_turn):
    _, calls, _ = await model_turn(
        "这个空间的共同约定有几条？", AGREEMENTS, dict(limit=3, mode="count"),
        dict(mode="count", page=1, limit=3, has_more=False, rows=[], total=0),
    )
    output = _wire(calls, AGREEMENTS)
    assert output["total"] == 0
    assert "hint" not in output
