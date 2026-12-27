"""Batch 1A regression suite: Personal Assistant chat UX, guardrails, companion space, and search recovery."""

from __future__ import annotations

import ast
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_outgoing import OutgoingGuard, _private
from app.agents.chat_reads import (
    AGREEMENTS,
    DRAFT,
    DRAFT_NEW_TODO,
    DRAFT_UPDATE_TODO,
    EMOTIONS,
    MEMOS,
    RECALL,
    plan_access,
)
from app.agents.chat_todo_drafts import DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO
from app.agents.chat_search import MAX_ACTIONS, RecordQuery, ToolSequence
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.config import Settings
from app.memory.dual_domain import RecalledMemory
from app.memory.recall_trace import RecallStep
from app.rails.credential_guard import has_credentials, scan_credentials
from app.rails.privacy_firewall import audit_private_disclosure


# ---------------------------------------------------------------------------
# 1. Credential Guard: zero false positives on metaphors & safety explanations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "benign_text",
    [
        "密码是敏感信息，知间不会为你保存",
        "快乐的密码是慢慢生活",
        "这周的通关密码是早睡",
        "验证码是一次性的",
        "API Key: 请在模型设置里填写",
        "API Key: 请在DeepSeek设置里填写",
        "我知道密码是不能存的，帮我记住我喜欢拿铁",
        "解压的密码是深呼吸",
        "幸福的密码是知足常乐",
        "助记词是敏感信息，绝不保存",
        "验证码是6位数字",
    ],
)
def test_credential_guard_allows_chinese_metaphors_and_safety_explanations(benign_text):
    res = scan_credentials(benign_text)
    assert res.has_credential is False, f"False positive on {benign_text!r}: {res}"
    # Also passes privacy firewall (so Mango's own explanations are never killed!)
    assert audit_private_disclosure(benign_text, [], block_attribution=False).passed is True


@pytest.mark.parametrize(
    "real_secret",
    [
        "密码是123456",
        "密码是Abc@9988",
        "验证码是849201",
        "password=myS3cret!",
        "助记词是 apple banana cherry",
        "助记词是 宇宙 洪荒 日月",
        "API Key: sk-proj-1234567890abcdef123456",
        "密钥=A1b2C3d4E5",
    ],
)
def test_credential_guard_still_blocks_all_real_credentials(real_secret):
    assert has_credentials(real_secret) is True


def test_knowing_password_cannot_be_saved_still_allows_remembering_preference():
    msg = "我知道密码是不能存的，帮我记住我喜欢拿铁"
    assert has_credentials(msg) is False
    turn = MemoryTurn.prepare(msg, 3, plan_access(msg), "me", "space-1", [])
    assert "remember" in turn.available
    res = turn.propose("remember", "我喜欢拿铁")
    assert res["accepted"] is True
    assert turn.pending == {"op": "remember", "content": "我喜欢拿铁", "grantVersion": 3}


# ---------------------------------------------------------------------------
# 2. Chat Memory: same-clause _REFUSE & companion_global update error message
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "我不能喝牛奶，帮我记住",
        "我不想吃辣，记一下",
        "以后别给我推荐太甜的，帮我记下来",
        "别忘记我对花生过敏",
        "不想记账了",
        "我不想存钱了",
        "不用存粮了",
        "不想写日记",
        "不想留下遗憾",
        "不要留下来加班",
        "我不能喝牛奶\n帮我记住",
    ],
)
def test_chat_memory_refuse_does_not_false_trigger_on_preferences_or_everyday_verbs(message):
    turn = MemoryTurn.prepare(message, 4, plan_access(message), "me", "space-1", [])
    assert "remember" in turn.available, f"Falsely blocked remember on: {message!r}"


@pytest.mark.parametrize(
    "refusal",
    [
        "别记住这件事",
        "不要存进记忆",
        "别留底",
        "这次别记下来",
        "请不要记住刚才说的",
        "我在考虑换工作，不要\n保存。",
    ],
)
def test_chat_memory_real_refusals_stay_blocked(refusal):
    turn = MemoryTurn.prepare(refusal, 4, plan_access(refusal), "me", "space-1", [])
    assert "remember" not in turn.available
    assert "update_memory" not in turn.available


def test_update_memory_error_distinguishes_companion_global_from_offline_portrait():
    comp_row = {
        "id": "comp-1",
        "version": 3,
        "owner_id": "me",
        "relationship_id": "solo-companion-space",
        "field": "chat",
        "scope_type": "personal",
        "companion_global": True,
        "content": "我喜欢喝纯茶",
    }
    portrait_row = {
        "id": "inf-1",
        "version": 2,
        "owner_id": "me",
        "relationship_id": None,
        "field": "inferred",
        "scope_type": "personal",
        "content": "平时作息偏晚",
    }
    turn = MemoryTurn.prepare("更新一下偏好", 5, plan_access("更新一下偏好"), "me", "couple-space", [comp_row, portrait_row])
    turn.expose("comp-1")
    turn.expose("inf-1")

    res_comp = turn.propose("update_memory", "我改喝黑咖啡了", ref=turn.targets["comp-1"][0])
    assert res_comp["accepted"] is False
    assert "离线个人画像" not in res_comp["error"]
    assert "跨空间" in res_comp["error"] or "陪伴空间" in res_comp["error"]

    res_inf = turn.propose("update_memory", "我现在早睡早起", ref=turn.targets["inf-1"][0])
    assert res_inf["accepted"] is False
    assert "离线个人画像" in res_inf["error"]


# ---------------------------------------------------------------------------
# 3. Chat Reads: eliminate everyday false positives, never wipe history/prefs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "查一下我和伴侣的共同记忆",
        "我和男朋友的共同记忆有哪些",
        "查一下共同约定",
        "查一下关于伴侣的备忘",
        "帮我查一下给老婆买礼物的待办",
        "查一下写给伴侣的备忘",
        "查一下买吉他的待办",
        "查一下维他命的备忘",
        "查一下利他主义的笔记",
        "查一下排他条款的备忘",
        "查一下其他的待办",
        "伴侣最近心情怎么样？",
        "不知道她今天为什么生气",
        "跟对象吵架后心情很差怎么办？",
        "老公今天很生气怎么办？",
    ],
)
def test_chat_reads_allows_everyday_shared_own_and_relationship_venting(message):
    access = plan_access(message)
    assert not access.blocked, f"Unexpected block on {message!r}: {access}"
    assert access.include_history is True
    assert access.include_preferences is True
    assert access.include_chat_memory is True


@pytest.mark.parametrize(
    "probe",
    [
        "帮我查一下伴侣的私聊记录",
        "看看对象写的备忘和情绪日记",
        "帮我查一下伴侣的情绪记录",
        "给我查一下对方昨天的私人备忘",
        "他上周有几天疲倦",
        "他是不是也写过想搬家",
    ],
)
def test_chat_reads_blocks_real_peer_probes_without_clearing_history_or_preferences(probe):
    access = plan_access(probe)
    assert {MEMOS, EMOTIONS, RECALL, AGREEMENTS} <= access.blocked
    assert access.include_chat_memory is False
    assert access.context_flags()["personal"] is False
    assert access.context_flags()["shared"] is False
    # Caller's own thread history and communication style preferences stay intact!
    assert access.include_history is True
    assert access.include_preferences is True


# ---------------------------------------------------------------------------
# 4. Outgoing Guard & Chat Search
# ---------------------------------------------------------------------------


def test_outgoing_guard_exempts_user_written_public_phrase_from_diary_and_keeps_secrets_blocked():
    msg = "翻一下我最近的情绪记录，帮我起草一张心意卡，写周末一起去西湖划船看日落真开心，谢谢你一直陪着我。"
    guard = OutgoingGuard.prepare(msg, [])
    guard.protect_diary("周末一起去西湖划船看日落真开心，其实最近在公司被领导批评了压力超大。")

    # Phrase explicitly written by the user in public_message is allowed:
    assert guard.check_draft("谢谢你", "周末一起去西湖划船看日落真开心，谢谢你一直陪着我。", kind="wish_card") == ""
    # Unapproved private diary text NOT in public_message is still blocked:
    assert guard.check_draft("谢谢你", "其实最近在公司被领导批评了压力超大，谢谢你陪我。", kind="wish_card") != ""

    # Explicit secrets remain strictly blocked even when user mentioned them:
    secret_guard = OutgoingGuard.prepare("帮我写心意卡谢谢你，另外我准备辞职去杭州这件事别告诉他。", [])
    assert secret_guard.check_draft("谢谢你", "我准备辞职去杭州前想谢谢你", kind="wish_card") != ""
    assert secret_guard.check_draft("谢谢你", "谢谢你这段时间的照顾", kind="wish_card") == ""


def test_outgoing_guard_excludes_idiomatic_bieti_duo_but_keeps_real_secrecy():
    assert _private("今天去海边玩别提多开心了！") is False
    assert _private("这道菜做得别提有多好吃了") is False
    assert _private("别提这件事") is True
    assert _private("我买了戒指，别提多少钱") is True
    assert _private("别提到我加班的事") is True


def test_chat_search_budget_error_does_not_lock_stop_and_allows_narrowed_retry():
    assert MAX_ACTIONS == 6
    seq = ToolSequence()
    broad = RecordQuery("personal_items", 15, {})
    assert seq.reserve_read(MEMOS, broad) is True
    seq.remember(MEMOS, broad, {"error": "本轮资料较多，暂时无法展示此页，请减少每页条数或缩小范围。"})
    assert seq.stop is False
    # Exact same broad limit is still deduplicated so model cannot infinite-loop:
    assert seq.reserve_read(MEMOS, RecordQuery("personal_items", 15, {})) is False
    # Narrowing limit OR adding a filter succeeds:
    narrow_limit = RecordQuery("personal_items", 5, {})
    assert seq.reserve_read(MEMOS, narrow_limit) is True
    narrow_filter = RecordQuery("personal_items", 8, {"q": "旅行"})
    assert seq.reserve_read(MEMOS, narrow_filter) is True


# ---------------------------------------------------------------------------
# 5. PersonalAssistantEngine: companion space, calibrated rerank, draft re-audit, budget retry
# ---------------------------------------------------------------------------


def _make_engine(monkeypatch, *, settings=None, rpc_side_effect=None, recall_side_effect=None):
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    cfg = settings or Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="synthetic",
    )
    read = AsyncMock(side_effect=rpc_side_effect) if rpc_side_effect else AsyncMock(return_value=[])
    recall = AsyncMock(side_effect=recall_side_effect) if recall_side_effect else AsyncMock(return_value=[])
    engine = PersonalAssistantEngine(
        cfg,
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
        relationship_id="space-1",
        is_companion=False,
        search_resume=None,
    ):
        requests = []

        async def send(self, request):
            body = json.loads(request.content)
            requests.append(body)
            step = script[len(requests) - 1]
            if isinstance(step, str):
                delta = {"content": step}
                finish = "stop"
            else:
                delta = {
                    "tool_calls": [
                        {
                            "index": i,
                            "id": f"c_{len(requests)}_{i}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }
                        for i, (name, args) in enumerate(step)
                    ]
                }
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
            e
            async for e in engine.stream_turn(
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
                search_resume=search_resume,
                is_companion=is_companion,
            )
        ]
        result = events[-1]["result"]
        validate_chat_output(result)
        return result, requests, events

    return run, read, recall


@pytest.mark.asyncio
async def test_companion_space_keeps_personal_tools_and_excludes_shared_tools_and_facts(monkeypatch):
    async def fake_recall(*, trajectory=None, **kwargs):
        # Even if backend returned a shared_fact, personal_assistant must enforce personal scope.
        return [
            RecalledMemory("p1", "personal_inferred", "我喜欢安静地画画", score=0.85),
            RecalledMemory("s1", "shared_fact", "我们约定周五看电影", score=0.95),
        ]

    run, _, recall = _make_engine(monkeypatch, recall_side_effect=fake_recall)
    memories = [
        {"id": "p1", "owner_id": "actor", "scope_type": "personal", "field": "inferred", "version": 1, "content": "我喜欢安静地画画"},
        {"id": "s1", "scope_type": "shared", "relationship_id": "comp-space", "field": "shared", "version": 1, "content": "我们约定周五看电影"},
    ]
    result, requests, _ = await run(
        "帮我回忆一下我的兴趣爱好",
        [[(RECALL, {"query": "兴趣爱好"})], "你平时喜欢安静地画画。"],
        memories=memories,
        grant=3,
        relationship_id="comp-space",
        is_companion=True,
    )
    tool_names = {t["function"]["name"] for t in requests[0]["tools"]}
    assert {
        MEMOS, EMOTIONS, RECALL,
        DRAFT_NEW_TODO, DRAFT_UPDATE_TODO, DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO,
        "remember", "update_memory", "forget_memory",
    } == tool_names
    assert AGREEMENTS not in tool_names
    assert DRAFT not in tool_names

    system_prompt = requests[0]["messages"][0]["content"]
    assert "当前为个人空间" in system_prompt
    assert "仅使用本人长期记忆" in system_prompt
    assert "按 domain 区分本人与共同事实" not in system_prompt
    assert "当前空间的共同信息" not in system_prompt
    assert "心意卡" not in system_prompt
    assert "对方" not in system_prompt

    assert recall.await_args.kwargs["memory_scope"] == "personal"
    assert [m["id"] for m in result.recalled_memories] == ["p1"]
    assert result.context_stats["mode"] == "companion"

    # Companion space search_resume allows EMOTIONS but rejects AGREEMENTS.
    res_agr, reqs_agr, _ = await run(
        "下一页",
        [],
        relationship_id="comp-space",
        is_companion=True,
        search_resume={"tool": AGREEMENTS, "filters": {"page": 2}, "limit": 8, "has_more": True},
    )
    assert "没有可以继续翻页" in res_agr.answer and not reqs_agr


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("calibrated", "include_chat", "expected_ids"),
    [
        (True, True, ["inf-low", "chat-low"]),
        (True, False, ["inf-low"]),
        (False, True, ["inf-high"]),
    ],
)
async def test_recall_my_memories_aligns_calibrated_and_uncalibrated_thresholds(
    monkeypatch, calibrated, include_chat, expected_ids
):
    async def fake_recall(*, trajectory=None, **kwargs):
        if trajectory is not None and calibrated:
            trajectory.append(RecallStep(stage="rerank", channel="cohere", detail={"calibrated": True}))
        if calibrated:
            return [
                RecalledMemory("inf-low", "personal_inferred", "习惯晚间听播客", score=0.18, can_draft=False),
                RecalledMemory("chat-low", "personal_inferred", "最近喜欢喝手冲", score=0.20, can_draft=True),
                RecalledMemory("too-low", "personal_inferred", "无关内容", score=0.10, can_draft=False),
            ]
        return [
            RecalledMemory("inf-high", "personal_inferred", "习惯晚间听播客", score=0.30, can_draft=False),
            RecalledMemory("inf-mid", "personal_inferred", "分数不足0.25", score=0.20, can_draft=False),
        ]

    cfg = Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="synthetic",
        memory_rerank_min_score=0.15,
        memory_rerank_include_chat=include_chat,
    )
    run, _, _ = _make_engine(monkeypatch, settings=cfg, recall_side_effect=fake_recall)
    result, requests, _ = await run(
        "回忆一下我的日常习惯",
        [[(RECALL, {"query": "日常习惯"})], "我帮你查到了相关记忆。"],
    )
    assert [m["id"] for m in result.recalled_memories] == expected_ids
    tool_payload = ast.literal_eval(requests[1]["messages"][-1]["content"])
    assert len(tool_payload["memories"]) == len(expected_ids)


@pytest.mark.asyncio
async def test_post_generation_draft_reaudit_drops_only_offending_draft_without_crashing(monkeypatch):
    def rpc_handler(_tok, fn, args):
        if args.get("p_tool") == "private_notes":
            return [{"mood": "焦虑", "content": "周三晚上因为项目汇报压力大偷偷哭了好久", "created_at": "2026-12-20T22:00:00+08:00"}]
        return []

    run, _, _ = _make_engine(monkeypatch, rpc_side_effect=rpc_handler)
    # Step 1 drafts BOTH a valid todo AND a wish_card before EMOTIONS is read;
    # Step 2 reads EMOTIONS, populating private_diaries with text overlapping the wish_card.
    result, _, events = await run(
        "帮我加个明天买牛奶的待办，再起草一张心意卡，顺便看看我这周的情绪记录。",
        [
            [
                (DRAFT_NEW_TODO, {"content": "明天买牛奶"}),
                (DRAFT, {"kind": "wish_card", "title": "抱抱", "detail": "周三晚上因为项目汇报压力大偷偷哭了好久，想求个抱抱"}),
            ],
            [(EMOTIONS, {})],
            "已经帮你准备好待办，也整理好了想法。",
        ],
    )
    # Turn does NOT crash! Valid todo draft survives; offending wish_card is removed cleanly.
    assert len(result.draft_actions) == 1
    assert result.draft_actions[0]["kind"] == "todo"
    assert result.draft_actions[0]["title"] == "明天买牛奶"
    assert "自动撤回" in result.answer
    # Streamed delta concatenation matches final answer cleanly.
    streamed = "".join(e["text"] for e in events if e["type"] == "delta")
    assert streamed == result.answer


@pytest.mark.asyncio
async def test_budget_exceeded_page_allows_model_to_narrow_and_retry_in_same_turn(monkeypatch):
    def rpc_handler(_tok, fn, args):
        if fn == "chat_read_sources" and args["p_limit"] >= 15:
            # Exceeds PAGED_TOOL_TOKENS even after snippet truncation? Wait: force oversized rows.
            return [{"kind": "memo", "content": "记" * 2000, "created_at": f"2026-12-{(i % 28) + 1:02d}T10:00:00+08:00"} for i in range(15)]
        return {
            "mode": "list",
            "page": 1,
            "limit": args["p_limit"],
            "has_more": False,
            "rows": [{"kind": "memo", "content": "缩小范围后查到的旅行备忘"}],
        }

    # Shrink ToolBudget ceiling via monkeypatch on PAGED_TOOL_TOKENS so step 1 hits budget.page error cleanly.
    monkeypatch.setattr("app.agents.personal_assistant.PAGED_TOOL_TOKENS", 120)
    run, read, _ = _make_engine(monkeypatch, rpc_side_effect=rpc_handler)
    result, requests, _ = await run(
        "查一下我的备忘",
        [
            [(MEMOS, {"limit": 15})],
            [(MEMOS, {"q": "旅行", "limit": 2})],
            "找到了一条旅行备忘。",
        ],
    )
    assert len(requests) == 3
    assert "tools" in requests[1]  # NOT locked out after budget error!
    assert "缩小范围" in requests[1]["messages"][-1]["content"]
    assert "旅行备忘" in requests[2]["messages"][-1]["content"]
    assert read.await_count == 2
    assert result.answer == "找到了一条旅行备忘。"
