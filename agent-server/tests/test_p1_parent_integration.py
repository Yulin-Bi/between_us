"""Parent integration tests covering P1 wiring across main.py, chat_sources, consolidation, and SSE hygiene."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.agents.chat_sources import public_traces
from app.agents.chat_todo_drafts import DRAFT_COMPLETE_TODO, DRAFT_NEW_MEMO
from app.agents.personal_assistant import PersonalChatResult
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.consolidation import MemoryConsolidationService


def _sse_events(raw_text: str) -> list[dict]:
    out = []
    for line in raw_text.splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload and payload != "[DONE]":
                out.append(json.loads(payload))
    return out


@pytest.mark.asyncio
async def test_main_wires_style_playbook_strips_target_id_from_sse_and_supports_multi_op_memory():
    req_id = str(uuid4())
    rel_id = str(uuid4())
    thread_id = str(uuid4())
    owner_id = str(uuid4())
    secret_todo_uuid = str(uuid4())
    lease_tok = str(uuid4())

    captured_stream_kwargs: dict = {}
    captured_finish_args: dict = {}
    wake_calls: list[str] = []

    class FakeSupabase:
        async def verify_jwt(self, _token: str, fresh: bool = False):
            return SimpleNamespace(user_id=owner_id)

        async def rpc_as_user(self, _token: str, fn: str, params: dict):
            assert fn == "begin_chat_request"
            return {"claimed": True, "token": lease_tok, "mode": "buffered"}

        async def rpc_as_admin(self, fn: str, params: dict):
            if fn == "chat_request_context":
                return {
                    "history": [],
                    "confirmed_memories": [],
                    "chat_memory_version": 7,
                    "is_companion": True,
                    "style_playbook": [
                        {"dimension": "verbosity", "option_key": "concise", "helpful": 3, "harmful": 0}
                    ],
                }
            if fn == "finish_chat_request":
                captured_finish_args.update(params)
                return {
                    "status": "completed",
                    "threadId": thread_id,
                    "answer": params["p_answer"],
                    "userMessageId": str(uuid4()),
                    "assistantMessageId": str(uuid4()),
                }
            return {}

        async def close(self):
            return None

    class FakeEngine:
        async def stream_turn(self, **kwargs):
            captured_stream_kwargs.update(kwargs)
            yield {
                "type": "result",
                "result": PersonalChatResult(
                    answer="已帮你记下两条信息，并起草了待办勾选与随记。",
                    tool_calls=[
                        {"tool": DRAFT_NEW_MEMO, "kind": "memo"},
                        {"tool": DRAFT_COMPLETE_TODO, "kind": "todo_complete"},
                    ],
                    draft_actions=[
                        {
                            "kind": "memo",
                            "title": "买花",
                            "detail": "周末去花市买洋桔梗",
                            "requires_confirmation": True,
                        },
                        {
                            "kind": "todo_complete",
                            "title": "下午去洗牙",
                            "detail": "下午去洗牙",
                            "targetId": secret_todo_uuid,
                            "done": True,
                            "previousTitle": "下午去洗牙",
                            "previousCreatedAt": "2026-12-20T10:00:00+08:00",
                            "requires_confirmation": True,
                        },
                    ],
                    privacy_audit={"passed": True, "violations": []},
                    context_stats={"mode": "solo"},
                    memory_action=[
                        {"op": "remember", "grantVersion": 7, "content": "喜欢喝乌龙茶"},
                        {"op": "remember", "grantVersion": 7, "content": "这周准备答辩", "horizon": "recent"},
                    ],
                ),
            }

    settings = Settings(
        _env_file=None,
        llm_provider="DeepSeek",
        llm_model="deepseek-flash",
        llm_api_base="https://fixture.invalid/v1",
        llm_api_key="synthetic",
        memory_wake_enabled=True,
    )
    rt = AppRuntime(
        settings,
        supabase=FakeSupabase(),
        memory=SimpleNamespace(vector_backend="test", initialize=AsyncMock(), close=AsyncMock()),
        personal_engine=FakeEngine(),
    )
    rt.memory_wake = SimpleNamespace(notify=lambda uid: wake_calls.append(uid))

    app = create_app(runtime_override=rt)
    app.state.runtime = rt
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/v1/personal-agent",
            headers={"Authorization": "Bearer test-jwt"},
            json={
                "requestId": req_id,
                "relationshipId": rel_id,
                "message": "记住我喜欢喝乌龙茶，这周准备答辩，再帮我勾掉洗牙",
                "consent": True,
            },
        )
    assert resp.status_code == 200
    events = _sse_events(resp.text)

    # 1. style_playbook was forwarded into stream_turn
    assert captured_stream_kwargs["style_playbook"] == [
        {"dimension": "verbosity", "option_key": "concise", "helpful": 3, "harmful": 0}
    ]

    # 2. SSE insight MUST NOT leak secret_todo_uuid anywhere, and includes both public traces
    assert secret_todo_uuid not in resp.text
    insight = next(e for e in events if e["type"] == "insight")
    assert insight["memoryActionStatus"] == "saved"
    assert [t["tool"] for t in insight["toolCalls"]] == [DRAFT_NEW_MEMO, DRAFT_COMPLETE_TODO]
    comp_sse = next(d for d in insight["draftActions"] if d["kind"] == "todo_complete")
    assert "targetId" not in comp_sse

    # 3. DB persistence payload preserves targetId for resolve_agent_draft AND full multi-op memoryAction
    saved_meta = captured_finish_args["p_metadata"]
    assert isinstance(saved_meta["memoryAction"], list) and len(saved_meta["memoryAction"]) == 2
    comp_saved = next(d for d in saved_meta["draftActions"] if d["kind"] == "todo_complete")
    assert comp_saved["targetId"] == secret_todo_uuid

    # 4. MemoryWake notified for multi-op batch
    assert wake_calls == [owner_id]


def test_public_traces_includes_new_memo_and_complete_todo():
    res = SimpleNamespace(
        tool_calls=[
            {"tool": DRAFT_NEW_MEMO, "kind": "memo"},
            {"tool": DRAFT_COMPLETE_TODO, "kind": "todo_complete"},
        ],
        source_details={},
    )
    assert public_traces(res) == [
        {"tool": DRAFT_NEW_MEMO, "kind": "memo"},
        {"tool": DRAFT_COMPLETE_TODO, "kind": "todo_complete"},
    ]


@pytest.mark.asyncio
async def test_consolidation_allows_25_portraits_plus_8_readonly_semantic_chats_and_blocks_conflict_link():
    captured_prompt_payload: dict = {}

    class FakeLLM:
        async def invoke(self, messages, **_kwargs):
            captured_prompt_payload.update(json.loads(messages[1].content))
            return SimpleNamespace(
                parser_content={
                    "candidates": [
                        {
                            "memory_type": "preference",
                            "content": "最近晚上改喝无咖啡因大麦茶来助眠",
                            "decision": "conflicting",
                            "related": "m26",  # Points to a read_only semantic chat memory!
                            "event_at": None,
                            "importance_category": "preference",
                            "evidence": [{"source": "s1", "quote": "晚上改喝大麦茶"}],
                        }
                    ]
                }
            )

    portraits = [
        {
            "id": str(uuid4()),
            "version": 1,
            "type": "preference",
            "state": "confirmed",
            "content": f"已有稳定习惯条目编号{i}",
            "created_at": "2026-12-01T10:00:00+08:00",
            "updated_at": "2026-12-01T10:00:00+08:00",
        }
        for i in range(25)
    ]
    readonly_chats = [
        {
            "id": str(uuid4()),
            "version": 1,
            "type": "chat",
            "state": "confirmed",
            "content": f"聊天长期语义记忆编号{i}平时喝乌龙茶",
            "created_at": "2026-12-05T10:00:00+08:00",
            "updated_at": "2026-12-05T10:00:00+08:00",
            "read_only": True,
        }
        for i in range(8)
    ]

    svc = MemoryConsolidationService(Settings(_env_file=None), llm_override=FakeLLM())
    result = await svc.consolidate(
        memos=[
            {
                "id": str(uuid4()),
                "kind": "memo",
                "content": "最近睡眠浅，晚上改喝大麦茶，感觉舒服多了",
                "created_at": "2026-12-26T20:00:00+08:00",
                "updated_at": "2026-12-26T20:00:00+08:00",
            }
        ],
        existing_memories=[*portraits, *readonly_chats],
    )
    assert len(captured_prompt_payload["existing_memories"]) == 33
    assert captured_prompt_payload["existing_memories"][25].get("read_only") is True
    assert "read_only" not in captured_prompt_payload["existing_memories"][0]
    assert len(result.accepted_candidates) == 1
    cand = result.accepted_candidates[0]
    # Read-only chat memory MUST NOT be conflict-linked or targeted for replacement
    assert "related_memory" not in cand
    assert "conflict_kind" not in cand
