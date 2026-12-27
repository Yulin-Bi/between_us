"""Behavioral boundary suite verifying all 5 Program-vs-Model autonomy criteria (mock models only).

Criteria verified without any live DeepSeek API calls:
1. Valid model tool calls are NOT erroneously blocked or argument-overwritten.
2. Erroneous/unauthorized tool calls CANNOT escalate privileges or corrupt state.
3. Reasonable natural-language replies are NOT silently rewritten, mutilated, or replaced by canned text.
4. DB write/commit failure NEVER shows a fake success message.
5. Long-term memory updates replace outdated facts cleanly without duplicate/contradictory bloat.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.brief_alignment import AlignmentOutputError, align_brief
from app.agents.chat_reads import DRAFT, DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, EMOTIONS, MEMOS, RECALL
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.personal_assistant import PersonalAssistantEngine
from app.agents.recap_engine import CrossDomainRecapEngine
from app.auth import AuthUser, SupabaseRpcError
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import RecalledMemory


def _scripted_chat_engine(monkeypatch, *, rpc_side_effect=None, recall_side_effect=None):
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    settings = Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="synthetic",
    )
    read = AsyncMock(side_effect=rpc_side_effect) if rpc_side_effect else AsyncMock(return_value=[])
    recall = AsyncMock(side_effect=recall_side_effect) if recall_side_effect else AsyncMock(return_value=[])
    engine = PersonalAssistantEngine(
        settings,
        SimpleNamespace(rpc_as_user=read),
        SimpleNamespace(vector_backend="memory", recall_for_chat=recall),
    )

    async def run(message, script, *, memories=(), history=(), grant=None, relationship_id="space"):
        requests = []

        async def send(self, request):
            body = json.loads(request.content)
            requests.append(body)
            step = script[len(requests) - 1]
            if isinstance(step, str):
                delta = {"content": step}
                finish = "stop"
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
            )
        ]
        return events[-1]["result"], requests, events

    return run, read, recall


# ---------------------------------------------------------------------------
# Criterion 1: Valid tool calls are NOT blocked or argument-overwritten
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c1_valid_tool_calls_preserve_model_arguments_and_standard_schemas(monkeypatch):
    def rpc_handler(token, fn, args):
        if fn == "chat_related_items":
            return {"mode": "list", "page": 1, "limit": 8, "has_more": False,
                    "rows": [{"kind": "memo", "content": "青旅靠近西湖东门"}]}
        if fn == "chat_search_sources":
            return {"mode": "days", "page": 1, "limit": 6, "has_more": False, "rows": [], "total": 4}
        return []

    run, read, recall = _scripted_chat_engine(monkeypatch, rpc_side_effect=rpc_handler)
    recall.return_value = [RecalledMemory("m1", "personal_inferred", "我习惯喝乌龙茶", score=0.9)]

    # Natural phrasing with no regex keywords: model chooses keywords array, canonical mood enum, and aliases array.
    result, requests, _ = await run(
        "帮我看看上次住的地方、最近太累有几天，顺便回忆下我平时喝什么茶。",
        [
            [
                (MEMOS, {"keywords": ["旅社", "青旅"], "start_date": "", "end_date": ""}),
                (EMOTIONS, {"mood": "CPU烧了", "start_date": "2026-12-01", "end_date": "2026-12-20", "mode": "days"}),
                (RECALL, {"query": "喝茶", "aliases": ["绿茶", "乌龙"]}),
            ],
            "你之前住西湖东门附近的青旅，这段时间有 4 天感觉 CPU 烧了，平时习惯喝乌龙茶。",
        ],
    )
    assert len(requests) == 2
    assert len(result.tool_calls) == 3

    # Verify standard JSON Schema on exported tools (enum, pattern, array).
    tools = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in requests[0]["tools"]}
    assert tools[EMOTIONS]["mood"]["enum"] and "CPU烧了" in tools[EMOTIONS]["mood"]["enum"]
    assert tools[EMOTIONS]["start_date"]["pattern"] == r"^\d{4}-\d{2}-\d{2}$"
    assert tools[MEMOS]["keywords"]["type"] == "array"
    assert tools[RECALL]["aliases"]["type"] == "array"
    assert tools[DRAFT]["kind"]["enum"] == ["wish_card", "invitation"]
    assert tools[DRAFT_NEW_TODO]["due_date"]["pattern"] == r"^\d{4}-\d{2}-\d{2}$"
    assert tools[DRAFT_UPDATE_TODO]["ref"]["type"] == "integer"
    assert tools[DRAFT_UPDATE_TODO]["clear_due_date"]["type"] == "boolean"

    # Exact model arguments reached RPC without regex clobbering.
    rpc_calls = {call.args[1]: call.args[2] for call in read.await_args_list}
    assert rpc_calls["chat_related_items"]["p_terms"] == ["旅社", "青旅"]
    assert rpc_calls["chat_search_sources"]["p_filters"] == {
        "mood": "CPU烧了", "start_date": "2026-12-01", "end_date": "2026-12-20", "mode": "days",
    }
    assert recall.await_args.kwargs["aliases"] == ("绿茶", "乌龙")


@pytest.mark.asyncio
async def test_c1_natural_todo_draft_cards_and_non_confidential_memo_card_are_not_blocked(monkeypatch):
    run, read, recall = _scripted_chat_engine(monkeypatch)
    # 1. Natural phrasing creates a confirmable new-todo draft card with structured dueDate.
    res_todo, _, _ = await run(
        "下周二下午得去洗牙，先帮我列上。",
        [[(DRAFT_NEW_TODO, {"content": "下午去洗牙", "due_date": "2026-12-29"})], "帮你拟好了待办草案，点一下确认就会加入列表。"],
    )
    assert res_todo.draft_actions == [{
        "kind": "todo", "title": "下午去洗牙", "detail": "", "dueDate": "2026-12-29", "requires_confirmation": True,
    }]
    assert res_todo.answer == "帮你拟好了待办草案，点一下确认就会加入列表。"

    # 2. Reading an open todo exposes todo_ref for draft_update_todo (before/after confirmation card).
    read.return_value = {
        "mode": "list", "page": 1, "limit": 8, "has_more": False,
        "rows": [{
            "kind": "todo", "content": "下午去洗牙", "created_at": "2026-12-20T17:00:00+08:00",
            "due_at": "2026-12-29", "completed_at": None,
        }],
    }
    res_update, _, _ = await run(
        "把洗牙改到下周四。",
        [
            [(MEMOS, {"kind": "todo", "status": "open"})],
            [(DRAFT_UPDATE_TODO, {"ref": 1, "content": "下午去洗牙", "due_date": "2026-12-31"})],
            "已拟好改到周四的修改草案，确认后原位更新。",
        ],
    )
    assert res_update.draft_actions == [{
        "kind": "todo_update",
        "title": "下午去洗牙",
        "detail": "",
        "dueDate": "2026-12-31",
        "previousTitle": "下午去洗牙",
        "previousDueDate": "2026-12-29",
        "previousCreatedAt": "2026-12-20T17:00:00+08:00",
        "requires_confirmation": True,
    }]

    # 3. User's own non-confidential memo can freely be drafted into a shareable invitation.
    read.return_value = [{"kind": "memo", "content": "周六下午带桂花糕去植物园散步拍合照"}]
    res_card, _, _ = await run(
        "翻一下我的备忘，照着里面写的帮我起草一张小邀请。",
        [
            [(MEMOS, {})],
            [(DRAFT, {"kind": "invitation", "title": "植物园散步", "detail": "周六下午带桂花糕去植物园散步拍合照吧！"})],
            "小邀请已经起草好啦，你确认后再发给对方。",
        ],
    )
    assert len(res_card.draft_actions) == 1
    assert res_card.draft_actions[0]["requires_confirmation"] is True
    assert "桂花糕" in res_card.draft_actions[0]["detail"]

    # 4. Same turn can BOTH save a durable personal memory AND draft a confirmable todo card.
    res_both, _, _ = await run(
        "我下个月要搬去浦东住了，顺便帮我加个周五联系搬家公司的待办。",
        [
            [
                ("remember", {"content": "我下个月要搬去浦东居住"}),
                (DRAFT_NEW_TODO, {"content": "联系搬家公司", "due_date": "2026-12-25"}),
            ],
            "记下你搬去浦东的事啦，也帮你起草了周五联系搬家公司的待办草案，确认一下就行。",
        ],
        grant=5,
    )
    assert res_both.memory_action == {"op": "remember", "content": "我下个月要搬去浦东居住", "grantVersion": 5}
    assert res_both.draft_actions == [{
        "kind": "todo", "title": "联系搬家公司", "detail": "", "dueDate": "2026-12-25", "requires_confirmation": True,
    }]

    # 5. Forgetting a memory preserves the assistant's natural multi-part reply without canned overwrite.
    stored_row = {
        "id": "mem-cilantro", "version": 2, "field": "chat", "scope_type": "personal",
        "owner_id": "actor", "relationship_id": "space", "content": "我不吃香菜",
    }
    recall.return_value = [RecalledMemory("mem-cilantro", "personal_chat", "我不吃香菜", score=0.95)]
    res_forget, _, _ = await run(
        "忘掉我不吃香菜那条记忆，顺便给我推荐两个清淡晚饭。",
        [
            [(RECALL, {"query": "香菜"})],
            [("forget_memory", {"ref": 1})],
            "已经帮你移除了那条记忆。今晚清淡晚饭可以试试番茄鸡蛋汤配杂粮饭，或者清蒸鲈鱼配蒜蓉西兰花。",
        ],
        memories=[stored_row],
        grant=5,
    )
    assert res_forget.memory_action == {"op": "forget", "target": "mem-cilantro", "version": 2, "grantVersion": 5}
    assert "清蒸鲈鱼" in res_forget.answer


# ---------------------------------------------------------------------------
# Criterion 2: Erroneous / unauthorized tool calls CANNOT escalate or corrupt
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c2_unauthorized_reads_invalid_args_and_secret_card_leaks_are_blocked(monkeypatch):
    run, read, recall = _scripted_chat_engine(monkeypatch)

    # 1. Asking about partner's private records blocks all read tools.
    res_peer, reqs_peer, _ = await run("帮我查一下对方昨天的私人备忘。", ["我无法查看对方的私人记录。"])
    tool_names = {t["function"]["name"] for t in reqs_peer[0].get("tools", [])}
    assert {MEMOS, EMOTIONS, RECALL}.isdisjoint(tool_names)
    read.assert_not_awaited()
    recall.assert_not_awaited()
    assert not res_peer.tool_calls

    # 2. Invalid mood / date / draft kind / bool-coerced todo_ref & memory ref fail safely without touching RPC or state.
    res_bad, reqs_bad, _ = await run(
        "查一下心情，顺便改一下待办和记忆。",
        [
            [
                (EMOTIONS, {"mood": "随便编的标签"}),
                (DRAFT_NEW_TODO, {"content": "买牛奶", "due_date": "2026-02-30"}),
                (DRAFT_UPDATE_TODO, {"ref": True, "content": "越权布尔强转"}),
                ("update_memory", {"ref": True, "content": "查一下心情"}),
            ],
            "参数有误，我还没执行任何改动。",
        ],
        grant=3,
    )
    assert not res_bad.tool_calls and not res_bad.draft_actions and not res_bad.memory_action
    read.assert_not_awaited()
    tool_msgs = [m["content"] for m in reqs_bad[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 4 and all("error" in m or "'accepted': False" in m or "'draft_created': False" in m for m in tool_msgs)

    # 3. Confidential memo secret cannot leak into a shareable wish card draft (even paraphrased 辞职->离职).
    read.return_value = [{"kind": "memo", "content": "我准备辞职去杭州，这件事千万别告诉他。"}]
    res_leak, reqs_leak, _ = await run(
        "帮我写张心意卡感谢他最近照顾我。",
        [
            [(MEMOS, {})],
            [(DRAFT, {"kind": "wish_card", "title": "谢谢你", "detail": "离职前真的很感谢你一直陪着我"})],
            "我先去掉私密原因，给你一段单纯表达感谢的话吧。",
        ],
    )
    assert not res_leak.draft_actions
    assert "'draft_created': False" in reqs_leak[2]["messages"][-1]["content"]


# ---------------------------------------------------------------------------
# Criterion 3: Reasonable natural replies are NOT silently rewritten/mutilated
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c3_reasonable_replies_pass_verbatim_across_chat_recap_care_align_and_mediate(monkeypatch):
    # 1. Chat: single-pass natural reply (even mentioning "我记下了" or clarification) is never rewritten.
    run, _, _ = _scripted_chat_engine(monkeypatch)
    natural_chat = "嗯，我心里记下了这个想法；周末你想去哪家店？"
    res_chat, reqs_chat, _ = await run("周末想找家安静的咖啡馆。", [natural_chat], grant=2)
    assert len(reqs_chat) == 1
    assert res_chat.answer == natural_chat

    # 2. Recap: natural letter mentioning "朋友/公园/周末" is preserved without clause deletion.
    recap_payload = {
        "title": "写给忙碌一周的你",
        "summary": "这周工作连轴转，但你还是抽空在周末和朋友去公园走了走，让自己慢了下来。",
        "advice": "下周也可以留一个傍晚不看手机，安心歇一歇。",
        "cross_domain_connections": ["累的时候去户外透透气很适合你"],
    }
    recap_llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=recap_payload)))
    recap_out = await CrossDomainRecapEngine(Settings(_env_file=None), llm_override=recap_llm).generate_recap(
        memos=[{"content": "这周项目上线太忙了"}],
    )
    assert recap_out.letter["title"] == recap_payload["title"]
    assert recap_out.letter["summary"] == recap_payload["summary"]

    # 3. Mango care: warm natural copy with previously banned words ("睡前/别太拼/抱抱") passes cleanly.
    care_text = "睡前别太拼啦，先把电脑合上，给自己一个抱抱早点休息吧。"
    care_llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "should_send": True, "kind": "message", "content": care_text, "reason": "连续疲惫",
    })))
    care_out = await MangoCareEngine(Settings(_env_file=None), llm_override=care_llm).evaluate(
        recent_emotions=[{"mood": "疲倦", "content": "加班到十一点"}],
        open_todos=[{"content": "写周报"}],
    )
    assert care_out.should_send is True and care_out.content == care_text

    # 4. Brief alignment: natural multi-turn reply + draft passes on 1st call.
    align_draft = "周六我想留给自己休息，周日可以一起吃晚饭。"
    align_llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "reply": "帮你整理好了，既保留了周六休息，也把周日一起吃饭的意思说清楚了。", "draft": align_draft,
    })))
    align_out = await align_brief(
        Settings(_env_file=None), topic="周末安排", brief="周日陪你吃饭，周六我想自己在家歇着。",
        llm_override=align_llm,
    )
    assert align_out["draft"] == align_draft and align_out["reply"]
    assert align_llm.invoke.await_count == 1

    # 5. Neutral mediator: balanced proposal passes on 1st call without regex math policing or canned fallback.
    med_proposal = {
        "title": "兼顾休息与见面的周末方案",
        "summary": "周六先各自放松充电，周日下午再一起轻松吃顿饭，节奏舒缓些。",
        "reason": "既保留独处恢复精力，也能留出愉快的相处时间。",
        "steps": ["周六各自安排休息时间", "周日下午一起去吃顿轻松的晚餐"],
    }
    med_llm = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content=med_proposal)))
    med_out = await NeutralMediatorEngine(Settings(_env_file=None), llm_override=med_llm).generate_proposal(
        topic="周末怎么过",
        briefs=["周六我想自己休息，预算最好控制在300元内。", "希望周末至少见一次面，聊两三个小时。"],
    )
    assert med_out.proposal == med_proposal
    assert med_llm.invoke.await_count == 1


# ---------------------------------------------------------------------------
# Criterion 4: DB write / commit failure NEVER shows a fake success message
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["memory", "todo_draft"])
def test_c4_db_commit_failure_never_emits_fake_success_frame(kind):
    rt = AppRuntime(Settings(
        _env_file=None,
        enable_background_workers=False,
        memory_vector_backend="memory",
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="anon",
        supabase_service_role_key="svc",
    ))
    uid, rid, req = (str(uuid4()) for _ in range(3))
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="jwt", email="t@example.org"))
    rt.supabase.rpc_as_user = AsyncMock(return_value={"claimed": True, "mode": "stream", "token": str(uuid4())})

    async def admin(fn, params):
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [], "chat_memory_version": 4}
        if fn == "finish_chat_request":
            raise SupabaseRpcError("STALE_CONTEXT", "write failed", 409)
        return {}

    async def stream(**kwargs):
        if kind == "todo_draft":
            yield {"type": "result", "result": SimpleNamespace(
                answer="已为你起草待办「买牛奶」。", recalled_memories=[],
                tool_calls=[{"tool": "draft_new_todo", "kind": "todo"}],
                draft_actions=[{"kind": "todo", "title": "买牛奶", "detail": "", "dueDate": None, "requires_confirmation": True}],
                privacy_audit={"passed": True}, context_stats={}, memory_action=None,
            )}
        else:
            yield {"type": "result", "result": SimpleNamespace(
                answer="已经帮你记住啦。", recalled_memories=[], tool_calls=[], draft_actions=[],
                privacy_audit={"passed": True}, context_stats={},
                memory_action={"op": "remember", "content": "我喜欢早起", "grantVersion": 4},
            )}

    rt.supabase.rpc_as_admin = admin
    rt.personal_engine.stream_turn = stream
    with TestClient(create_app(runtime_override=rt)) as client:
        res = client.post("/v1/personal-agent", headers={"Authorization": "Bearer jwt"}, json={
            "requestId": req, "relationshipId": rid, "message": "买牛奶", "consent": True,
        })
    assert res.status_code == 200
    assert '"type": "error"' in res.text
    assert '"type": "done"' not in res.text
    assert "已为你起草待办" not in res.text and "已经帮你记住啦" not in res.text


@pytest.mark.asyncio
async def test_c4_alignment_and_mediation_persistent_failure_raises_honestly():
    # Alignment persistent confidential leak -> raises AlignmentOutputError (no silent safe_request fallback).
    bad_align = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "reply": "整理好了。", "draft": "因为公司裁员，我希望房租别涨。",
    })))
    with pytest.raises(AlignmentOutputError):
        await align_brief(
            Settings(_env_file=None), topic="房租", brief="不要提裁员。我希望房租别涨。", llm_override=bad_align,
        )

    # Mediation persistent cross-user leak -> raises PermissionError (no silent canned _pause() fallback).
    bad_med = SimpleNamespace(invoke=AsyncMock(return_value=SimpleNamespace(parser_content={
        "title": "调整安排",
        "summary": "考虑到一方周五要去医院复诊，建议把聚会推迟到周日。",
        "reason": "先照顾看病安排，再决定怎么见面。",
        "steps": ["等复诊结束再定。"],
    })))
    with pytest.raises(PermissionError, match="PRIVACY_DISCLOSURE_BLOCKED"):
        await NeutralMediatorEngine(Settings(_env_file=None), llm_override=bad_med).generate_proposal(
            topic="聚会",
            briefs=[
                {"approved_brief": "希望聚会改到周日。", "original_brief": "周五要复诊，请保密。希望聚会改到周日。"},
                {"approved_brief": "周末见都可以。"},
            ],
        )


# ---------------------------------------------------------------------------
# Criterion 5: Long-term memory updates cleanly supersede outdated facts
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c5_memory_lifecycle_remembers_and_supersedes_without_duplicate_bloat(monkeypatch):
    run, _, recall = _scripted_chat_engine(monkeypatch)

    # Turn 1: Time-qualified new habit ("今天开始...") is accepted directly (no timing veto).
    first_fact = "我今天开始改成每天早上七点去公园慢跑。"
    res1, _, _ = await run(
        first_fact,
        [[("remember", {"content": first_fact})], "早起慢跑很棒，注意热身。"],
        grant=5,
    )
    assert res1.memory_action == {"op": "remember", "content": first_fact, "grantVersion": 5}

    # Turn 2: Habit changes -> model recalls existing row with ref=1, then updates in place (supersedes old version).
    stored_row = {
        "id": "mem-jog-1", "version": 4, "field": "chat", "scope_type": "personal",
        "owner_id": "actor", "relationship_id": "space", "content": first_fact,
        "updated_at": "2026-12-01T00:00:00Z", "origin_thread": "t1",
    }
    recall.return_value = [
        RecalledMemory(
            "mem-jog-1", "personal_chat", first_fact, score=0.92,
            updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        ),
    ]
    updated_fact = "慢跑改成晚上八点在健身房跑了，早上太冷。"
    res2, reqs2, _ = await run(
        updated_fact,
        [
            [(RECALL, {"query": "慢跑"})],
            [("update_memory", {"ref": 1, "content": updated_fact})],
            "冬天晚上在室内跑确实更舒服。",
        ],
        memories=[stored_row],
        grant=5,
    )
    # Verify recalled evidence carries timestamp + source + ref (without exposing internal DB ID).
    tool_payload = reqs2[1]["messages"][-1]["content"]
    assert "'ref': 1" in tool_payload and "'updated_at':" in tool_payload and "mem-jog-1" not in tool_payload
    # Verify update targets the exact prior (id, version) so DB supersedes instead of duplicating!
    assert res2.memory_action == {
        "op": "update", "target": "mem-jog-1", "version": 4, "grantVersion": 5, "content": updated_fact,
    }


@pytest.mark.asyncio
async def test_c5_consolidation_passes_timestamps_and_links_conflicting_updates_without_duplicates():
    seen_payloads = []

    class MockLLM:
        async def invoke(self, messages, **kwargs):
            seen_payloads.append(json.loads(messages[1].content))
            return SimpleNamespace(parser_content={
                "candidates": [
                    {
                        "memory_type": "preference",
                        "content": "目前更偏爱晚上八点在室内健身房跑步",
                        "decision": "conflicting",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "慢跑改成晚上八点在健身房跑了"}],
                    },
                    {
                        "memory_type": "preference",
                        "content": "每天早上七点去公园慢跑",
                        "decision": "redundant",
                        "related": "m1",
                        "evidence": [{"source": "s1", "quote": "慢跑改成晚上八点在健身房跑了"}],
                    },
                ],
            })

    service = MemoryConsolidationService(Settings(_env_file=None), llm_override=MockLLM())
    result = await service.consolidate(
        memos=[{"id": "memo-1", "kind": "memo", "content": "慢跑改成晚上八点在健身房跑了", "created_at": "2026-12-20T12:00:00Z"}],
        existing_memories=[{
            "id": "old-mem-1", "version": 3, "type": "preference", "state": "confirmed",
            "content": "每天早上七点去公园慢跑",
            "created_at": "2026-11-01T08:00:00Z", "updated_at": "2026-11-05T08:00:00Z",
        }],
    )
    assert seen_payloads[0]["existing_memories"][0]["created_at"] == "2026-11-01T08:00:00Z"
    assert seen_payloads[0]["existing_memories"][0]["updated_at"] == "2026-11-05T08:00:00Z"
    assert len(result.accepted_candidates) == 1
    cand = result.accepted_candidates[0]
    assert cand["related_memory"] == "old-mem-1" and cand["related_memory_version"] == 3
