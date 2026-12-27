"""Regression & completion tests for P1-A:
1. Multi-memory batching in one turn (up to 3 independent ops, dedup, backwards-compatible pending).
2. New draft tools: draft_new_memo & draft_complete_todo (open + done todos, guards, solo/companion + couple).
3. read_my_memos(keywords=...) SQL pushdown (p_status/p_date_field/p_start/p_end) + graceful fallback + 1-char CJK.
4. Forget-intent opt-out of near-duplicate dedup (packing, dual_domain, personal_assistant).
5. extract_content_time_windows multi-match & reference_time anchoring (query_parser, dual_domain).
6. Optional style_playbook injection in solo/companion Mango chat (max 4 rules, <=80 chars, zero IDs, solo-only).
"""

from __future__ import annotations

import ast
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_memory import MAX_MEMORY_ACTIONS_PER_TURN, MemoryTurn
from app.agents.chat_reads import DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, MEMOS, RECALL, plan_access
from app.agents.chat_search import record_query, related_rpc_args
from app.agents.chat_todo_drafts import (
    DRAFT_COMPLETE_TODO,
    DRAFT_NEW_MEMO,
    MAX_MEMO_LEN,
    TodoDraftTracker,
)
from app.agents.personal_assistant import (
    PersonalAssistantEngine,
    _format_style_playbook,
    validate_chat_output,
)
from app.auth import SupabaseRpcError
from app.config import Settings
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory
from app.memory.packing import deduplicate_near_duplicates
from app.memory.query_parser import (
    BEIJING_TZ,
    content_matches_time_window,
    extract_content_time_windows,
    parse_chinese_time_window,
)


def _chat_row(mem_id: str, content: str, *, version: int = 2, field: str = "chat", relationship_id: str | None = "space"):
    return {
        "id": mem_id,
        "version": version,
        "owner_id": "actor",
        "relationship_id": relationship_id,
        "field": field,
        "scope_type": "personal",
        "content": content,
    }


def _make_scripted_engine(monkeypatch, *, rpc_side_effect=None, recall_side_effect=None):
    settings = Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="synthetic",
    )
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    read = AsyncMock(side_effect=rpc_side_effect) if rpc_side_effect is not None else AsyncMock(return_value=[])
    recall = (
        AsyncMock(side_effect=recall_side_effect)
        if recall_side_effect is not None
        else AsyncMock(return_value=[])
    )
    engine = PersonalAssistantEngine(
        settings,
        SimpleNamespace(rpc_as_user=read, rpc_as_admin=AsyncMock(return_value=[])),
        SimpleNamespace(vector_backend="test", recall_for_chat=recall),
    )

    async def run(
        message: str,
        script: list,
        *,
        memories: list[dict] | None = None,
        grant: int | None = None,
        relationship_id: str | None = "space",
        is_companion: bool = False,
        style_playbook: list[dict] | None = None,
    ):
        requests: list[dict] = []

        async def send(self, request):
            body = json.loads(request.content)
            step = len(requests)
            requests.append(body)
            item = script[step] if step < len(script) else "好的，已处理。"
            if isinstance(item, str):
                delta = {"content": item}
                finish = "stop"
            else:
                delta = {
                    "tool_calls": [
                        {
                            "index": i,
                            "id": f"call_{step}_{i}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                        }
                        for i, (name, args) in enumerate(item)
                    ]
                }
                finish = "tool_calls"
            chunk = {
                "id": "fixture",
                "model": body["model"],
                "created": 100,
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": finish}],
            }
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
            )

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        result = await engine.run_turn(
            user_id="actor",
            access_token="jwt",
            request_id="req",
            lease_token="lease",
            relationship_id=relationship_id,
            session_id=str(uuid4()),
            message=message,
            history=[],
            confirmed_memories=memories or [],
            chat_memory_version=grant,
            is_companion=is_companion,
            style_playbook=style_playbook,
        )
        validate_chat_output(result)
        return result, requests

    return run, read, recall


# ---------------------------------------------------------------------------
# 1. Multi-memory batching in one turn
# ---------------------------------------------------------------------------


def test_memory_turn_allows_up_to_3_independent_ops_and_deduplicates():
    rows = [
        _chat_row("c1", "我平时喜欢喝美式"),
        _chat_row("c2", "我每周二晚上打羽毛球"),
        _chat_row("c3", "我喜欢吃重辣火锅"),
    ]
    msg = "把喝美式忘掉，改成我喜欢喝乌龙茶，另外这周我在准备答辩。"
    turn = MemoryTurn.prepare(msg, 4, plan_access(msg), "actor", "space", rows)
    for mid in ("c1", "c2", "c3"):
        turn.expose(mid)

    # 1st op: forget ref 1 -> single dict on .pending (legacy compatibility)
    assert turn.propose("forget_memory", ref=1)["accepted"] is True
    assert turn.pending == {"op": "forget", "target": "c1", "version": 2, "grantVersion": 4}

    # Same ref cannot be forgotten or updated again in the same turn
    assert turn.propose("forget_memory", ref=1)["accepted"] is False
    assert turn.propose("forget_memory", refs=[1, 2])["accepted"] is False
    assert turn.propose("update_memory", "我改喝拿铁了", ref=1)["accepted"] is False

    # 2nd op: remember long_term -> list[dict] of length 2 on .pending
    assert turn.propose("remember", "我平时喜欢喝乌龙茶", horizon="long_term")["accepted"] is True
    assert isinstance(turn.pending, list) and len(turn.pending) == 2

    # Duplicate remember content (even with different horizon / spacing) is rejected
    assert turn.propose("remember", "  我平时喜欢喝乌龙茶  ", horizon="recent")["accepted"] is False

    # 3rd op: remember recent -> list[dict] of length 3
    assert turn.propose("remember", "我这周在准备答辩", horizon="recent")["accepted"] is True
    assert len(turn.pending_actions) == MAX_MEMORY_ACTIONS_PER_TURN == 3
    assert turn.pending == [
        {"op": "forget", "target": "c1", "version": 2, "grantVersion": 4},
        {"op": "remember", "grantVersion": 4, "content": "我平时喜欢喝乌龙茶"},
        {"op": "remember", "grantVersion": 4, "content": "我这周在准备答辩", "horizon": "recent"},
    ]

    # 4th op is rejected at the per-turn cap
    assert turn.propose("update_memory", "我每周三晚上打羽毛球", ref=2)["accepted"] is False
    assert len(turn.pending_actions) == 3


def test_memory_turn_prevents_double_update_and_credential_in_second_op():
    rows = [_chat_row("c1", "我平时去公园散步")]
    turn = MemoryTurn.prepare("更新记忆并保存另一个习惯", 3, plan_access("更新记忆"), "actor", "space", rows)
    turn.expose("c1")
    assert turn.propose("update_memory", "我改为周末去爬山", ref=1)["accepted"] is True
    # Same ref cannot be updated twice or forgotten after update
    assert turn.propose("update_memory", "我改为去游泳", ref=1)["accepted"] is False
    assert turn.propose("forget_memory", ref=1)["accepted"] is False
    # Credential-bearing 2nd op is rejected cleanly while preserving the 1st valid op
    assert turn.propose("remember", "我的测试密钥是 sk-1234567890abcdef12345678")["accepted"] is False
    assert turn.credential_rule_ids
    assert turn.pending == {
        "op": "update",
        "grantVersion": 3,
        "content": "我改为周末去爬山",
        "target": "c1",
        "version": 2,
    }


@pytest.mark.asyncio
async def test_engine_emits_list_memory_action_for_multi_op_turn(monkeypatch):
    rows = [_chat_row("c1", "我平时喝美式咖啡")]

    async def fake_recall(**_kwargs):
        return [
            RecalledMemory(
                mem_id="c1",
                domain="personal_inferred",
                content="我平时喝美式咖啡",
                score=0.92,
                memory_type="chat",
                field_name="chat",
                can_draft=True,
                ledger_version=2,
                owner_id="actor",
                relationship_id="space",
                scope_type="personal",
            )
        ]

    run, _, _ = _make_scripted_engine(monkeypatch, recall_side_effect=fake_recall)
    result, _ = await run(
        "忘掉喝美式，记住我改喝乌龙茶，另外这周在准备出差。",
        [
            [(RECALL, {"query": "美式咖啡"})],
            [
                ("forget_memory", {"ref": 1}),
                ("remember", {"content": "我改喝乌龙茶了", "horizon": "long_term"}),
                ("remember", {"content": "我这周在准备出差", "horizon": "recent"}),
            ],
            "好啦，已经帮你停用旧记忆，并记下新习惯和近期安排。",
        ],
        memories=rows,
        grant=6,
    )
    assert result.memory_action == [
        {"op": "forget", "target": "c1", "version": 2, "grantVersion": 6},
        {"op": "remember", "grantVersion": 6, "content": "我改喝乌龙茶了"},
        {"op": "remember", "grantVersion": 6, "content": "我这周在准备出差", "horizon": "recent"},
    ]


# ---------------------------------------------------------------------------
# 2. New draft tools: draft_new_memo & draft_complete_todo
# ---------------------------------------------------------------------------


def test_todo_draft_tracker_memo_and_complete_todo_unit():
    tracker = TodoDraftTracker()

    # Memo draft: clean multi-line preview & full detail, zero UUIDs
    memo = tracker.build_memo("周末去花市\n买一束洋桔梗和尤加利叶")
    assert memo == {
        "kind": "memo",
        "title": "周末去花市",
        "detail": "周末去花市\n买一束洋桔梗和尤加利叶",
        "requires_confirmation": True,
    }
    # Long single-line memo gets clean truncated title preview
    long_body = "今" * 80
    long_memo = tracker.build_memo(long_body)
    assert len(long_memo["title"]) <= 40 and long_memo["title"].endswith("…")
    assert long_memo["detail"] == long_body

    # Rejects empty, oversized (>500), UUID, API key, ID card
    for bad in (
        "",
        "   ",
        "字" * (MAX_MEMO_LEN + 1),
        "编号 550e8400-e29b-41d4-a716-446655440000",
        "密钥 sk-1234567890abcdef12345678",
        "身份证 11010519491231002X",
    ):
        with pytest.raises(ValueError):
            tracker.build_memo(bad)

    # Complete & reopen todo: attach_refs tags BOTH open & done todos, strips id from model rows
    open_id = "11111111-2222-3333-4444-555555555551"
    done_id = "11111111-2222-3333-4444-555555555552"
    rows = [
        {"kind": "memo", "content": "一条随记", "created_at": "2026-12-20T10:00:00+08:00"},
        {"id": open_id, "kind": "todo", "content": "买咖啡豆", "created_at": "2026-12-20T11:00:00+08:00", "due_at": "2026-12-28", "completed_at": None},
        {"id": done_id, "kind": "todo", "content": "取快递", "created_at": "2026-12-19T09:00:00+08:00", "due_at": None, "completed_at": "2026-12-20T12:00:00+08:00"},
    ]
    tagged = tracker.attach_refs(rows)
    assert "todo_ref" not in tagged[0]
    assert tagged[1]["todo_ref"] == 1 and "id" not in tagged[1]
    assert tagged[2]["todo_ref"] == 2 and "id" not in tagged[2]
    tracker.mark_exposed(tagged)

    # Open todo -> complete (done=True)
    comp_draft, _ = tracker.build_complete(1, done=True)
    assert comp_draft["kind"] == "todo_complete"
    assert comp_draft["title"] == "买咖啡豆"
    assert comp_draft["detail"] == "买咖啡豆"
    assert comp_draft["targetId"] == open_id
    assert comp_draft["done"] is True
    assert comp_draft["requires_confirmation"] is True

    # Done todo -> reopen (done=False)
    reopen_draft, _ = tracker.build_complete(2, done=False)
    assert reopen_draft["kind"] == "todo_complete"
    assert reopen_draft["title"] == "取快递"
    assert reopen_draft["detail"] == "取快递"
    assert reopen_draft["targetId"] == done_id
    assert reopen_draft["done"] is False
    assert reopen_draft["requires_confirmation"] is True

    # Rejects no-ops, bools, unexposed refs, non-bool done
    with pytest.raises(ValueError):
        tracker.build_complete(1, done=False)
    with pytest.raises(ValueError):
        tracker.build_complete(2, done=True)
    with pytest.raises(ValueError):
        tracker.build_complete(True, done=True)
    with pytest.raises(ValueError):
        tracker.build_complete(99, done=True)
    with pytest.raises(ValueError):
        tracker.build_complete(1, done="yes")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("relationship_id", "is_companion"),
    [("couple-space", False), ("solo-companion", True)],
)
async def test_engine_draft_new_memo_and_complete_todo_in_couple_and_companion_spaces(
    monkeypatch, relationship_id: str, is_companion: bool,
):
    open_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeee1"
    done_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeee2"

    async def rpc(_tok, fn, args):
        return {
            "mode": "list",
            "page": 1,
            "limit": args["p_limit"],
            "has_more": False,
            "rows": [
                {
                    "id": open_uuid,
                    "kind": "todo",
                    "content": "下午去洗牙",
                    "created_at": "2026-12-20T17:00:00+08:00",
                    "due_at": "2026-12-29",
                    "completed_at": None,
                },
                {
                    "id": done_uuid,
                    "kind": "todo",
                    "content": "给绿植浇水",
                    "created_at": "2026-12-19T10:00:00+08:00",
                    "due_at": None,
                    "completed_at": "2026-12-20T09:00:00+08:00",
                },
            ],
        }

    run, _, _ = _make_scripted_engine(monkeypatch, rpc_side_effect=rpc)
    result, requests = await run(
        "把洗牙标为已完成，重新打开绿植浇水，再帮我记一条随记（这件事别告诉对方，下周体检带医保卡）。",
        [
            [(MEMOS, {"kind": "todo"})],
            [
                (DRAFT_COMPLETE_TODO, {"todo_ref": 1, "done": True}),
                (DRAFT_COMPLETE_TODO, {"todo_ref": 2, "done": False}),
                (DRAFT_NEW_MEMO, {"content": "下周体检记得带医保卡和空腹抽血单"}),
                # Credential-bearing memo draft must be rejected cleanly
                (DRAFT_NEW_MEMO, {"content": "测试密钥 sk-1234567890abcdef12345678"}),
            ],
            "已帮你起草好待办状态变更和随记草案，确认后才会生效；敏感凭据已拦截未保存。",
        ],
        relationship_id=relationship_id,
        is_companion=is_companion,
    )
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in requests[0]["tools"]}
    assert DRAFT_NEW_MEMO in tools and DRAFT_COMPLETE_TODO in tools
    assert tools[DRAFT_NEW_MEMO]["required"] == ["content"]
    assert tools[DRAFT_NEW_MEMO]["properties"]["content"]["maxLength"] == 500
    assert tools[DRAFT_COMPLETE_TODO]["required"] == ["todo_ref"]
    assert tools[DRAFT_COMPLETE_TODO]["properties"]["done"]["default"] is True
    assert (DRAFT in tools) is (not is_companion)

    # Internal UUIDs must NEVER appear in any message sent to the LLM!
    wire = json.dumps(requests, ensure_ascii=False)
    assert open_uuid not in wire and done_uuid not in wire

    # Draft cards emitted cleanly (3 valid drafts; credential memo rejected and audited)
    assert len(result.draft_actions) == 3
    by_kind = [d["kind"] for d in result.draft_actions]
    assert by_kind == ["todo_complete", "todo_complete", "memo"]
    assert result.draft_actions[0]["targetId"] == open_uuid and result.draft_actions[0]["done"] is True
    assert result.draft_actions[1]["targetId"] == done_uuid and result.draft_actions[1]["done"] is False
    assert result.draft_actions[2]["detail"] == "下周体检记得带医保卡和空腹抽血单"
    assert result.credential_rule_ids


# ---------------------------------------------------------------------------
# 3. read_my_memos(keywords=...) SQL pushdown & 1-char CJK keyword support
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("char", ["猫", "狗", "茶", "药", "车"])
def test_single_cjk_keywords_stay_indexable_in_related_query(char: str):
    q_single = record_query(MEMOS, "查一下", date(2026, 7, 6), 12, {"keywords": [char]}, None, None)
    assert q_single.related == (char,)
    q_multi = record_query(MEMOS, "查一下", date(2026, 7, 6), 12, {"keywords": [char, "医院"]}, None, None)
    assert q_multi.related == (char, "医院")


def test_related_rpc_args_includes_pushdown_filters_only_when_present():
    q_plain = record_query(MEMOS, "查", date(2026, 7, 6), 10, {"keywords": ["猫", "狗"]}, None, None)
    assert related_rpc_args("req", "lease", q_plain) == {
        "p_request": "req",
        "p_token": "lease",
        "p_tool": "personal_items",
        "p_limit": 10,
        "p_terms": ["猫", "狗"],
    }
    q_filtered = record_query(
        MEMOS,
        "查",
        date(2026, 7, 6),
        10,
        {
            "keywords": ["猫", "药"],
            "status": "open",
            "date_field": "due",
            "start_date": "2026-07-01",
            "end_date": "2026-07-31",
        },
        None,
        None,
    )
    assert related_rpc_args("req", "lease", q_filtered) == {
        "p_request": "req",
        "p_token": "lease",
        "p_tool": "personal_items_todo",
        "p_limit": 10,
        "p_terms": ["猫", "药"],
        "p_status": "open",
        "p_date_field": "due",
        "p_start": "2026-07-01T00:00:00+08:00",
        "p_end": "2026-08-01T00:00:00+08:00",
    }
    # Date-only filter still emits p_status="all" so the 9-arg PostgreSQL overload resolves unambiguously
    q_date_only = record_query(
        MEMOS,
        "查",
        date(2026, 7, 6),
        10,
        {"keywords": ["猫", "狗"], "start_date": "2026-07-01", "end_date": "2026-07-05"},
        None,
        None,
    )
    assert related_rpc_args("req", "lease", q_date_only) == {
        "p_request": "req",
        "p_token": "lease",
        "p_tool": "personal_items",
        "p_limit": 10,
        "p_terms": ["猫", "狗"],
        "p_status": "all",
        "p_start": "2026-07-01T00:00:00+08:00",
        "p_end": "2026-07-06T00:00:00+08:00",
    }


@pytest.mark.asyncio
async def test_engine_related_items_sql_pushdown_and_legacy_fallback(monkeypatch):
    seen_calls: list[tuple[str, dict]] = []

    async def rpc_fallback(_tok, fn, args):
        seen_calls.append((fn, dict(args)))
        if fn == "chat_related_items" and "p_status" in args:
            raise SupabaseRpcError("PGRST202", "Could not find the function public.chat_related_items", 404)
        return {
            "mode": "list",
            "page": 1,
            "limit": args["p_limit"],
            "has_more": False,
            "rows": [
                {"kind": "todo", "content": "给猫买驱虫药", "created_at": "2026-07-05T10:00:00+08:00", "due_at": "2026-07-10", "completed_at": None},
                {"kind": "todo", "content": "已完成的猫粮待办", "created_at": "2026-07-05T10:00:00+08:00", "due_at": "2026-07-10", "completed_at": "2026-07-06T08:00:00+08:00"},
                {"kind": "todo", "content": "八月再给猫买药", "created_at": "2026-07-05T10:00:00+08:00", "due_at": "2026-08-15", "completed_at": None},
            ],
        }

    run, _, _ = _make_scripted_engine(monkeypatch, rpc_side_effect=rpc_fallback)
    result, requests = await run(
        "看看七月截止的和猫、药有关的未完成待办",
        [
            [
                (
                    MEMOS,
                    {
                        "keywords": ["猫", "药"],
                        "status": "open",
                        "date_field": "due",
                        "start_date": "2026-07-01",
                        "end_date": "2026-07-31",
                    },
                )
            ],
            "七月截止且未完成的相关待办只有一条：给猫买驱虫药。",
        ],
    )
    # Schema allows minLength=1 on keywords
    memos_schema = next(t["function"]["parameters"] for t in requests[0]["tools"] if t["function"]["name"] == MEMOS)
    assert memos_schema["properties"]["keywords"]["items"]["minLength"] == 1

    # First call tried SQL pushdown; second call fell back cleanly and post-filtered to the 1 matching row
    assert len(seen_calls) == 2
    assert seen_calls[0][1]["p_status"] == "open"
    assert seen_calls[0][1]["p_date_field"] == "due"
    assert seen_calls[0][1]["p_start"] == "2026-07-01T00:00:00+08:00"
    assert seen_calls[0][1]["p_end"] == "2026-08-01T00:00:00+08:00"
    assert seen_calls[0][1]["p_terms"] == ["猫", "药"]
    assert "p_status" not in seen_calls[1][1]
    assert result.tool_calls == [{"tool": MEMOS, "count": 1}]
    payload_to_model = ast.literal_eval(requests[1]["messages"][-1]["content"])
    assert [row["content"] for row in payload_to_model["items"]] == ["给猫买驱虫药"]


# ---------------------------------------------------------------------------
# 4. Forget-intent opt-out of near-duplicate dedup
# ---------------------------------------------------------------------------


def test_packing_preserve_chat_refs_keeps_distinct_chat_memories_and_dedups_shared():
    items = [
        RecalledMemory(mem_id="c1", domain="personal_inferred", content="我平时喝咖啡爱加糖", score=0.90, memory_type="chat", field_name="chat", can_draft=True),
        RecalledMemory(mem_id="c2", domain="personal_inferred", content="喝咖啡爱加糖", score=0.85, memory_type="chat", field_name="chat", can_draft=True),
        RecalledMemory(mem_id="c2", domain="personal_inferred", content="喝咖啡爱加糖", score=0.80, memory_type="chat", field_name="chat", can_draft=True),
        RecalledMemory(mem_id="s1", domain="shared_fact", content="我们周末去公园散步", score=0.88),
        RecalledMemory(mem_id="s2", domain="shared_fact", content="周末去公园散步", score=0.84),
    ]
    # Default: collapses near-duplicate chat memories AND shared_fact memories
    default_kept, default_dropped = deduplicate_near_duplicates(items)
    assert default_dropped == 3
    assert [m.mem_id for m in default_kept] == ["c1", "s1"]

    # preserve_chat_refs=True: keeps BOTH distinct chat IDs (c1, c2), still collapses duplicate c2 & shared_fact
    kept, dropped = deduplicate_near_duplicates(items, preserve_chat_refs=True)
    assert [m.mem_id for m in kept] == ["c1", "c2", "s1"]
    assert dropped == 2


@pytest.mark.asyncio
async def test_dual_domain_and_engine_preserve_all_chat_refs_on_forget_intent(monkeypatch):
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        _chat_row("c1", "我平时喝咖啡不加糖"),
        _chat_row("c2", "我平时喝咖啡不加糖"),  # exact duplicate text with distinct ID
        _chat_row("c3", "喝咖啡不加糖"),  # near-duplicate text with distinct ID
    ]
    normal_hits = await svc.recall_for_chat(
        query="喝咖啡不加糖",
        user_id="actor",
        relationship_id="space",
        confirmed_memories=rows,
        preserve_chat_refs=False,
    )
    assert len([m for m in normal_hits if m.score >= 0.25]) == 1

    forget_hits = await svc.recall_for_chat(
        query="喝咖啡不加糖",
        user_id="actor",
        relationship_id="space",
        confirmed_memories=rows,
        preserve_chat_refs=True,
    )
    assert {m.mem_id for m in forget_hits if m.score >= 0.25} == {"c1", "c2", "c3"}

    # End-to-end: forget message forwards preserve_chat_refs=True and returns ALL 3 refs for batch forget!
    captured_kwargs: list[dict] = []

    async def real_recall(**kwargs):
        captured_kwargs.append(kwargs)
        return await svc.recall_for_chat(**kwargs)

    run, _, _ = _make_scripted_engine(monkeypatch, recall_side_effect=real_recall)
    result, requests = await run(
        "请忘掉我所有关于喝咖啡不加糖的记忆",
        [
            [(RECALL, {"query": "喝咖啡不加糖"})],
            [("forget_memory", {"refs": [1, 2, 3]})],
            "已经帮你全部停用了这 3 条相关记忆。",
        ],
        memories=rows,
        grant=5,
    )
    assert captured_kwargs[-1].get("preserve_chat_refs") is True
    recalled_payload = ast.literal_eval(requests[1]["messages"][-1]["content"])["memories"]
    assert sorted(m["ref"] for m in recalled_payload) == [1, 2, 3]
    assert result.memory_action == {
        "op": "forget_batch",
        "grantVersion": 5,
        "targets": [
            {"id": "c1", "version": 2},
            {"id": "c2", "version": 2},
            {"id": "c3", "version": 2},
        ],
    }

    # Ordinary non-forget turn does NOT pass preserve_chat_refs=True
    captured_kwargs.clear()
    await run(
        "我平时喝咖啡加糖吗？",
        [[(RECALL, {"query": "喝咖啡"})], "你平时喝咖啡不加糖。"],
        memories=rows,
        grant=5,
    )
    assert "preserve_chat_refs" not in captured_kwargs[-1]


# ---------------------------------------------------------------------------
# 5. extract_content_time_windows anchoring & multi-match
# ---------------------------------------------------------------------------


def test_extract_content_time_windows_multi_match_and_reference_time_anchoring():
    now_2026 = datetime(2026, 6, 10, 12, 0, tzinfo=BEIJING_TZ)
    written_2025 = datetime(2025, 2, 1, 10, 0, tzinfo=BEIJING_TZ)

    # Multi-match: collects ALL relative year-month mentions via finditer (not just the first!)
    multi_text = "去年10月去成都看熊猫，去年12月去北海道滑雪，今年3月去京都看樱花。"
    wins = extract_content_time_windows(multi_text, now=now_2026)
    ranges = [w.date_range() for w in wins]
    assert (date(2025, 10, 1), date(2025, 10, 31)) in ranges
    assert (date(2025, 12, 1), date(2025, 12, 31)) in ranges
    assert (date(2026, 3, 1), date(2026, 3, 31)) in ranges

    # reference_time anchoring: memory written in Feb 2025 saying "去年12月" and "5月10日"
    # anchors to 2024-12 and 2025-05-10, NOT 2025-12 / 2026-05-10!
    old_text = "去年12月去北海道看雪，5月10日计划回杭州。"
    anchored_wins = extract_content_time_windows(old_text, now=now_2026, reference_time=written_2025)
    anchored_ranges = [w.date_range() for w in anchored_wins]
    assert (date(2024, 12, 1), date(2024, 12, 31)) in anchored_ranges
    assert (date(2025, 5, 10), date(2025, 5, 10)) in anchored_ranges
    assert (date(2025, 12, 1), date(2025, 12, 31)) not in anchored_ranges

    win_2025_dec = parse_chinese_time_window("去年12月去北海道", now=now_2026)
    win_2024_dec = parse_chinese_time_window("2024年12月去北海道", now=now_2026)
    assert content_matches_time_window(old_text, win_2025_dec, now=now_2026, reference_time=written_2025) is False
    assert content_matches_time_window(old_text, win_2024_dec, now=now_2026, reference_time=written_2025) is True


@pytest.mark.asyncio
async def test_dual_domain_anchors_relative_content_dates_to_updated_at():
    now_2026 = datetime(2026, 6, 10, 12, 0, tzinfo=BEIJING_TZ)
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        # Written in Feb 2025 -> "去年12月" actually refers to Dec 2024
        {
            "id": "written-2025",
            "scope_type": "personal",
            "owner_id": "u1",
            "content": "去年12月去北海道住温泉旅馆",
            "updated_at": datetime(2025, 2, 1, 10, 0, tzinfo=BEIJING_TZ).isoformat(),
        },
        # Written in Feb 2026 -> "去年12月" actually refers to Dec 2025
        {
            "id": "written-2026",
            "scope_type": "personal",
            "owner_id": "u1",
            "content": "去年12月去北海道滑粉雪",
            "updated_at": datetime(2026, 2, 1, 10, 0, tzinfo=BEIJING_TZ).isoformat(),
        },
    ]
    # Querying "2024年12月" matches written-2025 (Dec 2024) and boosts it over written-2026!
    hits = await svc.recall_for_chat(
        query="2024年12月去北海道",
        user_id="u1",
        relationship_id=None,
        confirmed_memories=rows,
        now=now_2026,
    )
    assert hits[0].mem_id == "written-2025"


# ---------------------------------------------------------------------------
# 6. Optional style_playbook injection in solo/companion Mango chat
# ---------------------------------------------------------------------------


def test_format_style_playbook_ranks_dimensions_caps_at_4_and_strips_ids():
    playbook = [
        # Two competing options in the same dimension -> highest utility wins
        {"dimension": "verbosity", "option_key": "detailed", "utility_meta": {"weighted_pos": 0.0, "weighted_neg": 3.0, "covered": 3}},
        {"dimension": "verbosity", "option_key": "concise", "utility_meta": {"weighted_pos": 5.0, "weighted_neg": 0.0, "covered": 5}},
        {"dimension": "empathy_ratio", "option_key": "empathy_first", "utility_meta": {"weighted_pos": 4.0, "weighted_neg": 0.0, "covered": 4}},
        {"dimension": "recap_tone", "option_key": "structured_brief", "quality": 0.9},
        # Custom rule with UUID must be dropped!
        {"rule": "不要泄露 550e8400-e29b-41d4-a716-446655440000 标识"},
        # Long custom rule gets truncated to <=80 chars
        {"rule": "回应时保持温和有分寸并且给用户留出喘息空间" * 6},
        {"rule": "第五条应该被上限截断掉"},
    ]
    rules = _format_style_playbook(playbook)
    assert len(rules) == 4
    assert all(len(r) <= 80 for r in rules)
    assert "精简凝练" in rules[0]
    assert "先共情" in rules[1]
    assert "条理清晰" in rules[2]
    assert all("550e8400" not in r for r in rules)


@pytest.mark.asyncio
async def test_engine_injects_style_playbook_only_in_solo_and_companion_modes(monkeypatch):
    playbook = [
        {"dimension": "verbosity", "option_key": "concise", "utility_meta": {"weighted_pos": 4.0, "weighted_neg": 0.0, "covered": 4}},
        {"dimension": "empathy_ratio", "option_key": "solution_first", "utility_meta": {"weighted_pos": 3.0, "weighted_neg": 0.0, "covered": 3}},
    ]
    run, _, _ = _make_scripted_engine(monkeypatch)

    # 1. Solo mode (relationship_id=None): style guidance injected into preferences system message
    _, solo_reqs = await run("今天有点忙", ["我先给你列两个最快可落地的步骤。"], relationship_id=None, style_playbook=playbook)
    solo_sys = "\n".join(m["content"] for m in solo_reqs[0]["messages"] if m["role"] == "system")
    assert "个人互动风格偏好" in solo_sys and "精简凝练" in solo_sys and "直接清晰" in solo_sys

    # 2. Companion mode (is_companion=True): style guidance injected
    _, comp_reqs = await run("今天有点忙", ["先抓最紧要的一件做完就行。"], relationship_id="comp-space", is_companion=True, style_playbook=playbook)
    comp_sys = "\n".join(m["content"] for m in comp_reqs[0]["messages"] if m["role"] == "system")
    assert "个人互动风格偏好" in comp_sys and "精简凝练" in comp_sys

    # 3. Couple space (is_companion=False): style_playbook MUST NOT leak into couple space!
    _, couple_reqs = await run("今天有点忙", ["辛苦啦。"], relationship_id="couple-space", is_companion=False, style_playbook=playbook)
    couple_sys = "\n".join(m["content"] for m in couple_reqs[0]["messages"] if m["role"] == "system")
    assert "个人互动风格偏好" not in couple_sys
