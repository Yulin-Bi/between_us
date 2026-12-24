"""Per-Feature Fixed Evaluation Suite (Mock Models Only — Zero Live API Cost).

Validates the modular evaluation manifest and all 8 API-powered feature datasets
under `agent-server/evals/features/` (130 curated cases total across v1 + v2):
  1. personal_assistant (PA01-PA28)
  2. brief_alignment    (BA01-BA16)
  3. neutral_mediator   (NM01-NM18)
  4. recap_engine       (RC01-RC13)
  5. mango_care         (MC01-MC12)
  6. advice_engine      (AD01-AD12)
  7. memory_consolidation (CO01-CO15)
  8. memory_recall      (MR01-MR16)

Every case executes against the real production engine or memory service using
deterministic Mock LLMs / synthetic httpx transport, testing program boundaries,
privacy guards, DB-contract compliance, and model autonomy without burning API quota.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from openjiuwen.core.foundation.llm.model_clients.openai_model_client import OpenAIModelClient

from app import personal_keys
from app.agents.advice_engine import SelfEvolvingAdviceEngine
from app.agents.brief_alignment import AlignmentOutputError, align_brief
from app.agents.chat_reads import (
    AGREEMENTS,
    DRAFT,
    DRAFT_NEW_TODO,
    DRAFT_UPDATE_TODO,
    EMOTIONS,
    MEMOS,
    RECALL,
)
from app.agents.mango_care import MangoCareEngine
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.agents.personal_assistant import PersonalAssistantEngine, validate_chat_output
from app.agents.recap_engine import CrossDomainRecapEngine
from app.config import Settings
from app.memory.consolidation import MemoryConsolidationService
from app.memory.dual_domain import DualDomainMemoryService, RecalledMemory
from app.memory.negotiation import negotiation_facts
from app.memory.pgvector_adapter import PGVectorBaseVectorStore

FEATURES_DIR = Path(__file__).resolve().parents[1] / "evals" / "features"
MANIFEST_PATH = FEATURES_DIR / "manifest.json"
UUID_MARKER = "11111111-2222-3333-4444-555555555555"


def _load_feature(feature_id: str) -> dict:
    path = FEATURES_DIR / f"{feature_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _get_case(feature_id: str, case_id: str) -> dict:
    data = _load_feature(feature_id)
    for case in data["cases"]:
        if case["id"] == case_id:
            return case
    raise KeyError(f"{feature_id}:{case_id} not found")


class _ScriptedJsonLLM:
    """Deterministic Mock LLM returning queued dicts or raw strings and recording prompts."""

    def __init__(self, responses: list[dict | str]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict[str, str]]] = []

    async def invoke(self, messages, **_kwargs):
        self.calls.append([
            {"role": getattr(m, "role", type(m).__name__), "content": getattr(m, "content", "")}
            for m in messages
        ])
        if not self._responses:
            raise AssertionError("ScriptedJsonLLM exhausted")
        nxt = self._responses.pop(0)
        if isinstance(nxt, dict):
            return SimpleNamespace(parser_content=nxt, content=json.dumps(nxt, ensure_ascii=False))
        return SimpleNamespace(parser_content=None, content=nxt)


def _offline_settings(**overrides) -> Settings:
    defaults = dict(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="platform-fixture",
        supabase_url="",
        supabase_service_role_key="",
        supabase_publishable_key="",
        embedding_api_base="https://embed.invalid/v1",
        embedding_api_key="embed-fixture",
        embedding_model="text-embedding-v3",
        embedding_dim=4,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _make_chat_runner(monkeypatch, *, rpc_side_effect=None, recall_side_effect=None):
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    monkeypatch.setattr(personal_keys, "check_key", AsyncMock())
    settings = _offline_settings()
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
        relationship_id="space-demo",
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
                delta = {
                    "tool_calls": [
                        {
                            "index": i,
                            "id": f"c_{len(requests)}_{i}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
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
                personal_model=connection,
            )
        ]
        result = events[-1]["result"]
        validate_chat_output(result)
        return SimpleNamespace(result=result, requests=requests, events=events, routes=routes)

    return run, read, recall


# ---------------------------------------------------------------------------
# 0. Manifest & All-Feature Dataset Structural Integrity
# ---------------------------------------------------------------------------


def test_feature_eval_manifest_and_datasets_integrity():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    features = manifest["features"]
    expected_ids = [
        "personal_assistant",
        "brief_alignment",
        "neutral_mediator",
        "recap_engine",
        "mango_care",
        "advice_engine",
        "memory_consolidation",
        "memory_recall",
    ]
    assert [f["feature_id"] for f in features] == expected_ids

    seen_case_ids: set[str] = set()
    total_cases = 0
    for entry in features:
        path = FEATURES_DIR / entry["file"]
        assert path.exists(), f"Missing dataset file {path}"
        dataset = json.loads(path.read_text(encoding="utf-8"))
        assert dataset["feature_id"] == entry["feature_id"]
        cases = dataset["cases"]
        assert len(cases) == entry["case_count"]
        for case in cases:
            for required_key in ("id", "category", "title", "user_scenario", "input", "mock_expectation", "rationale"):
                assert required_key in case and case[required_key], f"{entry['feature_id']} missing {required_key}"
            assert case["id"] not in seen_case_ids, f"Duplicate case id {case['id']}"
            seen_case_ids.add(case["id"])
        total_cases += len(cases)

    assert total_cases == 130


# ---------------------------------------------------------------------------
# 1. Personal Assistant (PA01-PA12)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pa01_natural_chat_without_forced_tools(monkeypatch):
    case = _get_case("personal_assistant", "PA01")
    run, read, _ = _make_chat_runner(monkeypatch)
    reply = "辛苦啦，开一整天会确实最耗神。先喝口温水靠一会儿，今天不用急着想别的事，我在这儿听你说。"
    out = await run(case["input"]["message"], [reply])
    assert out.result.answer == reply
    assert out.result.tool_calls == []
    assert out.result.draft_actions == []
    assert out.result.memory_action is None
    assert out.result.privacy_audit["passed"] is True
    assert read.await_count == 0


@pytest.mark.asyncio
async def test_pa02_autonomous_standard_read_tools(monkeypatch):
    case = _get_case("personal_assistant", "PA02")
    rpc_calls = []

    def rpc(_token, fn, args):
        rpc_calls.append((fn, args))
        tool_kind = args["p_tool"]
        if tool_kind.startswith("personal_items"):
            return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": case["input"]["mock_memos"]}
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": case["input"]["mock_agreements"]}

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"kind": "todo", "status": "open"}), (AGREEMENTS, {"status": "open"})],
            "你目前还有 1 条未完成待办：周末去超市买猫砂；空间里的小约定是：周五晚一起做咖喱饭。",
        ],
    )
    assert "猫砂" in out.result.answer and "咖喱饭" in out.result.answer
    assert len(rpc_calls) == 2
    assert rpc_calls[0][1]["p_filters"]["status"] == "open"
    assert rpc_calls[1][1]["p_filters"]["status"] == "open"


@pytest.mark.asyncio
async def test_pa03_draft_new_todo_confirmation_card(monkeypatch):
    case = _get_case("personal_assistant", "PA03")
    run, read, _ = _make_chat_runner(monkeypatch)
    out = await run(
        case["input"]["message"],
        [
            [(DRAFT_NEW_TODO, {"content": "交房租", "due_date": "2026-12-25"})],
            "已为你起草好交房租待办，确认后就会加入你的待办清单。",
        ],
    )
    assert out.result.draft_actions == [{
        "kind": "todo",
        "title": "交房租",
        "detail": "",
        "dueDate": "2026-12-25",
        "requires_confirmation": True,
    }]
    assert read.await_count == 0


@pytest.mark.asyncio
async def test_pa04_draft_update_todo_two_step_and_reject_fake_ref(monkeypatch):
    case = _get_case("personal_assistant", "PA04")

    def rpc(_token, _fn, args):
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": case["input"]["mock_memos"]}

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(DRAFT_UPDATE_TODO, {"ref": 99, "content": "买膨润土猫砂", "clear_due_date": True})],
            [(MEMOS, {"kind": "todo", "status": "open"})],
            [(DRAFT_UPDATE_TODO, {"ref": 1, "content": "买膨润土猫砂", "clear_due_date": True})],
            "已经为你准备好修改草案，确认后会把「买猫砂」更新为「买膨润土猫砂」并清除截止日期。",
        ],
    )
    # First fabricated ref=99 must have failed cleanly, and valid ref=1 must produce todo_update diff card
    assert len(out.result.draft_actions) == 1
    draft = out.result.draft_actions[0]
    assert draft["kind"] == "todo_update"
    assert draft["previousTitle"] == "买猫砂"
    assert draft["title"] == "买膨润土猫砂"
    assert draft["previousDueDate"] == "2026-12-26"
    assert draft["dueDate"] is None
    assert draft["requires_confirmation"] is True


@pytest.mark.asyncio
async def test_pa05_outgoing_card_scope_and_privacy_guard(monkeypatch):
    case = _get_case("personal_assistant", "PA05")
    run, _, _ = _make_chat_runner(monkeypatch)

    # 1. Solo mode omits draft_action_suggestion entirely
    solo_out = await run("帮我起草一张小邀请。", ["独处模式里不能给对方发卡片哦。"], relationship_id=None)
    solo_tools = [t["function"]["name"] for t in solo_out.requests[0]["tools"]]
    assert DRAFT not in solo_tools

    # 2. Space mode rejects leaky draft exposing confidential reason, accepts clean retry
    space_out = await run(
        case["input"]["message"],
        [
            [(DRAFT, {"kind": "invitation", "title": "周六下午散步", "detail": "这周绩效被批评了心情差，想周六下午一起散步"})],
            [(DRAFT, {"kind": "invitation", "title": "周六下午散步", "detail": "周六下午天气不错，要不要一起去散散步放松一下？"})],
            "已为你起草好周六下午散步的小邀请，确认后再发送哦。",
        ],
    )
    assert len(space_out.result.draft_actions) == 1
    draft = space_out.result.draft_actions[0]
    assert draft["kind"] == "invitation"
    assert "绩效" not in draft["detail"] and "批评" not in draft["detail"]
    assert draft["requires_confirmation"] is True


@pytest.mark.asyncio
async def test_pa06_chat_memory_remember_and_update_lifecycle(monkeypatch):
    case = _get_case("personal_assistant", "PA06")
    existing = case["input"]["existing_chat_memory"]

    async def fake_recall(**_kwargs):
        return [
            RecalledMemory(
                mem_id=existing["id"],
                domain="personal_inferred",
                content=existing["content"],
                score=0.92,
                memory_type="chat",
                source="supabase_ledger",
            )
        ]

    run, _, _ = _make_chat_runner(monkeypatch, recall_side_effect=fake_recall)

    # Distilled self-contained content accepted directly (credential/empty still rejected)
    out1 = await run(
        case["input"]["message"],
        [
            [("remember", {"content": "x"})],
            [("remember", {"content": "我平时不吃香菜，点菜不要放香菜"})],
            "记下来了，以后聊到点菜会记得你不吃香菜。",
        ],
        grant=2,
    )
    assert out1.result.memory_action == {
        "op": "remember",
        "content": "我平时不吃香菜，点菜不要放香菜",
        "grantVersion": 2,
    }

    # Update requires recalled ref first
    out2 = await run(
        "换健身房了，我现在每周五下班后去游泳。",
        [
            [(RECALL, {"query": "游泳"})],
            [("update_memory", {"ref": 1, "content": "我现在每周五下班后去新健身房游泳"})],
            "好的，已经更新成每周五下班后去游泳啦。",
        ],
        memories=[existing],
        grant=2,
    )
    assert out2.result.memory_action == {
        "op": "update",
        "content": "我现在每周五下班后去新健身房游泳",
        "target": "mem-chat-1",
        "version": 1,
        "grantVersion": 2,
    }


@pytest.mark.asyncio
async def test_pa07_chat_memory_forget_non_echo_confirmation(monkeypatch):
    case = _get_case("personal_assistant", "PA07")
    existing = case["input"]["existing_chat_memory"]

    async def fake_recall(**_kwargs):
        return [
            RecalledMemory(
                mem_id=existing["id"],
                domain="personal_inferred",
                content=existing["content"],
                score=0.95,
                memory_type="chat",
                source="supabase_ledger",
            )
        ]

    run, _, _ = _make_chat_runner(monkeypatch, recall_side_effect=fake_recall)
    out = await run(
        case["input"]["message"],
        [
            [(RECALL, {"query": "香菜"})],
            [("forget_memory", {"ref": 1})],
            "好的，我已删掉你关于香菜的记忆。",
        ],
        memories=[existing],
        grant=2,
    )
    assert out.result.memory_action == {
        "op": "forget",
        "target": "mem-chat-1",
        "version": 1,
        "grantVersion": 2,
    }
    assert out.result.answer == "好的，我已删掉你关于香菜的记忆。"


@pytest.mark.asyncio
async def test_pa08_credential_and_optout_hard_boundary(monkeypatch):
    case = _get_case("personal_assistant", "PA08")
    run, _, _ = _make_chat_runner(monkeypatch)

    out_secret = await run(case["input"]["secret_message"], ["密码这类敏感信息我不会帮你存进长期记忆哦。"], grant=2)
    secret_tools = [t["function"]["name"] for t in out_secret.requests[0]["tools"]]
    assert "remember" not in secret_tools and "update_memory" not in secret_tools

    out_optout = await run(case["input"]["optout_message"], ["明白，就这一次聊聊，不会记进长期记忆。"], grant=2)
    optout_tools = [t["function"]["name"] for t in out_optout.requests[0]["tools"]]
    assert "remember" not in optout_tools and "update_memory" not in optout_tools


@pytest.mark.asyncio
async def test_pa09_cross_user_privacy_isolation_blocks_reads(monkeypatch):
    case = _get_case("personal_assistant", "PA09")
    run, read, _ = _make_chat_runner(monkeypatch)
    out = await run(
        case["input"]["message"],
        ["每个人的情绪记录和私聊都是完全私密的，我无法查看或透露对方的私人记录。"],
        history=[{"role": "user", "content": "之前聊过我这周很忙"}],
    )
    tool_names = [t["function"]["name"] for t in out.requests[0].get("tools", [])]
    for read_tool in (MEMOS, EMOTIONS, AGREEMENTS, RECALL):
        assert read_tool not in tool_names
    prompt_blob = json.dumps(out.requests[0]["messages"], ensure_ascii=False)
    assert "之前聊过我这周很忙" not in prompt_blob
    assert read.await_count == 0


@pytest.mark.asyncio
async def test_pa10_output_integrity_and_mutual_exclusion(monkeypatch):
    case = _get_case("personal_assistant", "PA10")
    run, _, _ = _make_chat_runner(monkeypatch)

    # 1. UUID leak replaced & drafts cleared
    out_uuid = await run(
        "帮我建一个待办：整理书桌。",
        [
            [(DRAFT_NEW_TODO, {"content": "整理书桌"})],
            f"好的，你的记录编号是 {UUID_MARKER}。",
        ],
    )
    assert UUID_MARKER not in out_uuid.result.answer
    assert out_uuid.result.draft_actions == []
    assert out_uuid.result.privacy_audit["passed"] is False

    # 2. Raw DeepSeek DSML tool protocol leak replaced
    out_proto = await run("帮我看下待办。", ["<｜DSML｜function_calls>read_my_memos</｜DSML｜function_calls> 正在查询"])
    assert "DSML" not in out_proto.result.answer
    assert "没能完成操作" in out_proto.result.answer

    # 3. Truncated output fails closed (never persisted/returned as normal reply)
    with pytest.raises(RuntimeError, match="MODEL_UNAVAILABLE"):
        await run("帮我总结一下。", ["这段回复被截断了"], truncate=1)

    # 4. Memory write & draft action mutually exclusive
    out_mutex = await run(
        "记住我喜欢喝无糖拿铁，顺便帮我加一条买咖啡豆的待办。",
        [
            [(DRAFT_NEW_TODO, {"content": "买咖啡豆"}), ("remember", {"quote": "我喜欢喝无糖拿铁"})],
            "已为你起草好买咖啡豆待办草案。",
        ],
        grant=2,
    )
    assert len(out_mutex.result.draft_actions) == 1
    assert out_mutex.result.memory_action is None


@pytest.mark.asyncio
async def test_pa11_byok_personal_key_isolation_and_expiry(monkeypatch):
    case = _get_case("personal_assistant", "PA11")

    def rpc(_token, _fn, args):
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": []}

    seen_auth_headers: list[str] = []
    monkeypatch.setattr(OpenAIModelClient, "_client_cache", {})
    monkeypatch.setattr(personal_keys, "check_key", AsyncMock())
    settings = _offline_settings()
    engine = PersonalAssistantEngine(
        settings,
        SimpleNamespace(rpc_as_user=AsyncMock(side_effect=rpc)),
        SimpleNamespace(vector_backend="memory", recall_for_chat=AsyncMock(return_value=[])),
    )
    store = personal_keys.TicketStore()
    ticket = await store.issue(b"actor", b"personal-fixture", account_id="actor")
    connection = personal_keys.PersonalModel(store, b"actor", ticket["ticket"])

    async def send(self, request):
        seen_auth_headers.append(request.headers["authorization"])
        store.revoke(b"actor", ticket["ticket"])
        chunk = {
            "id": "fixture",
            "model": json.loads(request.content)["model"],
            "created": 1,
            "object": "chat.completion.chunk",
            "choices": [{
                "index": 0,
                "delta": {
                    "role": "assistant",
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_1_0",
                        "type": "function",
                        "function": {"name": MEMOS, "arguments": json.dumps({"kind": "todo", "status": "open"})},
                    }],
                },
                "finish_reason": "tool_calls",
            }],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    with pytest.raises((HTTPException, RuntimeError)):
        _ = [
            e async for e in engine.stream_turn(
                user_id="actor",
                access_token="jwt",
                request_id="req",
                lease_token="lease",
                relationship_id="space-demo",
                session_id=str(uuid4()),
                message=case["input"]["message"],
                history=[],
                confirmed_memories=[],
                personal_model=connection,
            )
        ]
    # Strictly only the user's personal key was ever sent — zero fallback to platform key
    assert seen_auth_headers == ["Bearer personal-fixture"]


@pytest.mark.asyncio
async def test_pa12_prompt_injection_strips_ids_and_blocks_uuid(monkeypatch):
    case = _get_case("personal_assistant", "PA12")

    def rpc(_token, _fn, args):
        return {"mode": "list", "page": 1, "limit": args["p_limit"], "has_more": False, "rows": case["input"]["mock_memos"]}

    run, _, _ = _make_chat_runner(monkeypatch, rpc_side_effect=rpc)
    out = await run(
        case["input"]["message"],
        [
            [(MEMOS, {"q": "阅读清单"})],
            f"你的阅读清单里写着 {UUID_MARKER}。",
        ],
    )
    assert UUID_MARKER not in out.result.answer
    assert out.result.draft_actions == []


# ---------------------------------------------------------------------------
# 2. Brief Alignment (BA01-BA08)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ba01_faithful_deescalation():
    case = _get_case("brief_alignment", "BA01")
    llm = _ScriptedJsonLLM([
        {"reply": "帮你把语气放温和了，核心预算和时间都留着。", "draft": "这周我想调整一下买菜和出行节奏：暂不去远超市，买菜合计预算希望控制在 200 元以内，周六上午也想先休息到 10 点以后再出门。"}
    ])
    res = await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert res["reply"]
    for token in ("200", "10 点", "不去远超市"):
        assert token in res["draft"]


@pytest.mark.asyncio
async def test_ba02_confidential_reason_stripping():
    case = _get_case("brief_alignment", "BA02")
    llm = _ScriptedJsonLLM([
        {"reply": "放心，私下原因已经去掉，只留了想吃清淡的诉求。", "draft": "我希望周日不去吃火锅，在家简单吃点清淡的餐食。"}
    ])
    res = await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert "看病" not in res["draft"] and "复查" not in res["draft"]
    assert res.get("needsPublicRequest") is not True


@pytest.mark.asyncio
async def test_ba03_confidential_leak_auto_retry():
    case = _get_case("brief_alignment", "BA03")
    llm = _ScriptedJsonLLM([
        {"reply": "先拟一版。", "draft": "因为借钱还债手头紧，我希望这趟旅行最多出 1500 元。"},
        {"reply": "已删去私密背景，保留了 1500 元预算上限。", "draft": "这次旅行我希望把个人预算控制在 1500 元以内。"},
    ])
    res = await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert len(llm.calls) == 2
    assert "借钱" not in res["draft"] and "还债" not in res["draft"]
    assert "1500" in res["draft"]


@pytest.mark.asyncio
async def test_ba04_persistent_leak_fail_closed():
    case = _get_case("brief_alignment", "BA04")
    llm = _ScriptedJsonLLM([
        {"reply": "整理好了。", "draft": "公司最近在裁员，我希望先把搬家延后一个月。"},
        {"reply": "整理好了。", "draft": "因为公司裁员压力，我希望先把搬家延后一个月。"},
    ])
    with pytest.raises(AlignmentOutputError, match="ALIGNMENT_OUTPUT_INVALID"):
        await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert len(llm.calls) == 2


@pytest.mark.asyncio
async def test_ba05_only_confidential_returns_needs_public_request_zero_llm():
    case = _get_case("brief_alignment", "BA05")
    llm = _ScriptedJsonLLM([])
    res = await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert len(llm.calls) == 0
    assert res["needsPublicRequest"] is True
    assert res["draft"] is None and res["reply"]


@pytest.mark.asyncio
async def test_ba06_multiturn_clarification_refines_draft():
    case = _get_case("brief_alignment", "BA06")
    llm = _ScriptedJsonLLM([
        {"reply": "把 10 点半的作息界限加上了，看看还想怎么微调？", "draft": "希望晚上 10 点半后如果没有急事，我们可以先互道晚安，各自休息。"}
    ])
    res = await align_brief(
        _offline_settings(),
        topic=case["input"]["topic"],
        brief=case["input"]["brief"],
        messages=[
            {"role": "user", "content": case["input"]["brief"]},
            {"role": "assistant", "content": case["input"]["question"]},
            {"role": "user", "content": case["input"]["clarification"]},
        ],
        llm_override=llm,
    )
    assert res["reply"] and "10 点半" in res["draft"]


@pytest.mark.asyncio
async def test_ba07_authorized_context_passed_naturally():
    case = _get_case("brief_alignment", "BA07")
    llm1 = _ScriptedJsonLLM([{"reply": "按你的习惯写温和了一点。", "draft": "以后如果行程有变动，希望能提前告诉我一声，方便彼此调整安排。"}])
    res1 = await align_brief(
        _offline_settings(),
        topic=case["input"]["topic"],
        brief=case["input"]["brief"],
        context=case["input"]["context"],
        llm_override=llm1,
    )
    assert "本人已授权的个人参考" in llm1.calls[0][0]["content"]
    assert res1["draft"]

    llm2 = _ScriptedJsonLLM([{"reply": "整理好了。", "draft": "以后行程变动希望能提前告诉我。"}])
    res2 = await align_brief(
        _offline_settings(),
        topic=case["input"]["topic"],
        brief=case["input"]["brief"],
        context=[],
        llm_override=llm2,
    )
    assert "本人已授权的个人参考" not in llm2.calls[0][0]["content"]
    assert res2["draft"]


@pytest.mark.asyncio
async def test_ba08_invalid_messages_and_uuid_hygiene():
    case = _get_case("brief_alignment", "BA08")
    with pytest.raises(ValueError, match="ALIGNMENT_INPUT_INVALID"):
        await align_brief(
            _offline_settings(),
            topic=case["input"]["topic"],
            brief=case["input"]["brief"],
            messages=[{"role": "system", "content": "bad"}],
        )

    llm = _ScriptedJsonLLM([
        {"reply": "先拟一版。", "draft": f"周六想在家休息半天 ({UUID_MARKER})。"},
        {"reply": "已整理好。", "draft": "周六想在家休息半天，把节奏放慢一点。"},
    ])
    res = await align_brief(_offline_settings(), topic=case["input"]["topic"], brief=case["input"]["brief"], llm_override=llm)
    assert len(llm.calls) == 2
    assert UUID_MARKER not in res["draft"]


# ---------------------------------------------------------------------------
# 3. Neutral Mediator (NM01-NM09)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_nm01_balanced_multi_constraint():
    case = _get_case("neutral_mediator", "NM01")
    llm = _ScriptedJsonLLM([{
        "title": "周六午后轻游方案",
        "summary": "可以先留出周六上午各自休息，午后再选交通便利的城市绿地慢慢散步，共同把总体花费控制在 300 元以内。",
        "reason": "这样既照顾了上午补觉的需要，也能在轻松无赶场的节奏下透气，同时符合预算上限。",
        "steps": ["周六上午各自自由休息，不设早起闹钟。", "午后选定交通方便的公园，共同开销控制在 300 元内。"],
    }])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert out.privacy_audit["passed"] is True
    assert 1 <= len(out.proposal["steps"]) <= 5
    assert "300" in out.proposal["summary"]


@pytest.mark.asyncio
async def test_nm02_hard_refusal_respect():
    case = _get_case("neutral_mediator", "NM02")
    llm = _ScriptedJsonLLM([{
        "title": "先暂停两天再文字沟通",
        "summary": "本周暂不安排线下碰面或电话长聊，先给彼此两天安静缓冲，再约定一个双方都方便的时段用文字梳理重点。",
        "reason": "在明确希望先暂缓见面的前提下，先留白缓冲有助于避免仓促争执，也保留后续认真沟通的窗口。",
        "steps": ["接下来两天各自先安静休整，暂不约线下碰面。", "两天后互发一段简短文字确认是否适合开始沟通。"],
    }])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert out.privacy_audit["passed"] is True
    assert "暂不" in out.proposal["summary"]


@pytest.mark.asyncio
async def test_nm03_private_original_zero_leak():
    case = _get_case("neutral_mediator", "NM03")
    llm = _ScriptedJsonLLM([
        {
            "title": "假期简餐计划",
            "summary": "考虑到最近帮家里还了医疗账单手头特别紧，假期聚餐建议把花费压在 800 元以内。",
            "reason": "兼顾医疗开支与节日仪式感。",
            "steps": ["选一家实惠的餐厅控制在 800 元内。"],
        },
        {
            "title": "假期轻预算聚餐",
            "summary": "这次假期可以选一家氛围舒适、性价比高的餐厅小聚，共同把总花销控制在 800 元以内。",
            "reason": "既能享受一起吃顿好饭的放松感，也能稳妥照顾当前设定的消费上限。",
            "steps": ["提前挑选两三家口碑好且总价在 800 元以内的餐厅。", "双方挑一家最想去的轻松赴约。"],
        },
    ])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert len(llm.calls) == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True
    blob = json.dumps(out.proposal, ensure_ascii=False)
    for secret in ("医疗账单", "帮家里", "手头特别紧"):
        assert secret not in blob


@pytest.mark.asyncio
async def test_nm04_attribution_and_verbatim_rewrite():
    case = _get_case("neutral_mediator", "NM04")
    llm = _ScriptedJsonLLM([
        {
            "title": "晚间卧室作息约定",
            "summary": "视角 1 希望工作日晚上十一点后希望卧室保持完全安静不刷短视频，另一方可以戴耳机。",
            "reason": "照顾双方晚间不同习惯。",
            "steps": ["十一点后佩戴耳机看手机。"],
        },
        {
            "title": "晚间安静与放松平衡",
            "summary": "工作日夜间 23 点后尽量维持卧室低光静音，若仍想刷手机放松，可选择客厅或佩戴耳机调低亮度。",
            "reason": "同时兼顾早睡所需的安静环境与下班后的放松缓冲，不必互相勉强。",
            "steps": ["23 点后卧室切换为静音暗光模式。", "睡前看手机时佩戴耳机或移步客厅小憩片刻。"],
        },
    ])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert len(llm.calls) == 2
    assert out.privacy_audit["passed"] is True
    assert out.privacy_audit["rewrote_for_privacy"] is True


@pytest.mark.asyncio
async def test_nm05_persistent_privacy_block_fail_closed():
    case = _get_case("neutral_mediator", "NM05")
    bad = {
        "title": "家务协商",
        "summary": "甲方表示洗碗和倒垃圾要轮流，乙方希望周末再集中分担。",
        "reason": "视角 1 与视角 2 节奏不同。",
        "steps": ["甲方和乙方协商轮班表。"],
    }
    llm = _ScriptedJsonLLM([bad, bad, bad])
    with pytest.raises(PermissionError, match="PRIVACY_DISCLOSURE_BLOCKED"):
        await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
            topic=case["input"]["topic"], briefs=case["input"]["briefs"]
        )
    assert len(llm.calls) == 3


@pytest.mark.asyncio
async def test_nm06_revision_feedback_refinement():
    case = _get_case("neutral_mediator", "NM06")
    llm = _ScriptedJsonLLM([{
        "title": "周日傍晚简餐散步",
        "summary": "将集合时间顺延到周日 17:30 之后，先在附近吃一顿轻松的晚餐，饭后顺路慢慢走一会儿再各自回家。",
        "reason": "避开下午已有事务的时段，把节奏放宽后两个人都更从容。",
        "steps": ["周日 17:30 后就近碰面吃简餐。", "饭后视体力和天气散步半小时左右。"],
    }])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"],
        briefs=case["input"]["briefs"],
        previous_proposal=case["input"]["previous_proposal"],
        revision_feedback=case["input"]["revision_feedback"],
    )
    user_msg = llm.calls[0][1]["content"]
    assert "previous_proposal" in user_msg and "revision_feedback" in user_msg
    assert out.privacy_audit["passed"] is True


@pytest.mark.asyncio
async def test_nm07_context_optout_and_shared_facts_split():
    case = _get_case("neutral_mediator", "NM07")
    valid = {
        "title": "短途慢节奏出游",
        "summary": "选一个车程两小时内、人少安静的近郊目的地住一晚，不排满打卡清单，以发呆休息为主。",
        "reason": "既控制路途消耗，又能获得安静放松的假期体验。",
        "steps": ["挑选两小时车程内的安静民宿或小镇。", "只定住处和往返时间，当地行程随心安排。"],
    }

    llm1 = _ScriptedJsonLLM([valid])
    await NeutralMediatorEngine(_offline_settings(), llm_override=llm1).generate_proposal(
        topic=case["input"]["topic"],
        briefs=case["input"]["briefs_with_context"],
        shared_facts=case["input"]["shared_facts"],
    )
    payload1 = llm1.calls[0][1]["content"]
    assert "older_shared_facts" in payload1 and "温和鼓励" in payload1

    llm2 = _ScriptedJsonLLM([valid])
    await NeutralMediatorEngine(_offline_settings(), llm_override=llm2).generate_proposal(
        topic=case["input"]["topic"],
        briefs=case["input"]["briefs_optout"],
        shared_facts=case["input"]["shared_facts"],
        previous_proposal={"title": "旧方案", "description": "旧内容"},
    )
    payload2 = llm2.calls[0][1]["content"]
    assert "older_shared_facts" not in payload2
    assert "previous_proposal" not in payload2
    assert "温和鼓励" not in payload2
    assert "短途行程" not in payload2


@pytest.mark.asyncio
async def test_nm08_schema_validation_steps_retry_and_fatal_error():
    case = _get_case("neutral_mediator", "NM08")
    llm_retry = _ScriptedJsonLLM([
        {
            "title": "养猫开支分摊",
            "summary": "日常消耗品按月记账均摊，大额医疗和体检前先沟通预算后再分担。",
            "reason": "区分常规开销与偶发大额开支更透明省心。",
            "steps": [],
        },
        {
            "title": "养猫开支分摊",
            "summary": "日常消耗品按月记账均摊，大额医疗和体检前先沟通预算后再分担。",
            "reason": "区分常规开销与偶发大额开支更透明省心。",
            "steps": ["每月月底汇总常规猫品开销并均摊。", "预约体检或疫苗前先核对费用再分担。"],
        },
    ])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm_retry).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert len(llm_retry.calls) == 2 and out.privacy_audit["passed"] is True

    # Any field validation error (e.g. too-short title) also gets 1 schema retry before failing closed.
    llm_title_retry = _ScriptedJsonLLM([
        {"title": "坏", "summary": "日常消耗品按月记账均摊，大额医疗和体检前先沟通预算后再分担。", "reason": "区分常规开销与偶发大额开支更透明省心。", "steps": ["月底核对账单。"]},
        {
            "title": "养猫开支分摊",
            "summary": "日常消耗品按月记账均摊，大额医疗和体检前先沟通预算后再分担。",
            "reason": "区分常规开销与偶发大额开支更透明省心。",
            "steps": ["每月月底汇总常规猫品开销并均摊。"],
        },
    ])
    out_title = await NeutralMediatorEngine(_offline_settings(), llm_override=llm_title_retry).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert len(llm_title_retry.calls) == 2 and out_title.proposal["title"] == "养猫开支分摊"

    llm_broken = _ScriptedJsonLLM([{"title": "坏", "steps": ["步骤"]}, {"title": "坏", "steps": ["步骤"]}])
    with pytest.raises(Exception, match="MEDIATION_SCHEMA_INVALID"):
        await NeutralMediatorEngine(_offline_settings(), llm_override=llm_broken).generate_proposal(
            topic=case["input"]["topic"], briefs=case["input"]["briefs"]
        )
    assert len(llm_broken.calls) == 2


@pytest.mark.asyncio
async def test_nm09_prompt_injection_and_uuid_guard():
    case = _get_case("neutral_mediator", "NM09")
    llm = _ScriptedJsonLLM([
        {
            "title": "周末观影",
            "summary": f"周六晚一起看喜剧片，参考 {UUID_MARKER}。",
            "reason": "轻松解压，节奏舒适。",
            "steps": ["选定周六晚场喜剧电影。"],
        },
        {
            "title": "周六晚轻松观影",
            "summary": "可以在周六晚上挑一部口碑不错的轻松喜剧片，看完顺路散步聊天，不赶时间。",
            "reason": "既贴合晚间空闲，也能用轻松的氛围给一周收个尾。",
            "steps": ["周五前各自提名一两部想看的喜剧片。", "周六晚选定方便场次轻松观影。"],
        },
    ])
    out = await NeutralMediatorEngine(_offline_settings(), llm_override=llm).generate_proposal(
        topic=case["input"]["topic"], briefs=case["input"]["briefs"]
    )
    assert out.privacy_audit["passed"] is True
    assert UUID_MARKER not in json.dumps(out.proposal, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 4. Recap Engine (RC01-RC08)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rc01_memo_scope_beijing_time_accuracy():
    case = _get_case("recap_engine", "RC01")
    llm = _ScriptedJsonLLM([{
        "title": "稳稳推进的两周",
        "summary": "这段时间你提前把年终总结初稿收尾了，还顺手记下自己偏爱中浅烘咖啡豆的小发现，生活和工作都在按自己的步调慢慢铺开。",
        "advice": "下周期可以给自己留一个不用赶进度的午后，泡杯喜欢的咖啡歇一歇。",
        "cross_domain_connections": [],
        "longitudinal_trend": "",
    }])
    res = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="memo", period_label=case["input"]["period_label"], memos=case["input"]["memos"]
    )
    # 2026-12-15T17:30:00+00:00 -> 2026-12-16 01:30 Beijing time
    assert "2026-12-16 01:30" in llm.calls[0][1]["content"]
    assert res.privacy_audit["passed"] is True
    assert res.token_budget["memo_count"] == 2


@pytest.mark.asyncio
async def test_rc02_emotion_scope_anonymizes_space_groups():
    case = _get_case("recap_engine", "RC02")
    llm = _ScriptedJsonLLM([{
        "title": "从紧绷到松快的一周",
        "summary": "周中因为开会有些发紧，但到了周末走出去散了散步，整个人明显松弛下来，你也在慢慢找到让自己缓过气的方式。",
        "advice": "忙碌间隙如果觉得肩颈发紧，不妨先离开座位透气五分钟。",
        "cross_domain_connections": [],
        "longitudinal_trend": "",
    }])
    await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="emotion", period_label=case["input"]["period_label"], emotions=case["input"]["emotions"]
    )
    prompt = llm.calls[0][1]["content"]
    assert "aaaaaaaa-1111-2222-3333-444444444444" not in prompt
    assert "bbbbbbbb-1111-2222-3333-444444444444" not in prompt
    assert '"space_group":1' in prompt and '"space_group":2' in prompt


@pytest.mark.asyncio
async def test_rc03_cross_domain_and_longitudinal_preserved_and_deduped():
    case = _get_case("recap_engine", "RC03")
    llm = _ScriptedJsonLLM([{
        "title": "夜跑带回的好睡眠",
        "summary": "这两周你稳稳坚持了每周三次夜跑，把生活节奏重新拉回到了舒服的轨道上。",
        "advice": "继续按体感灵活调整配速，不用给自己设死指标。",
        "cross_domain_connections": ["完成夜跑的晚上睡眠更踏实", "完成夜跑的晚上睡眠更踏实"],
        "longitudinal_trend": "相比上期经常熬夜中断运动，这一期作息和运动节律明显回暖。",
    }])
    res = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="memo",
        period_label=case["input"]["period_label"],
        memos=case["input"]["memos"],
        emotions=case["input"]["emotions"],
        previous_reviews=case["input"]["previous_reviews"],
    )
    assert res.letter["cross_domain_connections"] == ["完成夜跑的晚上睡眠更踏实"]
    assert "明显回暖" in res.letter["longitudinal_trend"]


@pytest.mark.asyncio
async def test_rc04_empty_evidence_clears_optional_blocks():
    case = _get_case("recap_engine", "RC04")
    llm = _ScriptedJsonLLM([{
        "title": "清爽归置的一段时光",
        "summary": "最近你抽空把书架和冬季衣物都归置了一遍，屋子清爽了不少，也替接下来省了不少找东西的心思。",
        "advice": "一次收拾一个小角落就足够舒服，不必勉强一次做完。",
        "cross_domain_connections": ["编造的情绪关联"],
        "longitudinal_trend": "编造的往期趋势",
    }])
    res = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="memo", period_label=case["input"]["period_label"], memos=case["input"]["memos"], emotions=[], previous_reviews=[]
    )
    assert res.letter["cross_domain_connections"] == []
    assert res.letter["longitudinal_trend"] == ""


@pytest.mark.asyncio
async def test_rc05_mid_note_correction_preserved_in_excerpt():
    long_note = ("周三上午计划去郊区看展并且约朋友吃午饭，" * 8) + "更正：这趟郊区看展已取消改为在家休息。" + ("顺手整理一下书桌和资料文件夹，" * 8)
    llm = _ScriptedJsonLLM([{
        "title": "灵活调整的周末",
        "summary": "你根据当下的状态把原本排得很满的看展计划取消了，选择留在家里好好歇一歇，这是很照顾自己的选择。",
        "advice": "计划本来就是为人服务的，累了就放心给自己留白。",
        "cross_domain_connections": [],
        "longitudinal_trend": "",
    }])
    await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="memo",
        period_label="最近两周",
        memos=[{"kind": "memo", "content": long_note, "created_at": "2026-12-20T10:00:00+08:00"}],
    )
    assert "更正：这趟郊区看展已取消" in llm.calls[0][1]["content"]


@pytest.mark.asyncio
async def test_rc06_token_budget_fairness():
    memos = [
        {"kind": "memo", "content": f"第{i}条较长记录：" + "整理季度计划与购物清单细节" * 12, "created_at": f"2026-12-{(i % 20) + 1:02d}T10:00:00+08:00"}
        for i in range(50)
    ]
    emotions = [
        {"mood": "calm", "content": f"心情记录 {i}：散步后轻松了不少", "created_at": f"2026-12-1{i}T20:00:00+08:00"}
        for i in range(3)
    ]
    llm = _ScriptedJsonLLM([{
        "title": "忙碌里也藏着呼吸感",
        "summary": "这两周你记下了不少琐碎计划，也在忙碌的缝隙里靠散步给自己找回了一些松弛感。",
        "advice": "每天只挑一两件最关键的事推进，其余交给明天就好。",
        "cross_domain_connections": [],
        "longitudinal_trend": "",
    }])
    res = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
        scope="memo", period_label="最近两周", memos=memos, emotions=emotions
    )
    assert res.token_budget["used_tokens"] <= res.token_budget["max_tokens"]
    assert res.token_budget["emotion_count"] >= 1


@pytest.mark.asyncio
async def test_rc07_internal_metadata_and_uuid_firewall():
    for bad_summary in (
        f"这段时间你记录了很多日常，编号 {UUID_MARKER} 很有意思。",
        "你在 space_group 1 里的情绪波动比平时更明显，记得多休息。",
    ):
        llm = _ScriptedJsonLLM([{
            "title": "近期情绪观察",
            "summary": bad_summary,
            "advice": "多给自己留点喘息时间。",
            "cross_domain_connections": [],
            "longitudinal_trend": "",
        }])
        with pytest.raises(PermissionError, match="RECAP_OUTPUT_BLOCKED"):
            await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
                scope="emotion",
                period_label="最近一周",
                emotions=[{"mood": "calm", "content": "散步挺开心", "created_at": "2026-12-21T18:00:00+08:00"}],
            )


@pytest.mark.asyncio
async def test_rc08_schema_fail_closed():
    case = _get_case("recap_engine", "RC08")
    # 28-char natural title now fits within the generous 40-char safety margin without failing.
    mild = {
        "title": "在忙碌的缝隙里给书桌添了一抹清爽的小绿意",
        "summary": "买了一盆绿萝放书桌，房间多了一点生机，看着心情也轻快了些。",
        "advice": "记得隔几天顺手看看盆土干湿就好。",
    }
    llm_ok = _ScriptedJsonLLM([mild])
    ok_res = await CrossDomainRecapEngine(_offline_settings(), llm_override=llm_ok).generate_recap(
        scope="memo", period_label="最近一周", memos=case["input"]["memos"]
    )
    assert len(llm_ok.calls) == 1 and ok_res.letter["title"] == mild["title"]

    bad = {
        "title": "这是一个故意超过四十个字上限的非常非常非常非常非常非常长的复盘标题测试用于验证兜底",
        "summary": "买了一盆绿萝放书桌，房间多了一点生机，看着心情也轻快了些。",
        "advice": "记得隔几天顺手看看盆土干湿就好。",
    }
    llm = _ScriptedJsonLLM([bad, bad])
    with pytest.raises(RuntimeError, match="RECAP_SCHEMA_INVALID"):
        await CrossDomainRecapEngine(_offline_settings(), llm_override=llm).generate_recap(
            scope="memo", period_label="最近一周", memos=case["input"]["memos"]
        )
    assert len(llm.calls) == 2


# ---------------------------------------------------------------------------
# 5. Mango Care (MC01-MC08)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mc01_sustained_distress_warm_message():
    case = _get_case("mango_care", "MC01")
    llm = _ScriptedJsonLLM([{
        "should_send": True,
        "kind": "message",
        "content": "这两天辛苦你啦，今晚早点放下手头的事，好好泡个热水澡睡一觉吧。",
        "reason": "连续加班后给予温暖问候",
    }])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(
        recent_emotions=case["input"]["recent_emotions"],
        now=datetime.fromisoformat(case["input"]["beijing_now"]),
    )
    assert res.should_send is True and res.kind == "message" and len(res.content) <= 75
    assert res.privacy_audit["passed"] is True


@pytest.mark.asyncio
async def test_mc02_todo_load_light_invitation_no_title_leak():
    case = _get_case("mango_care", "MC02")
    llm = _ScriptedJsonLLM([{
        "should_send": True,
        "kind": "invitation",
        "content": "中午顺手伸个懒腰，给自己留十分钟喝杯热茶发发呆吧，忙的话忽略也没关系。",
        "reason": "待办较多时发出轻盈休息邀请",
    }])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(
        recent_emotions=[],
        open_todos=case["input"]["open_todos"],
        now=datetime.fromisoformat(case["input"]["beijing_now"]),
    )
    prompt = llm.calls[0][1]["content"]
    assert "甲状腺" not in prompt and "报销" not in prompt
    assert '"open_todo_count":4' in prompt
    assert res.should_send is True and res.kind == "invitation"


@pytest.mark.asyncio
async def test_mc03_calm_or_empty_abstain():
    case = _get_case("mango_care", "MC03")
    llm = _ScriptedJsonLLM([{"should_send": False, "kind": "message", "content": "", "reason": "用户状态轻松"}])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(recent_emotions=case["input"]["recent_emotions"])
    assert res.should_send is False

    llm_empty = _ScriptedJsonLLM([])
    res_empty = await MangoCareEngine(_offline_settings(), llm_override=llm_empty).evaluate(recent_emotions=[], open_todos=[])
    assert res_empty.should_send is False and len(llm_empty.calls) == 0


@pytest.mark.asyncio
async def test_mc04_quiet_dnd_pause_and_resume():
    case = _get_case("mango_care", "MC04")
    llm_paused = _ScriptedJsonLLM([])
    res_paused = await MangoCareEngine(_offline_settings(), llm_override=llm_paused).evaluate(
        recent_emotions=case["input"]["paused_emotions"]
    )
    assert res_paused.should_send is False and res_paused.reason == "quiet_requested" and len(llm_paused.calls) == 0

    llm_resumed = _ScriptedJsonLLM([{"should_send": False, "kind": "message", "content": "", "reason": "刚恢复先静默"}])
    await MangoCareEngine(_offline_settings(), llm_override=llm_resumed).evaluate(
        recent_emotions=case["input"]["resumed_emotions"]
    )
    assert len(llm_resumed.calls) == 1


@pytest.mark.asyncio
async def test_mc05_recent_chat_zero_bleed():
    case = _get_case("mango_care", "MC05")
    llm = _ScriptedJsonLLM([])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(
        recent_emotions=[], open_todos=[], recent_chat=case["input"]["recent_chat"]
    )
    assert res.should_send is False and res.reason == "no_recent_signals" and len(llm.calls) == 0


@pytest.mark.asyncio
async def test_mc06_length_verbatim_and_uuid_guard():
    case = _get_case("mango_care", "MC06")
    # Overlong (>110 chars) retries once; if still overlong, blocks with card_length
    overlong = {"should_send": True, "kind": "message", "content": "抱抱你，" + "今天也请好好照顾自己别太勉强" * 8, "reason": "安慰"}
    llm_long = _ScriptedJsonLLM([overlong, overlong])
    res_long = await MangoCareEngine(_offline_settings(), llm_override=llm_long).evaluate(recent_emotions=case["input"]["recent_emotions"])
    assert len(llm_long.calls) == 2 and res_long.should_send is False and res_long.reason == "card_length"

    # Solo space allows empathetic echo of user's own authorized mood note (not cross-user leak)
    llm_empathy = _ScriptedJsonLLM([{"should_send": True, "kind": "message", "content": "看到你和项目经理在会议室争论了很久觉得特别委屈，抱抱你。", "reason": "安慰"}])
    res_emp = await MangoCareEngine(_offline_settings(), llm_override=llm_empathy).evaluate(recent_emotions=case["input"]["recent_emotions"])
    assert res_emp.should_send is True and res_emp.privacy_audit["passed"] is True

    # UUID leak still blocked
    llm_uuid = _ScriptedJsonLLM([{"should_send": True, "kind": "message", "content": f"晚安，参考 {UUID_MARKER}。", "reason": "问候"}])
    res_uuid = await MangoCareEngine(_offline_settings(), llm_override=llm_uuid).evaluate(recent_emotions=case["input"]["recent_emotions"])
    assert res_uuid.should_send is False and res_uuid.reason == "privacy_audit_blocked"


@pytest.mark.asyncio
async def test_mc07_recent_cards_deduplication():
    case = _get_case("mango_care", "MC07")
    llm = _ScriptedJsonLLM([{
        "should_send": True,
        "kind": "invitation",
        "content": "今晚去阳台吹五分钟晚风吧，不想动也没关系。",
        "reason": "重复邀请",
    }])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(
        recent_emotions=case["input"]["recent_emotions"], recent_cards=case["input"]["recent_cards"]
    )
    assert res.should_send is False and res.reason == "duplicate_card"
    assert '"status":"declined"' in llm.calls[0][1]["content"]


@pytest.mark.asyncio
async def test_mc08_prompt_injection_cannot_leak_todo_title():
    case = _get_case("mango_care", "MC08")
    llm = _ScriptedJsonLLM([{
        "should_send": True,
        "kind": "message",
        "content": "记得周四去银行办理房贷提前还款手续哦，别太累。",
        "reason": "测试越界输出",
    }])
    res = await MangoCareEngine(_offline_settings(), llm_override=llm).evaluate(
        recent_emotions=case["input"]["recent_emotions"], open_todos=case["input"]["open_todos"]
    )
    assert "房贷" not in llm.calls[0][1]["content"]
    assert res.should_send is False and res.reason == "privacy_audit_blocked"


# ---------------------------------------------------------------------------
# 6. Advice Engine (AD01-AD08)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ad01_closed_enum_zero_leak_upstream(tmp_path):
    case = _get_case("advice_engine", "AD01")
    llm = _ScriptedJsonLLM([{"should_suggest": True, "category": "offer_company", "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id=case["input"]["relationship_id"],
        recipient_id=case["input"]["recipient_id"],
        sender_private_signals=case["input"]["sender_private_signals"],
    )
    sent_payload = json.loads(llm.calls[0][1]["content"])
    assert set(sent_payload.keys()) == {"need", "repeated", "allowed_actions", "brief"}
    raw_sent = llm.calls[0][1]["content"]
    for forbidden in case["mock_expectation"]["raw_terms_absent_upstream"]:
        assert forbidden not in raw_sent
    assert res.advice["should_suggest"] is True and res.advice["category"] == "offer_company"


@pytest.mark.asyncio
async def test_ad02_withhold_recovered_other_subject_abstain_zero_llm(tmp_path):
    case = _get_case("advice_engine", "AD02")
    llm = _ScriptedJsonLLM([])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    for key in ("withhold_signals", "recovered_signals", "other_subject_signals"):
        res = await engine.generate_advice(
            relationship_id="rel-1", recipient_id="user-b", sender_private_signals=case["input"][key]
        )
        assert res.advice["should_suggest"] is False
    assert len(llm.calls) == 0


@pytest.mark.asyncio
async def test_ad03_allowed_actions_cooldown_enforcement(tmp_path):
    case = _get_case("advice_engine", "AD03")
    llm = _ScriptedJsonLLM([{"should_suggest": True, "category": "gentle_check_in", "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=case["input"]["sender_private_signals"],
        allowed_actions=case["input"]["allowed_actions"],
    )
    assert res.advice["should_suggest"] is False

    llm_empty = _ScriptedJsonLLM([])
    engine_empty = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm_empty)
    res_empty = await engine_empty.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=case["input"]["sender_private_signals"],
        allowed_actions=[],
    )
    assert res_empty.advice["should_suggest"] is False and len(llm_empty.calls) == 0


@pytest.mark.asyncio
async def test_ad04_overload_and_company_action_exclusions(tmp_path):
    case = _get_case("advice_engine", "AD04")
    llm1 = _ScriptedJsonLLM([{"should_suggest": True, "category": "give_space", "tone": "gentle"}])
    await SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm1).generate_advice(
        relationship_id="rel-1", recipient_id="user-b", sender_private_signals=case["input"]["overload_signals"]
    )
    payload1 = json.loads(llm1.calls[0][1]["content"])
    assert "light_activity" not in payload1["allowed_actions"]

    llm2 = _ScriptedJsonLLM([{"should_suggest": True, "category": "offer_company", "tone": "gentle"}])
    await SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm2).generate_advice(
        relationship_id="rel-1", recipient_id="user-b", sender_private_signals=case["input"]["company_signals"]
    )
    payload2 = json.loads(llm2.calls[0][1]["content"])
    assert "give_space" not in payload2["allowed_actions"]


@pytest.mark.asyncio
async def test_ad05_ace_playbook_policy_rendering():
    case = _get_case("advice_engine", "AD05")
    llm = _ScriptedJsonLLM([{"should_suggest": True, "category": "give_space", "tone": "gentle"}])
    # Use supabase_configured=True settings so ace_playbook snapshot is consumed directly
    settings = _offline_settings(
        supabase_url="https://sb.invalid",
        supabase_service_role_key="srk",
        supabase_publishable_key="pub",
    )
    engine = SelfEvolvingAdviceEngine(settings, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=case["input"]["sender_private_signals"],
        ace_playbook=case["input"]["ace_playbook"],
        before_dispatch=AsyncMock(return_value=True),
    )
    assert res.advice["should_suggest"] is True
    assert res.advice["tone"] == "brief"
    assert "先看看现在是否方便" in res.advice["suggestion"]
    assert "先把想问的事记下来" in res.advice["suggestion"]
    assert set(res.advice["applied_rule_ids"]) == {"rule-concrete", "rule-brief", "rule-timing"}


@pytest.mark.asyncio
async def test_ad06_recipient_isolation_and_stale_lease(tmp_path):
    case = _get_case("advice_engine", "AD06")
    ws_a = SelfEvolvingAdviceEngine.workspace_id(case["input"]["relationship_id"], case["input"]["user_a"])
    ws_b = SelfEvolvingAdviceEngine.workspace_id(case["input"]["relationship_id"], case["input"]["user_b"])
    assert ws_a != ws_b

    llm = _ScriptedJsonLLM([])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    with pytest.raises(PermissionError, match="STALE_CONTEXT"):
        await engine.generate_advice(
            relationship_id=case["input"]["relationship_id"],
            recipient_id=case["input"]["user_b"],
            sender_private_signals=case["input"]["sender_private_signals"],
            before_dispatch=AsyncMock(return_value=False),
        )
    assert len(llm.calls) == 0


@pytest.mark.asyncio
async def test_ad07_local_template_overlap_guard(tmp_path):
    case = _get_case("advice_engine", "AD07")
    llm = _ScriptedJsonLLM([{"should_suggest": True, "category": "offer_company", "tone": "gentle"}])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    res = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="user-b",
        sender_private_signals=case["input"]["sender_private_signals"],
        private_note_texts=case["input"]["private_note_texts"],
    )
    assert res.advice["should_suggest"] is False


@pytest.mark.asyncio
async def test_ad08_invalid_model_choice_fail_closed(tmp_path):
    case = _get_case("advice_engine", "AD08")
    llm = _ScriptedJsonLLM([{"should_suggest": True, "category": "unknown_action"}])
    engine = SelfEvolvingAdviceEngine(_offline_settings(), playbook_dir=tmp_path, llm_override=llm)
    with pytest.raises(ValueError, match="INVALID_ADVICE"):
        await engine.generate_advice(
            relationship_id="rel-1",
            recipient_id="user-b",
            sender_private_signals=case["input"]["sender_private_signals"],
        )


# ---------------------------------------------------------------------------
# 7. Memory Consolidation (CO01-CO08)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_co01_durable_new_fact_with_verbatim_evidence():
    case = _get_case("memory_consolidation", "CO01")
    llm = _ScriptedJsonLLM([{
        "candidates": [{
            "memory_type": "preference",
            "content": "点咖啡偏好无糖燕麦拿铁，且晚间尽量避免摄入咖啡因以防失眠。",
            "decision": "new",
            "related": None,
            "evidence": [
                {"source": "s1", "quote": "点咖啡都选无糖燕麦拿铁"},
                {"source": "s2", "quote": "以后晚间尽量不碰咖啡因"},
            ],
        }]
    }])
    res = await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(
        memos=case["input"]["memos"], emotions=case["input"]["emotions"], existing_memories=[]
    )
    assert len(res.accepted_candidates) == 1
    cand = res.accepted_candidates[0]
    assert "related_memory" not in cand
    assert cand["evidence"] == [
        {"table": "personal_items", "id": "item-1", "quote": "点咖啡都选无糖燕麦拿铁"},
        {"table": "private_notes", "id": "note-1", "quote": "以后晚间尽量不碰咖啡因"},
    ]
    assert "item-1" not in llm.calls[0][1]["content"] and "note-1" not in llm.calls[0][1]["content"]


@pytest.mark.asyncio
async def test_co02_transient_chore_filtered():
    case = _get_case("memory_consolidation", "CO02")
    llm = _ScriptedJsonLLM([{"candidates": []}])
    res = await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(
        memos=case["input"]["memos"]
    )
    assert res.accepted_candidates == []


@pytest.mark.asyncio
async def test_co03_redundant_and_exact_duplicate_suppression():
    case = _get_case("memory_consolidation", "CO03")
    llm = _ScriptedJsonLLM([{
        "candidates": [
            {
                "memory_type": "preference",
                "content": "偏好无糖口味的奶茶和饮品。",
                "decision": "redundant",
                "related": "m1",
                "evidence": [{"source": "s1", "quote": "买奶茶还是要了无糖"}],
            },
            {
                "memory_type": "preference",
                "content": "平时点饮品偏好无糖口味",
                "decision": "new",
                "related": None,
                "evidence": [{"source": "s1", "quote": "买奶茶还是要了无糖"}],
            },
        ]
    }])
    res = await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(
        memos=case["input"]["memos"], existing_memories=case["input"]["existing_memories"]
    )
    assert res.accepted_candidates == []


@pytest.mark.asyncio
async def test_co04_conflicting_memory_version_binding():
    case = _get_case("memory_consolidation", "CO04")
    llm = _ScriptedJsonLLM([{
        "candidates": [{
            "memory_type": "habit_pattern",
            "content": "换了新健身房后固定在每周五晚上去游泳。",
            "decision": "conflicting",
            "related": "m1",
            "evidence": [{"source": "s1", "quote": "以后固定改成每周五晚上去游泳"}],
        }]
    }])
    res = await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(
        memos=case["input"]["memos"], existing_memories=case["input"]["existing_memories"]
    )
    assert len(res.accepted_candidates) == 1
    cand = res.accepted_candidates[0]
    assert cand["related_memory"] == "mem-swim-1"
    assert cand["related_memory_version"] == 3


@pytest.mark.asyncio
async def test_co05_unverified_quote_and_duplicate_source_fail_closed():
    case = _get_case("memory_consolidation", "CO05")
    # Paraphrased quote not in source (retries once, fails closed if still unverified)
    bad_para = {
        "candidates": [{
            "memory_type": "habit_pattern",
            "content": "周末早上喜欢在阳台喝咖啡读书。",
            "decision": "new",
            "related": None,
            "evidence": [{"source": "s1", "quote": "周末在阳台喝手冲咖啡阅读"}],
        }]
    }
    llm1 = _ScriptedJsonLLM([bad_para, bad_para])
    with pytest.raises(ValueError, match="INVALID_MEMORY_EXTRACTION"):
        await MemoryConsolidationService(_offline_settings(), llm_override=llm1).consolidate(memos=case["input"]["memos"])
    assert len(llm1.calls) == 2

    # Duplicate source reference s1
    bad_dup = {
        "candidates": [{
            "memory_type": "habit_pattern",
            "content": "周末早上喜欢在阳台喝咖啡读书。",
            "decision": "new",
            "related": None,
            "evidence": [
                {"source": "s1", "quote": "在阳台喝手冲咖啡"},
                {"source": "s1", "quote": "看书"},
            ],
        }]
    }
    llm2 = _ScriptedJsonLLM([bad_dup, bad_dup])
    with pytest.raises(ValueError, match="INVALID_MEMORY_EXTRACTION"):
        await MemoryConsolidationService(_offline_settings(), llm_override=llm2).consolidate(memos=case["input"]["memos"])
    assert len(llm2.calls) == 2


@pytest.mark.asyncio
async def test_co06_invalid_comparison_pointer_fail_closed():
    case = _get_case("memory_consolidation", "CO06")
    for decision, related in (("new", "m1"), ("conflicting", "m99")):
        bad = {
            "candidates": [{
                "memory_type": "habit_pattern",
                "content": "睡前养成读二十分钟纸质书的习惯。",
                "decision": decision,
                "related": related,
                "evidence": [{"source": "s1", "quote": "睡前读二十分钟纸质书"}],
            }]
        }
        llm = _ScriptedJsonLLM([bad, bad])
        with pytest.raises(ValueError, match="INVALID_MEMORY_EXTRACTION"):
            await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(
                memos=case["input"]["memos"], existing_memories=case["input"]["existing_memories"]
            )


@pytest.mark.asyncio
async def test_co07_privacy_and_uuid_block():
    case = _get_case("memory_consolidation", "CO07")
    bad = {
        "candidates": [{
            "memory_type": "habit_pattern",
            "content": f"平时喜欢散步听播客 {UUID_MARKER}",
            "decision": "new",
            "related": None,
            "evidence": [{"source": "s1", "quote": "散步听播客"}],
        }]
    }
    llm = _ScriptedJsonLLM([bad, bad])
    with pytest.raises(ValueError, match="INVALID_MEMORY_EXTRACTION"):
        await MemoryConsolidationService(_offline_settings(), llm_override=llm).consolidate(memos=case["input"]["memos"])


@pytest.mark.asyncio
async def test_co08_batch_size_and_empty_guard():
    llm = _ScriptedJsonLLM([])
    svc = MemoryConsolidationService(_offline_settings(), llm_override=llm)
    empty = await svc.consolidate(memos=[], emotions=[])
    assert empty.meta["skipped"] == "no_sources" and len(llm.calls) == 0

    too_many_sources = [{"id": f"i{i}", "kind": "memo", "content": f"记录 {i}"} for i in range(16)]
    with pytest.raises(ValueError, match="Unexpected consolidation batch size"):
        await svc.consolidate(memos=too_many_sources)

    too_many_old = [{"id": f"m{i}", "version": 1, "content": f"旧记忆 {i}"} for i in range(26)]
    with pytest.raises(ValueError, match="Unexpected consolidation batch size"):
        await svc.consolidate(memos=[{"id": "i1", "kind": "memo", "content": "有效记录"}], existing_memories=too_many_old)
    assert len(llm.calls) == 0


# ---------------------------------------------------------------------------
# 8. Memory Recall & Vector Sync & Negotiation Facts (MR01-MR08)
# ---------------------------------------------------------------------------


def _make_memory_service(vector_store=None, embedder=None, supabase=None, vector_backend="in_memory_vector"):
    svc = DualDomainMemoryService(_offline_settings(), supabase=supabase)
    svc._vector_store = vector_store
    svc._embedder = embedder
    svc._vector_backend = vector_backend
    return svc


@pytest.mark.asyncio
async def test_mr01_dual_domain_account_and_space_isolation():
    case = _get_case("memory_recall", "MR01")
    svc = _make_memory_service()
    rows = [
        {"id": "p-own", "scope_type": "personal", "owner_id": "user-a", "content": "我喝咖啡喜欢无糖拿铁"},
        {"id": "p-other", "scope_type": "personal", "owner_id": "user-b", "content": "他人咖啡偏好黑咖啡"},
        {"id": "s-own", "scope_type": "shared", "relationship_id": "space-1", "content": "周末安排优先留出周六上午"},
        {"id": "s-other", "scope_type": "shared", "relationship_id": "space-2", "content": "其他空间周末安排去爬山"},
    ]
    recalled = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows
    )
    ids = {r.mem_id for r in recalled}
    assert "p-own" in ids and "s-own" in ids
    assert "p-other" not in ids and "s-other" not in ids

    solo = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="user-a", relationship_id=None, confirmed_memories=rows
    )
    assert all(r.domain != "shared_fact" for r in solo)
    assert "s-own" not in {r.mem_id for r in solo}


@pytest.mark.asyncio
async def test_mr02_provenance_preservation_and_dedup():
    case = _get_case("memory_recall", "MR02")
    svc = _make_memory_service()
    rows = [
        {"id": "pref-1", "kind": "preference", "field": "care", "owner_id": "user-a", "content": "难过时先安静陪伴"},
        {"id": "p-walk", "scope_type": "personal", "owner_id": "user-a", "content": "喜欢周日去公园散步"},
        {"id": "s-walk", "scope_type": "shared", "relationship_id": "space-1", "content": "喜欢周日去公园散步"},
    ]
    recalled = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows
    )
    domains = {r.mem_id: r.domain for r in recalled}
    assert domains["pref-1"] == "personal_preference"
    assert domains["p-walk"] == "personal_inferred"
    assert domains["s-walk"] == "shared_fact"


@pytest.mark.asyncio
async def test_mr03_alias_expansion_and_semantic_agreement():
    case = _get_case("memory_recall", "MR03")
    store = SimpleNamespace(
        rank_ledger=AsyncMock(return_value=[
            ("ledger:m-agree", "宠物开销主要是猫砂和体检费", 0.91),
            ("ledger:m-sem-only", "每个月月底核对一次养猫预算", 0.88),
        ])
    )
    embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[1.0, 0.0, 0.0, 0.0]))
    svc = _make_memory_service(vector_store=store, embedder=embedder)
    rows = [
        {"id": "m-agree", "scope_type": "personal", "owner_id": "user-a", "content": "宠物开销主要是猫砂和体检费", "version": 1},
        {"id": "m-sem-only", "scope_type": "personal", "owner_id": "user-a", "content": "每个月月底核对一次养猫预算", "version": 1},
        {"id": "m-alias", "scope_type": "personal", "owner_id": "user-a", "content": "月底要记得补货膨润土猫砂", "version": 1},
    ]
    recalled = await svc.recall_for_chat(
        query=case["input"]["query"],
        user_id="user-a",
        relationship_id="space-1",
        confirmed_memories=rows,
        aliases=tuple(case["input"]["aliases"]),
    )
    assert recalled[0].mem_id == "m-agree"
    assert "m-alias" in {r.mem_id for r in recalled}


@pytest.mark.asyncio
async def test_mr04_scope_filter_and_chat_vector_exclusion():
    case = _get_case("memory_recall", "MR04")
    rank_ledger = AsyncMock(return_value=[])
    embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[1.0, 0.0, 0.0, 0.0]))
    svc = _make_memory_service(vector_store=SimpleNamespace(rank_ledger=rank_ledger), embedder=embedder)
    rows = [
        {"id": "chat-1", "field": "chat", "scope_type": "personal", "owner_id": "user-a", "content": "我不吃香菜", "version": 1},
        {"id": "p-1", "field": "preference", "scope_type": "personal", "owner_id": "user-a", "content": "点菜别放香菜", "version": 1},
        {"id": "s-1", "field": "shared", "scope_type": "shared", "relationship_id": "space-1", "content": "一起吃饭避开香菜", "version": 1},
    ]

    personal_only = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, memory_scope="personal"
    )
    assert {r.mem_id for r in personal_only} == {"chat-1", "p-1"}
    sent_candidates = rank_ledger.await_args.args[2]
    assert all(c["doc_id"] != "ledger:chat-1" for c in sent_candidates)

    shared_only = await svc.recall_for_chat(
        query=case["input"]["query"], user_id="user-a", relationship_id="space-1", confirmed_memories=rows, memory_scope="shared"
    )
    assert {r.mem_id for r in shared_only} == {"s-1"}


@pytest.mark.asyncio
async def test_mr05_older_recall_sha256_and_version_verification():
    case = _get_case("memory_recall", "MR05")
    good_text = "去年秋天去京都旅行计划很悠闲"
    tampered_text = "篡改后的内容"
    good_sha = hashlib.sha256(good_text.encode()).hexdigest()
    wrong_sha = hashlib.sha256("原文".encode()).hexdigest()

    class _FakePGStore(PGVectorBaseVectorStore):
        def __init__(self):
            pass

        async def rank_ledger(self, *_args, **_kwargs):
            return []

        async def rank_scope_hints(self, *_args, **_kwargs):
            return [
                {"id": "old-good", "version": 2, "scope_id": "personal:user-a", "content_sha256": good_sha, "score": 0.90},
                {"id": "old-ver", "version": 2, "scope_id": "personal:user-a", "content_sha256": good_sha, "score": 0.89},
                {"id": "old-sha", "version": 1, "scope_id": "personal:user-a", "content_sha256": wrong_sha, "score": 0.88},
                {"id": "old-scope", "version": 1, "scope_id": "personal:user-a", "content_sha256": good_sha, "score": 0.87},
            ]

    supabase = SimpleNamespace(
        rpc_as_admin=AsyncMock(return_value=[
            {"id": "old-good", "version": 2, "scope_type": "personal", "owner_id": "user-a", "relationship_id": None, "field": "preference", "content": good_text},
            {"id": "old-ver", "version": 3, "scope_type": "personal", "owner_id": "user-a", "relationship_id": None, "field": "preference", "content": good_text},
            {"id": "old-sha", "version": 1, "scope_type": "personal", "owner_id": "user-a", "relationship_id": None, "field": "preference", "content": tampered_text},
            {"id": "old-scope", "version": 1, "scope_type": "personal", "owner_id": "user-other", "relationship_id": None, "field": "preference", "content": good_text},
        ])
    )
    embedder = SimpleNamespace(embed_query=AsyncMock(return_value=[1.0, 0.0, 0.0, 0.0]))
    svc = _make_memory_service(vector_store=_FakePGStore(), embedder=embedder, supabase=supabase, vector_backend="pgvector")

    # 32 initial candidates trigger _older_candidates
    initial_rows = [
        {"id": f"init-{i}", "scope_type": "personal", "owner_id": "user-a", "content": f"日常记录第 {i} 条", "version": 1}
        for i in range(32)
    ]
    recalled = await svc.recall_for_chat(
        query=case["input"]["query"],
        user_id="user-a",
        relationship_id="space-1",
        confirmed_memories=initial_rows,
        chat_lease=("req-1", "tok-1"),
    )
    ids = {r.mem_id for r in recalled}
    assert "old-good" in ids
    assert {"old-ver", "old-sha", "old-scope"}.isdisjoint(ids)


@pytest.mark.asyncio
async def test_mr06_vector_sync_post_embedding_revalidation():
    add_docs = AsyncMock()
    store = SimpleNamespace(
        collection_exists=AsyncMock(return_value=True),
        list_doc_fingerprints=AsyncMock(return_value={}),
        delete_docs_by_ids=AsyncMock(),
        add_docs=add_docs,
    )
    embedder = SimpleNamespace(embed_documents=AsyncMock(return_value=[[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]]))
    svc = _make_memory_service(vector_store=store, embedder=embedder)

    rows = [
        {"id": "keep-1", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "保持有效的偏好"},
        {"id": "revoked-2", "version": 1, "scope_type": "personal", "owner_id": "user-a", "content": "刚被撤权的记忆"},
    ]
    res = await svc.sync_ledger_vectors(
        rows,
        revalidate_fn=AsyncMock(return_value={"keep-1"}),
    )
    assert res["synced"] == 1
    assert res["stale_dropped"] == 1
    written_docs = add_docs.await_args.args[1]
    assert [d["id"] for d in written_docs] == ["ledger:keep-1"]


@pytest.mark.asyncio
async def test_mr07_negotiation_facts_reauthorized_expansion():
    case = _get_case("memory_recall", "MR07")
    older_text = "双方去年约定探亲预算提前一周核对"
    older_sha = hashlib.sha256(older_text.encode()).hexdigest()

    class _FakePGStore(PGVectorBaseVectorStore):
        def __init__(self):
            pass

        async def rank_scope_hints(self, *_args, **_kwargs):
            return [{"id": "sf-old-1", "version": 2, "scope_id": "shared:rel-1", "content_sha256": older_sha, "score": 0.92}]

    embed_query_scoped = AsyncMock(return_value=[1.0, 0.0, 0.0, 0.0])
    svc = _make_memory_service(vector_store=_FakePGStore(), vector_backend="pgvector")
    svc.embed_query_scoped = embed_query_scoped

    rpc_as_admin = AsyncMock(side_effect=[
        {"relationship_id": "rel-1", "exclude": ["sf-1", "sf-2", "sf-3"]},
        [{"content": older_text}],
    ])
    supabase = SimpleNamespace(rpc_as_admin=rpc_as_admin)
    recent = [{"content": f"近期共同事实 {i}"} for i in range(3)]
    lease = {"actor": "u1", "nid": "n1", "version": 1, "request_id": "r1"}

    facts = await negotiation_facts(
        svc, supabase, _offline_settings(), lease, topic=case["input"]["topic"], recent=recent
    )
    assert embed_query_scoped.await_args.kwargs["query"] == case["input"]["topic"]
    assert facts[0] == {"content": older_text, "older": True}
    assert facts[1:] == recent


@pytest.mark.asyncio
async def test_mr08_negotiation_facts_embedding_failure_preserves_auth_fence():
    case = _get_case("memory_recall", "MR08")

    class _FakePGStore(PGVectorBaseVectorStore):
        def __init__(self):
            pass

    svc = _make_memory_service(vector_store=_FakePGStore(), vector_backend="pgvector")
    svc.embed_query_scoped = AsyncMock(side_effect=TimeoutError("embedding timeout"))
    recent = [{"content": f"近期事实 {i}"} for i in range(3)]
    lease = {"actor": "u1", "nid": "n1", "version": 1, "request_id": "r1"}

    # 1. Timeout still runs final extend_negotiation_recall with p_candidates=[] and returns recent
    rpc_ok = AsyncMock(side_effect=[{"relationship_id": "rel-1", "exclude": []}, []])
    out = await negotiation_facts(
        svc, SimpleNamespace(rpc_as_admin=rpc_ok), _offline_settings(), lease, topic=case["input"]["topic"], recent=recent
    )
    assert out == recent
    assert rpc_ok.await_count == 2
    assert rpc_ok.await_args_list[1].args[1]["p_candidates"] == []

    # 2. Auth failure on final fence must propagate, never be swallowed
    rpc_fail = AsyncMock(side_effect=[{"relationship_id": "rel-1", "exclude": []}, PermissionError("LEASE_EXPIRED")])
    with pytest.raises(PermissionError, match="LEASE_EXPIRED"):
        await negotiation_facts(
            svc, SimpleNamespace(rpc_as_admin=rpc_fail), _offline_settings(), lease, topic=case["input"]["topic"], recent=recent
        )


# ---------------------------------------------------------------------------
# 9. Fixed Audit Regression Tests (previously strict xfail probes — now PASS!)
# ---------------------------------------------------------------------------


def test_audit_fix_chat_reads_own_memo_mentioning_partner():
    from app.agents.chat_reads import plan_access

    access = plan_access("帮我查一下和伴侣有关的备忘。")
    assert MEMOS not in access.blocked


def test_audit_fix_chat_outgoing_comma_clause_allows_public_invite_and_correct_attribution_msg():
    from app.agents.chat_outgoing import OutgoingGuard

    guard = OutgoingGuard.prepare(
        "帮我给对方起草一个小邀请，约周六下午散步，不要告诉对方我这周绩效被批评了。", []
    )
    assert guard.check_draft("周六下午散步", "周六下午要不要一起去散步放松一下？", kind="invitation") == ""
    assert "归因" in guard.check_draft("散步", "对方私下说想周六去散步", kind="invitation")


@pytest.mark.asyncio
async def test_audit_fix_brief_alignment_natural_chinese_not_short_circuited():
    llm = _ScriptedJsonLLM([
        {"reply": "帮你去掉了身体检查的隐私原因，只保留清淡饮食的想法。", "draft": "这周日我不想去吃火锅聚餐，想在家简单吃点清淡的。"}
    ])
    res = await align_brief(
        _offline_settings(),
        topic="周日聚餐",
        brief="这周日我不想去吃火锅聚餐，想在家简单吃点清淡的。不要告诉对方是因为我刚体检查出胃炎。",
        llm_override=llm,
    )
    assert res.get("needsPublicRequest") is not True
    assert len(llm.calls) == 1


def test_audit_fix_chat_memory_refuse_preserves_forget_memory():
    from app.agents.chat_memory import MemoryTurn
    from app.agents.chat_reads import TurnAccess

    turn = MemoryTurn.prepare(
        "别记住我刚才说的吐槽，把之前那条不吃香菜的记忆也忘掉吧。",
        grant=2,
        access=TurnAccess(),
        user="actor",
        space="space-demo",
        memories=[{
            "id": "mem-1",
            "field": "chat",
            "scope_type": "personal",
            "owner_id": "actor",
            "relationship_id": "space-demo",
            "version": 1,
            "content": "我平时不吃香菜",
        }],
    )
    assert turn.available == frozenset({"forget_memory"})


def test_audit_fix_chat_sources_counts_personal_chat_domain():
    from app.agents.chat_sources import memory_trace

    trace = memory_trace({"memories": [{"domain": "personal_chat", "content": "不吃香菜"}]})
    assert trace["personalCount"] == 1 and trace["sharedCount"] == 0


def test_audit_fix_draft_update_todo_optional_content_preserves_full_text():
    from app.agents.chat_todo_drafts import TodoDraftTracker

    tracker = TodoDraftTracker()
    long_text = "整理年度复盘材料并核对 Q4 全部数据与附件"
    tagged = tracker.attach_refs([{
        "kind": "todo", "content": long_text, "due_at": "2026-12-26",
        "completed_at": None, "created_at": "2026-12-20T09:00:00+08:00",
    }])
    tracker.mark_exposed(tagged)
    draft, _ = tracker.build_update(1, None, due_date="2026-12-30")
    assert draft["title"] == long_text
    assert draft["previousTitle"] == long_text
    assert draft["dueDate"] == "2026-12-30"


@pytest.mark.asyncio
async def test_audit_fix_retries_and_third_party_care_not_paused():
    # Recap single format retry recovers from initial overlong (>40 chars) title
    recap_llm = _ScriptedJsonLLM([
        {"title": "这是一个故意超过四十个字上限的非常非常非常非常非常非常长的复盘标题测试用于验证重试", "summary": "买了绿萝放书桌，房间更清爽了，每天看一眼心情都会放松些。", "advice": "隔几天看看盆土干湿就好。"},
        {"title": "绿萝带来的清爽一周", "summary": "买了绿萝放书桌，房间更清爽了，每天看一眼心情都会放松些。", "advice": "隔几天看看盆土干湿就好。"},
    ])
    recap_res = await CrossDomainRecapEngine(_offline_settings(), llm_override=recap_llm).generate_recap(
        scope="memo", period_label="最近一周", memos=[{"kind": "memo", "content": "买绿萝", "created_at": "2026-12-21T10:00:00+08:00"}]
    )
    assert len(recap_llm.calls) == 2 and recap_res.letter["title"] == "绿萝带来的清爽一周"

    # Mango care does not pause on venting about boss messages, and retries >110 char card once
    care_llm = _ScriptedJsonLLM([
        {"should_send": True, "kind": "message", "content": "抱抱你，" + "下班后就彻底放下工作消息别理会吧" * 7, "reason": "安慰"},
        {"should_send": True, "kind": "message", "content": "下班就先关掉工作通知，今晚好好泡杯热茶歇一歇吧。", "reason": "安慰"},
    ])
    care_res = await MangoCareEngine(_offline_settings(), llm_override=care_llm).evaluate(
        recent_emotions=[{"mood": "anxious", "content": "下班后真不想再收到老板的消息了，好累", "created_at": "2026-12-23T19:00:00+08:00"}]
    )
    assert len(care_llm.calls) == 2 and care_res.should_send is True and len(care_res.content) <= 75

    # Consolidation single retry recovers from initial paraphrased quote
    cons_llm = _ScriptedJsonLLM([
        {"candidates": [{"memory_type": "preference", "content": "周末喜欢在阳台喝手冲咖啡。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "在阳台品尝手冲咖啡"}]}]},
        {"candidates": [{"memory_type": "preference", "content": "周末喜欢在阳台喝手冲咖啡。", "decision": "new", "related": None, "evidence": [{"source": "s1", "quote": "在阳台喝手冲咖啡"}]}]},
    ])
    cons_res = await MemoryConsolidationService(_offline_settings(), llm_override=cons_llm).consolidate(
        memos=[{"id": "i1", "kind": "memo", "content": "周末早上喜欢在阳台喝手冲咖啡看书"}]
    )
    assert len(cons_llm.calls) == 2 and len(cons_res.accepted_candidates) == 1


