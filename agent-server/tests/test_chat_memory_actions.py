"""Private chat memory is an optional, evidence-bound part of a committed turn."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agents.chat_memory import MemoryTurn
from app.agents.chat_reads import plan_access
from app.agents.chat_search import ToolSequence
from app.auth import AuthUser, SupabaseRpcError
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.dual_domain import DualDomainMemoryService


def row(**overrides):
    return {
        "id": "local", "version": 8, "owner_id": "me", "relationship_id": "here",
        "field": "chat", "scope_type": "personal", **overrides,
    }


def prepare(message, grant=3, rows=None, disabled=False):
    return MemoryTurn.prepare(message, grant, plan_access(message), "me", "here", rows or [], disabled=disabled)


@pytest.mark.parametrize("message", [
    "这次别存，我周末喜欢去公园",
    "我不希望你记下这件事",
    "只聊聊，我喜欢绿色。",
    "不要保存我刚才讲的",
    "请记住我的验证码 123456",
    "请记住我的 API key",
    "don't save this",
])
def test_writes_are_never_available_for_refusal_or_credentials(message):
    assert not prepare(message).available


def test_grant_and_content_validation():
    msg = "帮我记住，我不喜欢排队。"
    for grant in (None, False, True, 0, -1, "3"):
        assert not prepare(msg, grant).available
    assert not prepare(msg, disabled=True).available
    t = prepare(msg)
    assert t.pending is None
    # Empty, too-short, too-long, credential, or UUID content is rejected
    for bad in ("", "x", None, "x" * 201, "密码是123456", "550e8400-e29b-41d4-a716-446655440000"):
        assert not t.propose("remember", bad)["accepted"]
    # Distilled self-contained statement (not forced verbatim substring) is accepted!
    assert t.propose("remember", "我平时不喜欢排队")["accepted"]
    assert t.pending == {"op": "remember", "content": "我平时不喜欢排队", "grantVersion": 3}
    # Max 1 memory mutation per turn.
    assert not t.propose("remember", msg)["accepted"]


def test_short_multiturn_reply_can_store_complete_fact():
    # Simulates user replying "拿铁" to "你平时喝什么咖啡？"
    t = prepare("拿铁")
    assert t.propose("remember", "我平时喝咖啡最喜欢拿铁")["accepted"]
    assert t.pending == {"op": "remember", "content": "我平时喝咖啡最喜欢拿铁", "grantVersion": 3}


def test_unrelated_confidential_clause_does_not_block_saving_normal_preference():
    t = prepare("我平时对海鲜过敏；另外我下周去体检这件事先别告诉对方。")
    assert t.propose("remember", "我平时对海鲜过敏")["accepted"]
    assert t.pending == {"op": "remember", "content": "我平时对海鲜过敏", "grantVersion": 3}


def test_replacements_require_a_visible_local_reference():
    msg = "我现在更喜欢徒步。"
    rows = [row(owner_id="you"), row(relationship_id="other"), row(field="inferred"),
            row(scope_type="shared"), row(version=True), row(id="mine")]
    t = prepare(msg, rows=rows)
    assert t.targets == {"mine": (1, 8)}
    assert "ref" not in t.describe("local", {})
    assert t.describe("mine", {})["ref"] == 1
    assert not t.propose("update_memory", msg, 1)["accepted"]
    t.expose("mine")
    for ref in (True, 0, 2, "mine", "1"):
        assert not t.propose("update_memory", msg, ref)["accepted"]
        assert not t.propose("forget_memory", ref=ref)["accepted"]
    assert t.propose("update_memory", msg, 1)["accepted"]
    assert t.pending == {"op": "update", "target": "mine", "version": 8, "grantVersion": 3, "content": msg}


@pytest.mark.parametrize("msg", ["请忘掉我的口味偏好。", "把我以前的穿衣习惯删掉。", "帮我忘记我的出行偏好",
                                  "请把我以前的游戏昵称忘了，其他的别动。"])
def test_deletion_requires_exposed_ref_and_records_target_version(msg):
    t = prepare(msg, rows=[row()])
    assert "forget_memory" in t.available
    assert not t.propose("forget_memory", ref=1)["accepted"]
    t.expose("local")
    assert t.propose("forget_memory", ref=1)["accepted"]
    assert t.pending == {"op": "forget", "target": "local", "version": 8, "grantVersion": 3}


@pytest.mark.asyncio
async def test_only_extend_full_page_with_scoped_hints():
    msg = "我的饮食习惯有变化。"
    rows = [row(id=str(i)) for i in range(32)]
    db = SimpleNamespace(rpc_as_admin=AsyncMock(return_value=[row(id="older")]))
    args = db, "me", "here", "req", "token", "习惯|饮食|习惯"
    assert not await prepare(msg, rows=rows[:-1]).older(*args)
    assert not await prepare(msg, None, rows).older(*args)
    db.rpc_as_admin.assert_not_called()
    t = prepare(msg, rows=rows)
    assert await t.older(*args) == [row(id="older")]
    assert t.targets["older"] == (33, 8)
    assert db.rpc_as_admin.await_args.args[1]["p_terms"] == ["习惯", "饮食"]
    db.rpc_as_admin.return_value = [row(relationship_id="other")]
    with pytest.raises(RuntimeError, match="scope"):
        await t.older(*args)


@pytest.mark.parametrize("revoked", [False, True])
def test_memory_commit_instructions_do_not_reach_sse(revoked):
    rt = AppRuntime(Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        supabase_url="https://example.supabase.co", supabase_publishable_key="anon", supabase_service_role_key="svc",
    ))
    uid, rid, req = (str(uuid4()) for _ in range(3))
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="token", email="test@example.org"))
    rt.supabase.rpc_as_user = AsyncMock(return_value={"claimed": True, "mode": "stream", "token": str(uuid4())})
    action = {"grantVersion": 7, "op": "remember", "content": "我习惯早起"}
    captured = []

    async def admin(fn, params):
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [], "chat_memory_version": 7}
        if fn == "finish_chat_request":
            captured.append(params["p_metadata"])
            if revoked:
                raise SupabaseRpcError("STALE_CONTEXT", "Consent revoked", 409)
            return {"status": "completed", "answer": "已保存", "threadId": str(uuid4()),
                    "userMessageId": str(uuid4()), "assistantMessageId": str(uuid4())}
        return {}

    async def stream(**kwargs):
        assert kwargs["chat_memory_version"] == 7
        yield {"type": "status", "text": "正在整理个人记忆…"}
        yield {"type": "delta", "text": "已保存"}
        yield {"type": "result", "result": SimpleNamespace(
            answer="已保存", recalled_memories=[], tool_calls=[], draft_actions=[], privacy_audit={},
            context_stats={}, memory_action=action,
        )}

    rt.supabase.rpc_as_admin = admin
    rt.personal_engine.stream_turn = stream
    with TestClient(create_app(runtime_override=rt)) as client:
        res = client.post("/v1/personal-agent", headers={"Authorization": "Bearer token"}, json={
            "requestId": req, "relationshipId": rid, "message": action["content"], "consent": True,
        })
    assert res.status_code == 200
    assert captured == [{"memoryAction": action}]
    frames = [
        json.loads(line[5:].strip())
        for line in res.text.splitlines()
        if line.startswith("data:")
    ]
    assert all("memoryAction" not in frame for frame in frames)
    assert "grantVersion" not in res.text and action["content"] not in res.text and "target" not in res.text
    insight_frames = [frame for frame in frames if frame.get("type") == "insight"]
    if revoked:
        assert insight_frames == []
    else:
        assert insight_frames == [{"type": "insight", "memoryActionStatus": "saved"}]
    assert ("已保存" in res.text) == (not revoked)


@pytest.mark.asyncio
async def test_recall_never_crosses_spaces_and_keeps_editable_ref_for_own_space():
    service = DualDomainMemoryService(Settings(_env_file=None))
    rows = [row(content="我工作时喜欢用软铅笔。"), row(id="other", relationship_id="there", content="速干钢笔")]
    result = await service.recall_for_chat(
        query="软铅笔", user_id="me", relationship_id="here", confirmed_memories=rows,
        chat_lease=("request", "token"),
    )
    assert [m.mem_id for m in result] == ["local"]
    t = prepare("买支笔", rows=rows)
    assert t.describe("local", {})["ref"] == 1
    assert "ref" not in t.describe("other", {})
    assert all(item.score < 0.25 for item in await service.recall_for_chat(
        query="晚饭吃什么", user_id="me", relationship_id="here", confirmed_memories=rows,
        chat_lease=("request", "token"),
    ))


def test_only_new_evidence_allows_retrying_a_rejected_reference():
    turn = prepare("请忘掉我原来的社团职务。", rows=[row()])
    sequence = ToolSequence()
    key = ("forget_memory", 1, "")
    assert sequence.reserve(*turn.proposal_key(*key))
    assert not turn.propose("forget_memory", ref=1)["accepted"]
    turn.expose("local")
    assert sequence.reserve(*turn.proposal_key(*key))
    assert turn.propose("forget_memory", ref=1)["accepted"]
    assert not sequence.reserve(*turn.proposal_key(*key))
    assert not turn.propose("forget_memory", ref=1)["accepted"]
