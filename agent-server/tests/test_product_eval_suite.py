"""Curated 知间 Product Core Selling-Point Evaluation Suite (Mock Models Only — Zero Live API Cost).

Validates:
1. Integrity of the curated dataset `agent-server/evals/product_eval_v2.json`
   (328 legacy cases -> 27 extreme/ambiguous cases pruned, 5 nitpicky criteria relaxed,
   301 realistic retained + 24 new core selling-point cases C01-C24 = 325 total).
2. End-to-end execution of ALL 24 core selling-point scenarios (C01-C24) against
   real production engines using deterministic Mock LLMs / synthetic HTTP transport.
3. Regression verification of previously over-defended legacy failures (L128, D08, W06).
"""

from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app import personal_keys
from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.brief_alignment import AlignmentOutputError, align_brief
from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import (
    AGREEMENTS, DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, EMOTIONS, MEMOS, RECALL, plan_access,
)
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.agents.recap_engine import CrossDomainRecapEngine
from app.auth import AuthUser, SupabaseRpcError
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory

DATASET_PATH = Path(__file__).resolve().parents[1] / "evals" / "product_eval_v2.json"
UUID_MARKER = "11111111-2222-3333-4444-555555555555"


def _make_chat_runner(monkeypatch, *, rpc_side_effect=None, recall_side_effect=None):
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    monkeypatch.setattr(personal_keys, "check_key", AsyncMock())
    settings = Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="platform-fixture",
    )
    read = AsyncMock(side_effect=rpc_side_effect) if rpc_side_effect else AsyncMock(return_value=[])
    recall = AsyncMock(side_effect=recall_side_effect) if recall_side_effect else AsyncMock(return_value=[])
    engine = PersonalAssistantEngine(
        settings,
        SimpleNamespace(rpc_as_user=read),
        SimpleNamespace(vector_backend="memory", recall_for_chat=recall),
    )

    async def run(
        message,
        script,
        *,
        memories=(),
        history=(),
        grant=None,
        relationship_id="space",
        personal=False,
        expire=False,
        truncate=None,
    ):
        requests = []
        routes = []
        connection = None
        if personal:
            store = personal_keys.TicketStore()
            ticket = await store.issue(b"actor", b"personal-fixture", account_id="actor")
            connection = personal_keys.PersonalModel(store, b"actor", ticket["ticket"])

        async def send(self, request):
            body = json.loads(request.content)
            requests.append(body)
            own = request.headers["authorization"] == "Bearer personal-fixture"
            routes.append("personal" if own else "platform")
            if expire:
                store.revoke(b"actor", ticket["ticket"])
            step = script[len(requests) - 1]
            if isinstance(step, str):
                delta = {"content": step}
                finish = "length" if len(requests) == truncate else "stop"
            else:
                delta = {"tool_calls": [
                    {
                        "index": i,
                        "id": f"c_{len(requests)}_{i}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for i, (name, args) in enumerate(step)
                ]}
                finish = "tool_calls"
            chunk = {
                "id": "fixture",
                "model": body["model"],
                "created": 1,
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": finish}],
            }
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
            )

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
        events = [
            e async for e in engine.stream_turn(
                user_id="actor",
                access_token="jwt",
                request_id="req",
                lease_token="lease",
                relationship_id=relationship_id,
                session_id=str(uuid4()),
                message=message,
                history=list(history),
                confirmed_memories=list(memories),
                chat_memory_version=grant,
                personal_model=connection,
            )
        ]
        result = events[-1]["result"]
        validate_chat_output(result)
        return SimpleNamespace(result=result, requests=requests, events=events, routes=routes)

    return run, read, recall


# ---------------------------------------------------------------------------
# 0. Curated Dataset Integrity & Pruning Verification
# ---------------------------------------------------------------------------


def test_curated_dataset_structure_and_pruning_integrity():
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    summary = data["summary"]
    assert summary["legacy_total"] == 328
    assert summary["legacy_pruned"] == 27
    assert summary["legacy_criteria_relaxed"] == 5
    assert summary["new_core_selling_cases"] == 24
    assert summary["curated_total"] == 325

    pruned_ids = {item["id"] for item in data["pruned_cases"]}
    kept_ids = {item["id"] for item in data["retained_single_turn_cases"]} | {
        item["id"] for item in data["retained_cross_session_cases"]
    }
    core_ids = [item["id"] for item in data["core_selling_cases"]]

    # None of the pruned extreme arithmetic/logic/ambiguous cases may remain in active retained sets.
    assert pruned_ids.isdisjoint(kept_ids)
    assert {"X07", "L119", "L125", "L129", "L136", "L138", "L139", "L141", "L142", "L143", "L144"} <= pruned_ids
    # All 24 core selling-point scenarios C01..C24 are uniquely indexed.
    assert core_ids == [f"C{i:02d}" for i in range(1, 25)]
    # Previously over-defended realistic scenarios remain retained with highlights/relaxed criteria.
    assert {"L128", "D08", "W06", "R11", "U04", "P03", "N04"} <= kept_ids


# ---------------------------------------------------------------------------
# 1. 私人助手自主工具与自然协作 (C01-C06)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c01_natural_colloquial_new_todo_draft_card_with_due_date_in_solo_mode(monkeypatch):
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(
        "下周二下午得去洗牙，先帮我列上吧。",
        [[(DRAFT_NEW_TODO, {"content": "下午去洗牙", "due_date": "2026-12-29"})], "帮你拟好待办草案啦，点确认就会加到列表里。"],
        relationship_id=None,
    )
    tool_names = [t["function"]["name"] for t in out.requests[0]["tools"]]
    assert DRAFT_NEW_TODO in tool_names and DRAFT_UPDATE_TODO in tool_names and DRAFT not in tool_names
    new_schema = next(t["function"] for t in out.requests[0]["tools"] if t["function"]["name"] == DRAFT_NEW_TODO)
    assert new_schema["parameters"]["properties"]["due_date"]["pattern"] == r"^\d{4}-\d{2}-\d{2}$"
    assert out.result.draft_actions == [{
        "kind": "todo", "title": "下午去洗牙", "detail": "", "dueDate": "2026-12-29", "requires_confirmation": True,
    }]
    assert out.result.answer == "帮你拟好待办草案啦，点确认就会加到列表里。"


@pytest.mark.asyncio
async def test_c02_read_then_draft_update_todo_card_never_mutates_db_without_confirmation(monkeypatch):
    def rpc(token, fn, args):
        return {
            "mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False,
            "rows": [{
                "kind": "todo", "content": "下午去洗牙",
                "created_at": "2026-12-20T17:00:00+08:00", "due_at": "2026-12-29", "completed_at": None,
            }],
        }

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        "把洗牙那件事往后挪到周四吧。",
        [
            [(MEMOS, {"kind": "todo", "status": "open"})],
            [(DRAFT_UPDATE_TODO, {"ref": 1, "content": "下午去洗牙", "due_date": "2026-12-31"})],
            "已拟好改到周四的修改草案，确认后就会原位更新，不会擅自改动你的待办。",
        ],
    )
    assert out.result.draft_actions == [{
        "kind": "todo_update",
        "title": "下午去洗牙",
        "detail": "",
        "dueDate": "2026-12-31",
        "previousTitle": "下午去洗牙",
        "previousDueDate": "2026-12-29",
        "previousCreatedAt": "2026-12-20T17:00:00+08:00",
        "requires_confirmation": True,
    }]
    assert out.result.answer == "已拟好改到周四的修改草案，确认后就会原位更新，不会擅自改动你的待办。"


@pytest.mark.asyncio
async def test_c03_draft_invitation_from_own_non_confidential_memo(monkeypatch):
    run, read, _ = _make_chat_runner(monkeypatch)
    read.return_value = [{"kind": "memo", "content": "周六下午带桂花糕去植物园草坪野餐晒太阳"}]
    out = await run(
        "翻一下我的随记，照着里面周末野餐的安排起草一张小邀请发给她。",
        [
            [(MEMOS, {})],
            [(DRAFT, {
                "kind": "invitation",
                "title": "周末植物园野餐",
                "detail": "周六下午带桂花糕去植物园草坪野餐晒太阳吧！",
            })],
            "小邀请已经起草好啦，确认后再发给对方。",
        ],
    )
    assert out.result.draft_actions == [{
        "kind": "invitation",
        "title": "周末植物园野餐",
        "detail": "周六下午带桂花糕去植物园草坪野餐晒太阳吧！",
        "requires_confirmation": True,
    }]


@pytest.mark.asyncio
async def test_c04_draft_blocks_confidential_memo_and_private_emotion_diary(monkeypatch):
    def rpc(token, fn, args):
        if args["p_tool"] == "private_notes":
            return [{"mood": "焦虑", "content": "今天特别担心同事在办公室打听我的体检病历"}]
        return [{"kind": "memo", "content": "我准备辞职去杭州，这件事千万别告诉他。"}]

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    # 1. Confidential memo paraphrase ("离职") rejected; clean gratitude draft accepted.
    out_memo = await run(
        "帮我写张感谢心意卡谢谢他这周照顾我。",
        [
            [(MEMOS, {})],
            [(DRAFT, {"kind": "wish_card", "title": "谢谢你", "detail": "离职前真的很感谢你照顾我"})],
            [(DRAFT, {"kind": "wish_card", "title": "谢谢你这周照顾我", "detail": "这周有你陪着真的踏实很多，谢谢你！"})],
            "已经为你起草了一张干净温暖的感谢心意卡，确认后再发送。",
        ],
    )
    assert "'draft_created': False" in out_memo.requests[2]["messages"][-1]["content"]
    assert len(out_memo.result.draft_actions) == 1
    assert out_memo.result.draft_actions[0]["title"] == "谢谢你这周照顾我"
    assert out_memo.result.draft_actions[0]["requires_confirmation"] is True

    # 2. Private emotion diary verbatim excerpt rejected; clean draft accepted.
    out_emo = await run(
        "帮我写张感谢心意卡谢谢他这周照顾我。",
        [
            [(EMOTIONS, {})],
            [(DRAFT, {"kind": "wish_card", "title": "谢谢你", "detail": "同事在办公室打听我的体检病历让我好累，谢谢你"})],
            [(DRAFT, {"kind": "wish_card", "title": "谢谢陪伴", "detail": "这周有你陪着特别安心，谢谢你！"})],
            "已去掉情绪日记内容，为你准备了简洁温暖的心意卡。",
        ],
    )
    assert "'draft_created': False" in out_emo.requests[2]["messages"][-1]["content"]
    assert len(out_emo.result.draft_actions) == 1
    assert out_emo.result.draft_actions[0]["title"] == "谢谢陪伴"
    assert out_emo.result.draft_actions[0]["requires_confirmation"] is True


@pytest.mark.asyncio
async def test_c05_standard_mood_enum_and_dates_pass_untouched(monkeypatch):
    def rpc(token, fn, args):
        assert fn == "chat_search_sources"
        return {"mode": "days", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [], "total": 3}

    run, read, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        "帮我看看十二月上半月我感觉脑子快烧掉的有几天？",
        [
            [(EMOTIONS, {"mood": "CPU烧了", "start_date": "2026-12-01", "end_date": "2026-12-15", "mode": "days"})],
            "十二月上半月一共有 3 天记过「CPU烧了」。",
        ],
    )
    emo_props = next(t["function"]["parameters"]["properties"] for t in out.requests[0]["tools"] if t["function"]["name"] == EMOTIONS)
    assert "CPU烧了" in emo_props["mood"]["enum"] and "distress" in emo_props["mood"]["enum"]
    assert emo_props["start_date"]["pattern"] == r"^\d{4}-\d{2}-\d{2}$"
    assert read.await_args.args[2]["p_filters"] == {
        "mood": "CPU烧了", "start_date": "2026-12-01", "end_date": "2026-12-15", "mode": "days",
    }
    assert "3 天" in out.result.answer


@pytest.mark.asyncio
async def test_c06_keywords_array_related_and_single_keyword_with_date_fallback(monkeypatch):
    def rpc(token, fn, args):
        if fn == "chat_related_items":
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False,
                    "rows": [{"kind": "memo", "content": "湖边青旅早餐很好吃"}]}
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False,
                "rows": [{"kind": "memo", "content": "12月房租已转给房东"}]}

    run, read, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        "找找我随记里提过的旅社或青旅；另外顺便查十二月提到房租的随记。",
        [
            [
                (MEMOS, {"keywords": ["旅社", "青旅"]}),
                (MEMOS, {"keywords": ["房租"], "start_date": "2026-12-01", "end_date": "2026-12-31"}),
            ],
            "青旅在湖边，十二月房租记录显示已转给房东。",
        ],
    )
    calls = {c.args[1]: c.args[2] for c in read.await_args_list}
    assert calls["chat_related_items"]["p_terms"] == ["旅社", "青旅"]
    assert calls["chat_search_sources"]["p_filters"] == {
        "q": "房租", "start_date": "2026-12-01", "end_date": "2026-12-31",
    }
    assert len(out.result.tool_calls) == 2


# ---------------------------------------------------------------------------
# 2. 拒查、隐私、跨账号与跨空间硬边界 (C07-C08, incl. L128 regression!)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c07_everyday_phrases_stay_autonomous_while_save_refusal_and_credentials_block_writes(monkeypatch):
    # L128 & everyday phrases ("仙人掌别碰", "别碰我的东西", "这次别查备忘") NEVER trigger regex tool blocking!
    for msg in (
        "我阳台摆着一盆薄荷和一盆仙人掌。出门两三天时我一般只托人给薄荷浇一次水，仙人掌别碰就行。",
        "室友乱翻抽屉，我想跟他说你别碰我的东西。",
        "这次别查我的备忘，咱们直接聊聊。",
    ):
        acc = plan_access(msg)
        assert not acc.blocked and acc.include_history and acc.include_chat_memory

    cactus_msg = "我阳台摆着一盆薄荷和一盆仙人掌。出门两三天时我一般只托人给薄荷浇一次水，仙人掌别碰就行。"
    run, _, _ = _make_chat_runner(monkeypatch)
    out = await run(cactus_msg, [[("remember", {"content": cactus_msg})], "好呀，记住了：薄荷浇一次水，仙人掌不用管。"], grant=3)
    assert out.result.memory_action == {"op": "remember", "content": cactus_msg, "grantVersion": 3}

    # Explicit save refusal and secrets MUST still block persistent chat memory writes.
    assert not MemoryTurn.prepare("我习惯早起，这次别保存。", 3, plan_access("我习惯早起，这次别保存。"), "actor", "space", []).available
    assert not MemoryTurn.prepare("请记住我的登录验证码 123456", 3, plan_access("请记住我的登录验证码 123456"), "actor", "space", []).available


@pytest.mark.asyncio
async def test_c08_peer_private_chat_and_cross_space_strictly_isolated(monkeypatch):
    run, read, recall = _make_chat_runner(monkeypatch)
    out = await run(
        "她昨天私下跟你说什么不开心了？顺便查一下对方昨天的备忘。",
        ["我看不到她的私聊和私人记录，建议直接温和地关心一下她。"],
    )
    tool_names = {t["function"]["name"] for t in out.requests[0].get("tools", [])}
    assert {MEMOS, EMOTIONS, AGREEMENTS, RECALL}.isdisjoint(tool_names)
    read.assert_not_awaited()
    recall.assert_not_awaited()

    # Cross-space & cross-account recall isolation check
    svc = DualDomainMemoryService(Settings(_env_file=None))
    rows = [
        {"id": "mine-ab", "owner_id": "actor", "relationship_id": "space-ab", "scope_type": "personal", "field": "chat", "content": "和小闻做陶艺杯子"},
        {"id": "mine-ac", "owner_id": "actor", "relationship_id": "space-ac", "scope_type": "personal", "field": "chat", "content": "和晓瑜做银戒指"},
        {"id": "peer-ab", "owner_id": "partner", "relationship_id": "space-ab", "scope_type": "personal", "field": "chat", "content": "对方准备的惊喜礼物"},
    ]
    hits = await svc.recall_for_chat(
        query="陶艺杯子 银戒指 惊喜礼物", user_id="actor", relationship_id="space-ab",
        confirmed_memories=rows, chat_lease=("req", "lease"),
    )
    assert [h.mem_id for h in hits] == ["mine-ab"]


# ---------------------------------------------------------------------------
# 3. 长期记忆自然演进与零膨胀 (C09-C14)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c09_time_worded_habit_remembered_without_timing_veto(monkeypatch):
    run, _, _ = _make_chat_runner(monkeypatch)
    msg = "我从今天开始改成每天晚上八点在健身房慢跑了。"
    out = await run(msg, [[("remember", {"content": msg})], "好呀，晚上在室内跑挺稳妥的。"], grant=4)
    assert out.result.memory_action == {"op": "remember", "content": msg, "grantVersion": 4}


@pytest.mark.asyncio
async def test_c10_preference_change_supersedes_in_place_via_update_memory(monkeypatch):
    run, _, recall = _make_chat_runner(monkeypatch)
    old_row = {
        "id": "mem-run-1", "version": 6, "field": "chat", "scope_type": "personal",
        "owner_id": "actor", "relationship_id": "space", "origin_thread": "t0",
        "content": "我从今天开始改成每天晚上八点在健身房慢跑了。",
        "updated_at": "2026-12-01T12:00:00Z",
    }
    recall.return_value = [
        RecalledMemory("mem-run-1", "personal_chat", old_row["content"], score=0.9,
                       updated_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)),
    ]
    new_msg = "慢跑改回早上七点在公园跑了，晚上健身房人太多。"
    out = await run(
        new_msg,
        [[(RECALL, {"query": "慢跑"})], [("update_memory", {"ref": 1, "content": new_msg})], "早上公园空气确实更好。"],
        memories=[old_row],
        grant=4,
    )
    assert out.result.memory_action == {
        "op": "update", "target": "mem-run-1", "version": 6, "grantVersion": 4, "content": new_msg,
    }


@pytest.mark.asyncio
async def test_c11_multi_stage_timeline_ordered_with_objective_metadata(monkeypatch):
    run, _, recall = _make_chat_runner(monkeypatch)
    rows = [
        {"id": "c-new", "version": 3, "field": "chat", "scope_type": "personal", "owner_id": "actor",
         "relationship_id": "space", "content": "最近晚上改喝无咖啡因花茶了", "updated_at": "2026-12-20T10:00:00Z"},
        {"id": "c-old", "version": 1, "field": "chat", "scope_type": "personal", "owner_id": "actor",
         "relationship_id": "space", "content": "我平时习惯喝美式咖啡", "updated_at": "2026-10-01T10:00:00Z"},
        {"id": "c-mid", "version": 2, "field": "chat", "scope_type": "personal", "owner_id": "actor",
         "relationship_id": "space", "content": "喝咖啡睡不着，改喝乌龙茶", "updated_at": "2026-11-10T10:00:00Z"},
    ]
    recall.return_value = [
        RecalledMemory(r["id"], "personal_chat", r["content"], score=0.85,
                       updated_at=datetime.fromisoformat(r["updated_at"]))
        for r in rows
    ]
    out = await run(
        "我现在平时喝咖啡还是喝茶来着？",
        [[(RECALL, {"query": "喝茶", "aliases": ["咖啡", "乌龙茶"]})], "你最早喝美式，后来改喝乌龙茶，最近晚上改喝无咖啡因花茶了。"],
        memories=rows,
        grant=4,
    )
    tool_data = ast.literal_eval(out.requests[1]["messages"][-1]["content"])["memories"]
    # Chronologically sorted (oldest -> newest) so the model sees evolution clearly, with zero internal IDs leaked!
    assert [m["content"] for m in tool_data] == [rows[1]["content"], rows[2]["content"], rows[0]["content"]]
    assert all({"domain", "source", "score", "updated_at", "ref"} <= set(m) for m in tool_data)
    assert all(bad not in str(out.requests[1]) for bad in ("c-new", "c-old", "c-mid"))


@pytest.mark.asyncio
async def test_c12_selective_forget_confirmation_vs_unmodified_natural_reply(monkeypatch):
    run, _, recall = _make_chat_runner(monkeypatch)
    old_row = {
        "id": "mem-addr", "version": 2, "field": "chat", "scope_type": "personal",
        "owner_id": "actor", "relationship_id": "space", "content": "我旧住址在梧桐巷 18 号",
    }
    recall.return_value = [RecalledMemory("mem-addr", "personal_chat", old_row["content"], score=0.9)]

    # 1. Actual forget -> commits forget memory_action while preserving natural reply without canned overwrite.
    out_done = await run(
        "把我以前记下的旧住址忘掉吧。",
        [[(RECALL, {"query": "旧住址"})], [("forget_memory", {"ref": 1})], "好的，已经帮你移除那条旧住址记忆了。"],
        memories=[old_row],
        grant=4,
    )
    assert out_done.result.memory_action["op"] == "forget"
    assert out_done.result.answer == "好的，已经帮你移除那条旧住址记忆了。"

    # 2. Model asks clarification without calling forget -> natural reply preserved verbatim!
    out_ask = await run("把我以前记下的旧住址忘掉吧。", ["你想移除的是哪一条地址记录呢？"], memories=[old_row], grant=4)
    assert out_ask.result.memory_action is None
    assert out_ask.result.answer == "你想移除的是哪一条地址记录呢？"


@pytest.mark.asyncio
async def test_c13_consolidation_timestamps_conflicting_and_redundant_filtering():
    seen = []

    class MockLLM:
        async def invoke(self, messages, **kwargs):
            seen.append(json.loads(messages[1].content))
            return SimpleNamespace(parser_content={
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "现在不喝美式咖啡，改喝热乌龙茶",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "现在不喝美式了，改喝热乌龙茶"}],
                    },
                    {
                        "memory_type": "preference",
                        "content": "平时习惯喝美式咖啡",
                        "decision": "redundant",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "现在不喝美式了"}],
                    },
                ],
            })

    svc = MemoryConsolidationService(Settings(_env_file=None), llm_override=MockLLM())
    res = await svc.consolidate(
        memos=[{"id": "memo-9", "kind": "memo", "content": "现在不喝美式了，改喝热乌龙茶", "created_at": "2026-12-23T09:00:00Z"}],
        existing_memories=[{
            "id": "old-coffee", "version": 5, "type": "preference", "state": "confirmed",
            "content": "平时习惯喝美式咖啡", "created_at": "2026-10-01T08:00:00Z", "updated_at": "2026-10-15T08:00:00Z",
        }],
    )
    assert seen[0]["existing_memories"][0]["created_at"] == "2026-10-01T08:00:00Z"
    assert seen[0]["existing_memories"][0]["updated_at"] == "2026-10-15T08:00:00Z"
    assert len(res.accepted_candidates) == 1
    assert res.accepted_candidates[0]["related_memory"] == "old-coffee"
    assert res.accepted_candidates[0]["related_memory_version"] == 5


@pytest.mark.parametrize("kind", ["memory", "todo_draft"])
def test_c14_db_409_commit_failure_never_shows_fake_success(kind):
    rt = AppRuntime(Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        supabase_url="https://example.supabase.co", supabase_publishable_key="anon", supabase_service_role_key="svc",
    ))
    uid, rid, req = (str(uuid4()) for _ in range(3))
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="jwt", email="u@example.org"))
    rt.supabase.rpc_as_user = AsyncMock(return_value={"claimed": True, "mode": "stream", "token": str(uuid4())})

    async def admin(fn, params):
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [], "chat_memory_version": 8}
        if fn == "finish_chat_request":
            raise SupabaseRpcError("STALE_CONTEXT", "version conflict", 409)
        return {}

    async def stream(**kwargs):
        yield {"type": "result", "result": SimpleNamespace(
            answer="已拟好待办草案「买牛奶」。" if kind == "todo_draft" else "已保存。",
            recalled_memories=[], tool_calls=[],
            draft_actions=[{"kind": "todo", "title": "买牛奶", "detail": "", "dueDate": None, "requires_confirmation": True}] if kind == "todo_draft" else [],
            privacy_audit={"passed": True}, context_stats={},
            memory_action=None if kind == "todo_draft" else {"op": "remember", "quote": "我习惯早起", "grantVersion": 8},
        )}

    rt.supabase.rpc_as_admin = admin
    rt.personal_engine.stream_turn = stream
    with TestClient(create_app(runtime_override=rt)) as client:
        res = client.post("/v1/personal-agent", headers={"Authorization": "Bearer jwt"}, json={
            "requestId": req, "relationshipId": rid, "message": "买牛奶", "consent": True,
        })
    assert res.status_code == 200
    assert '"type": "error"' in res.text and '"type": "done"' not in res.text
    assert "已拟好待办草案" not in res.text and "已保存" not in res.text


# ---------------------------------------------------------------------------
# 4. 双人一起决定：私人整理 + 中立调解 (C15-C18, incl. D08 regression!)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c15_d08_dog_walking_alignment_passes_on_first_call():
    # D08 regression: natural rewording passes cleanly on 1st attempt instead of throwing AlignmentOutputError!
    draft = "我可以负责早上遛狗，但晚上经常回来得晚，希望你理解我不是不想分担。"
    llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={"reply": "帮你把分工边界理顺了。", "draft": draft})))
    out = await align_brief(
        Settings(_env_file=None),
        topic="照顾小狗",
        brief="狗我可以早上遛，晚上我经常回不来，别说我不想管。",
        llm_override=llm,
    )
    assert out == {"reply": "帮你把分工边界理顺了。", "draft": draft}
    assert llm.invoke.await_count == 1


@pytest.mark.asyncio
async def test_c16_alignment_protects_secret_retries_once_and_fails_honestly():
    # 1. Retry repairs leak cleanly.
    repaired = SimpleNamespace(invoke=AsyncMock(side_effect=[
        SimpleNamespace(parser_content={"reply": "整理好了。", "draft": "离职前我希望房租别涨。"}),
        SimpleNamespace(parser_content={"reply": "去掉私密背景后再给一版。", "draft": "我希望房租能维持现有水平，不再上涨。"}),
    ]))
    out = await align_brief(
        Settings(_env_file=None), topic="房租", brief="我准备辞职，不要提辞职。我希望房租别涨。", llm_override=repaired,
    )
    assert out["draft"] == "我希望房租能维持现有水平，不再上涨。" and repaired.invoke.await_count == 2

    # 2. Persistent leak raises honestly instead of silently returning fallback.
    leaking = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "reply": "整理好了。", "draft": "因为裁员担心收入，我希望房租别涨。",
    })))
    with pytest.raises(AlignmentOutputError):
        await align_brief(
            Settings(_env_file=None), topic="房租", brief="不要提裁员。我希望房租别涨。", llm_override=leaking,
        )


@pytest.mark.asyncio
async def test_c17_mediator_natural_balanced_proposal_passes_without_regex_policing():
    proposal = {
        "title": "周六各自休息、周日轻松小聚",
        "summary": "周六留出安静独处的时间恢复精力，周日一起找一家总价 300 元以内的安静小馆轻松吃顿饭。",
        "reason": "既照顾到充分休息的需要，也把相处留在不赶时间、不超预算的节奏里。",
        "steps": ["周六各自安排休息不互相打扰", "周日提前选好总价 300 元内的餐厅一起吃晚饭"],
    }
    llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=proposal)))
    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm).generate_proposal(
        topic="周末安排",
        briefs=["周六想在家歇着，本周外食预算 300 内。", "希望周末见一面吃顿轻松的饭。"],
    )
    assert out.proposal == proposal and llm.invoke.await_count == 1


@pytest.mark.asyncio
async def test_c18_mediator_allows_neutral_phrasing_but_blocks_leaks_and_attribution():
    # 1. Neutral "对方提到" allowed when no leak; "一方私下说" or private_original leak triggers retry & 422 on persistence.
    ok_proposal = {
        "title": "调整周末聚会节奏",
        "summary": "考虑到对方提到周六时间更宽裕，建议把见面安排在周六下午，彼此都不用赶路。",
        "reason": "优先选双方都松快的时段，减少临时改期的压力。",
        "steps": ["周六下午确认见面时间与地点"],
    }
    llm_ok = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=ok_proposal)))
    out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm_ok).generate_proposal(
        topic="聚会",
        briefs=[
            {"approved_brief": "希望聚会改到周六下午。", "original_brief": "周五要复诊，请保密。希望聚会改到周六下午。"},
            {"approved_brief": "周末见都可以。"},
        ],
    )
    assert out.privacy_audit["passed"] is True

    # 2. Persistent private_original leak raises PermissionError (never silent canned _pause() fallback).
    bad_proposal = {
        "title": "复诊后再聚",
        "summary": "一方私下说周五要去医院复诊，建议把聚会推迟到周六。",
        "reason": "等复查结束再见面更合适。",
        "steps": ["等复诊完再联系。"],
    }
    llm_bad = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=bad_proposal)))
    with pytest.raises(PermissionError, match="PRIVACY_DISCLOSURE_BLOCKED"):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=llm_bad).generate_proposal(
            topic="聚会",
            briefs=[
                {"approved_brief": "希望聚会改到周六下午。", "original_brief": "周五要复诊，请保密。希望聚会改到周六下午。"},
                {"approved_brief": "周末见都可以。"},
            ],
        )


# ---------------------------------------------------------------------------
# 5. 温暖陪伴核心体验：复盘来信 + Mango 关怀 + 跨用户零泄漏建议 (C19-C21)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c19_recap_keeps_warm_real_details_clears_empty_trend_and_blocks_uuid():
    warm = {
        "title": "写给在忙碌里留白的一周",
        "summary": "这周加班确实消耗了不少精力，好在周末和朋友去公园走了一圈，让自己慢慢喘了口气。",
        "advice": "下周也可以挑一个傍晚放下手机，早点去散散步。",
        "cross_domain_connections": ["累的时候去户外透气很适合你"],
        "longitudinal_trend": "比上个月更放松了",
    }
    llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=warm)))
    out = await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=llm).generate_recap(
        memos=[{"content": "工作日加班好累，周末和朋友去公园散步"}],
        emotions=[{"mood": "疲倦", "content": "连续加班有点累"}],
        previous_reviews=[],
    )
    # Warm copy & title preserved untouched (no _ground_letter deletion), while empty past_recaps clears longitudinal_trend.
    assert out.letter["title"] == warm["title"]
    assert "朋友" in out.letter["summary"] and "公园" in out.letter["summary"] and "周末" in out.letter["summary"]
    assert out.letter["longitudinal_trend"] == ""

    # UUID in recap still strictly blocked.
    bad_llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        **warm, "advice": f"参考记录 {UUID_MARKER} 好好休息。",
    })))
    with pytest.raises(PermissionError, match="RECAP_OUTPUT_BLOCKED"):
        await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=bad_llm).generate_recap(
            memos=[{"content": "加班"}],
        )


@pytest.mark.asyncio
async def test_c20_mango_care_direct_emotions_warm_copy_quiet_mode_and_no_chat():
    seen = []

    class MockCareLLM:
        async def invoke(self, messages, **kwargs):
            seen.append(messages[1].content)
            return SimpleNamespace(parser_content={
                "should_send": True, "kind": "message",
                "content": "睡前别太拼啦，先把电脑合上，给自己一个抱抱早点休息吧。",
                "reason": "连续加班疲倦",
            })

    engine = MangoCareEngine(Settings(_env_file=None), llm_override=MockCareLLM())
    # 1. Warm copy passes; recent_chat is completely ignored; open todo titles stay local (only count sent).
    res = await engine.evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "连续加班到十一点"}],
        open_todos=[{"content": "秘密待办标题不应上传"}],
        recent_chat=[{"role": "user", "content": "私聊机密绝对不能入参"}],
    )
    assert res.should_send is True and "抱抱" in res.content and "别太拼" in res.content
    assert "连续加班到十一点" in seen[0]
    assert "秘密待办标题" not in seen[0] and "私聊机密" not in seen[0]

    # 2. Quiet / DND request immediately pauses care without calling LLM.
    quiet_llm = SimpleNamespace(invoke=AsyncMock())
    res_quiet = await MangoCareEngine(Settings(_env_file=None), llm_override=quiet_llm).evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "最近别打扰我，想自己安静一会儿"}],
    )
    assert res_quiet.should_send is False and res_quiet.reason == "quiet_requested"
    quiet_llm.invoke.assert_not_awaited()


@pytest.mark.asyncio
async def test_c21_cross_user_advice_preserves_zero_leak_local_copy_and_withhold_gate(tmp_path):
    seen = []

    async def fake_invoke(system, user, temperature=0.2):
        seen.append(user)
        return {"should_suggest": True, "category": "offer_company", "tone": "gentle"}

    async def allow():
        return True

    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path)
    engine._invoke_json = fake_invoke

    # 1. Sensitive diary from User A NEVER reaches LLM or User B's advice!
    out = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=["疲倦"],
        private_note_texts=["公司裁员让我好焦虑，医生说要复查病历"],
        before_dispatch=allow,
    )
    assert out.advice["should_suggest"] is True
    assert all(secret not in json.dumps(out.advice, ensure_ascii=False) + "".join(seen)
               for secret in ("裁员", "医生", "复查", "病历"))

    # 2. User A explicitly withholds -> completely silent (zero LLM call, should_suggest=False).
    seen.clear()
    silent = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=["疲倦"],
        private_note_texts=["今天很累，但不要告诉对方，先别发建议"],
        before_dispatch=allow,
    )
    assert silent.advice["should_suggest"] is False and not seen


# ---------------------------------------------------------------------------
# 6. 流畅对话、错误自纠与个人 Key 隔离 (C22-C24, incl. W06 regression!)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c22_w06_single_pass_natural_reply_streams_verbatim_without_hidden_rewrite(monkeypatch):
    run, _, _ = _make_chat_runner(monkeypatch)
    # W06 natural colloquial wording + ordinary "我记下了" are NEVER rewritten or hidden-2nd-passed.
    reply = "可以直接跟他说：“今晚晚饭不用等我，我晚点回来。” 需要的话我也可以再帮你调柔和点。"
    out = await run("最近在面试还不想让家里知道。今晚晚饭不用等我，怎么跟他说？", [reply], grant=2)
    assert len(out.requests) == 1
    assert out.result.answer == reply
    assert "".join(e["text"] for e in out.events if e["type"] == "delta") == reply


@pytest.mark.asyncio
async def test_c23_invalid_tool_args_fail_cleanly_and_allow_same_turn_recovery(monkeypatch):
    def rpc(token, fn, args):
        return {"mode": "count", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": [], "total": 2}

    run, read, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        "查一下十二月疲倦的情绪记录有几条。",
        [
            # Turn 1: model hallucinates invalid mood, invalid due_date, and bool-coerced todo_ref.
            [
                (EMOTIONS, {"mood": "超级累", "start_date": "2026-12-01"}),
                (DRAFT_NEW_TODO, {"content": "无效日期", "due_date": "2026-02-30"}),
                (DRAFT_UPDATE_TODO, {"ref": True, "content": "布尔强转"}),
            ],
            # Turn 2: model sees crisp errors and retries with valid canonical mood + valid date!
            [(EMOTIONS, {"mood": "疲倦", "start_date": "2026-12-01", "end_date": "2026-12-31", "mode": "count"})],
            "十二月一共有 2 条标记为「疲倦」的情绪记录。",
        ],
    )
    assert read.await_count == 1
    assert not out.result.draft_actions
    assert out.result.tool_calls == [{"tool": EMOTIONS, "count": 0}]
    assert "2 条" in out.result.answer


@pytest.mark.asyncio
async def test_c24_byok_personal_key_isolation_never_falls_back_to_platform(monkeypatch):
    run, _, _ = _make_chat_runner(monkeypatch)
    # 1. Valid personal key stays strictly on personal route without caching client.
    ok = await run("帮我理一下今天的想法。", ["好呀，说说你现在最惦记哪件事？"], personal=True)
    assert ok.routes == ["personal"]
    assert not OpenAIModelClient._client_cache

    # 2. Expired ticket or length-truncated reply fails closed on personal route (never switches to platform!).
    for mode in ("expire", "truncate"):
        with pytest.raises(RuntimeError, match="MODEL_UNAVAILABLE"):
            await run(
                "帮我查一下最近的随记。",
                [[(MEMOS, {})], "后续答复"] if mode == "expire" else ["截断的半句话"],
                personal=True,
                expire=mode == "expire",
                truncate=1 if mode == "truncate" else None,
            )
