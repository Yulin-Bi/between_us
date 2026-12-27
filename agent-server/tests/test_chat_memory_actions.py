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
    # Duplicate content in the same turn is rejected.
    assert not t.propose("remember", "我平时不喜欢排队")["accepted"]
    # Up to MAX_MEMORY_ACTIONS_PER_TURN (3) independent mutations are allowed per turn; 4th is rejected.
    assert t.propose("remember", "我喜欢靠窗的位置")["accepted"]
    assert t.propose("remember", "我最近在准备马拉松", horizon="recent")["accepted"]
    assert isinstance(t.pending, list) and len(t.pending) == 3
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
    rows = [row(id="peer-row", owner_id="you"), row(id="other-space", relationship_id="other"),
            row(id="portrait", field="inferred"), row(id="shared-row", scope_type="shared"),
            row(id="bad-ver", version=True), row(id="mine")]
    t = prepare(msg, rows=rows)
    # Chat row is updatable & forgettable; offline inferred portrait is forgettable only;
    # foreign/other-space/shared/invalid rows are completely excluded.
    assert t.targets == {"portrait": (1, 8), "mine": (2, 8)}
    assert "ref" not in t.describe("peer-row", {})
    assert "ref" not in t.describe("other-space", {})
    assert "ref" not in t.describe("shared-row", {})
    portrait_desc = t.describe("portrait", {"domain": "personal_inferred"})
    assert portrait_desc["ref"] == 1 and portrait_desc["can_update"] is False and portrait_desc["can_forget"] is True
    mine_desc = t.describe("mine", {})
    assert mine_desc["ref"] == 2 and mine_desc["can_update"] is True and mine_desc["can_forget"] is True
    assert not t.propose("update_memory", msg, 2)["accepted"]
    t.expose("portrait")
    t.expose("mine")
    # Offline portrait cannot be updated via update_memory.
    assert not t.propose("update_memory", msg, 1)["accepted"]
    for ref in (True, False, 0, 3, "mine", "2"):
        assert not t.propose("update_memory", msg, ref)["accepted"]
        assert not t.propose("forget_memory", ref=ref)["accepted"]
    assert t.propose("update_memory", msg, 2)["accepted"]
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


def test_cross_domain_and_batch_forget_cover_offline_portraits_and_block_shared():
    chat_row = row(id="chat-1", version=2, field="chat")
    global_portrait = row(id="inf-global", version=5, field="inferred", relationship_id=None)
    space_portrait = row(id="inf-space", version=4, field="inferred", relationship_id="here")
    shared_row = row(id="shared-1", version=1, scope_type="shared", owner_id=None, field="shared")
    other_space_portrait = row(id="inf-other", version=3, field="inferred", relationship_id="there")

    # Even on a refusal turn or credential-only turn with ONLY offline portraits, forget_memory stays available!
    refusal_turn = prepare("这次别记下来，帮我忘掉之前的咖啡画像", rows=[global_portrait, shared_row])
    assert refusal_turn.available == frozenset({"forget_memory"})
    assert list(refusal_turn.targets) == ["inf-global"]
    refusal_turn.expose("inf-global")
    assert refusal_turn.propose("forget_memory", ref=1)["accepted"] is True
    assert refusal_turn.pending == {"op": "forget", "target": "inf-global", "version": 5, "grantVersion": 3}

    # Even when chat-memory saving is disabled (grant=None), offline portraits can still be forgotten.
    disabled_chat_turn = prepare("请忘掉我的离线画像", grant=None, rows=[global_portrait, chat_row])
    assert disabled_chat_turn.available == frozenset({"forget_memory"})
    assert list(disabled_chat_turn.targets) == ["inf-global"]
    disabled_chat_turn.expose("inf-global")
    assert disabled_chat_turn.propose("forget_memory", ref=1)["accepted"] is True
    assert disabled_chat_turn.pending == {"op": "forget", "target": "inf-global", "version": 5}

    # Multi-target batch forget produces op="forget_batch" and deduplicates refs.
    batch_turn = prepare(
        "忘掉我全部关于咖啡的记忆",
        rows=[chat_row, global_portrait, space_portrait, shared_row, other_space_portrait],
    )
    assert list(batch_turn.targets) == ["chat-1", "inf-global", "inf-space"]
    for mid in ("chat-1", "inf-global", "inf-space"):
        batch_turn.expose(mid)
    # Reject > 6 targets, bools, or unexposed ref.
    assert not batch_turn.propose("forget_memory", refs=[1, 2, 3, 4, 5, 6, 7])["accepted"]
    assert not batch_turn.propose("forget_memory", refs=[True, 2])["accepted"]
    assert batch_turn.propose("forget_memory", refs=[1, 2, 3, 2])["accepted"] is True
    assert batch_turn.pending == {
        "op": "forget_batch",
        "grantVersion": 3,
        "targets": [
            {"id": "chat-1", "version": 2},
            {"id": "inf-global", "version": 5},
            {"id": "inf-space", "version": 4},
        ],
    }


def test_memory_wake_notify_fires_after_committed_chat_forget_batch():
    rt = AppRuntime(Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        memory_wake_enabled=True,
        supabase_url="https://example.supabase.co", supabase_publishable_key="anon", supabase_service_role_key="svc",
    ))
    uid, rid, req = (str(uuid4()) for _ in range(3))
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="token", email="test@example.org"))
    rt.supabase.rpc_as_user = AsyncMock(return_value={"claimed": True, "mode": "stream", "token": str(uuid4())})
    action = {
        "grantVersion": 4,
        "op": "forget_batch",
        "targets": [{"id": str(uuid4()), "version": 1}, {"id": str(uuid4()), "version": 2}],
    }

    async def admin(fn, _params):
        if fn == "chat_request_context":
            return {"history": [], "confirmed_memories": [], "chat_memory_version": 4}
        if fn == "finish_chat_request":
            return {"status": "completed", "answer": "已帮你停用相关记忆。", "threadId": str(uuid4()),
                    "userMessageId": str(uuid4()), "assistantMessageId": str(uuid4())}
        return {}

    async def stream(**_kwargs):
        yield {"type": "result", "result": SimpleNamespace(
            answer="已帮你停用相关记忆。", recalled_memories=[], tool_calls=[], draft_actions=[], privacy_audit={},
            context_stats={}, memory_action=action,
        )}

    rt.supabase.rpc_as_admin = admin
    rt.personal_engine.stream_turn = stream
    assert rt.memory_wake.notifications == 0
    assert not rt.memory_wake.signal.is_set()
    with TestClient(create_app(runtime_override=rt)) as client:
        res = client.post("/v1/personal-agent", headers={"Authorization": "Bearer token"}, json={
            "requestId": req, "relationshipId": rid, "message": "忘掉相关记录", "consent": True,
        })
    assert res.status_code == 200
    assert rt.memory_wake.notifications == 1
    assert rt.memory_wake.signal.is_set()
    frames = [json.loads(line[5:].strip()) for line in res.text.splitlines() if line.startswith("data:")]
    insight_frames = [frame for frame in frames if frame.get("type") == "insight"]
    assert insight_frames == [{"type": "insight", "memoryActionStatus": "forgotten"}]


@pytest.mark.asyncio
async def test_companion_global_chat_memory_is_readable_and_forgettable_across_spaces():
    from app.agents.chat_reads import plan_access
    from app.memory.dual_domain import DualDomainMemoryService

    comp_chat = row(
        id="comp-tea",
        version=3,
        relationship_id="solo-companion-space",
        companion_global=True,
        content="我爱喝纯茶，不爱喝奶茶。",
    )
    other_pair_chat = row(
        id="other-pair",
        version=2,
        relationship_id="other-friend-space",
        companion_global=False,
        content="朋友空间私聊：我也爱喝纯茶。",
    )
    peer_comp_chat = row(
        id="peer-comp",
        version=1,
        owner_id="partner-user",
        relationship_id="partner-solo",
        companion_global=True,
        content="对方私聊：爱喝纯茶。",
    )
    rows = [comp_chat, other_pair_chat, peer_comp_chat]

    # 1. DualDomainMemoryService in couple space ("couple-space") reads companion_global, blocks other-pair & peer.
    svc = DualDomainMemoryService(Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        supabase_url="https://example.supabase.co", supabase_publishable_key="anon", supabase_service_role_key="svc",
    ))
    hits = await svc.recall_for_chat(
        query="纯茶", user_id="me", relationship_id="couple-space", confirmed_memories=rows,
    )
    assert [h.mem_id for h in hits] == ["comp-tea"]
    assert hits[0].companion_global is True

    # 2. MemoryTurn in couple space exposes companion_global as forgettable (can_forget=True) but NOT updatable in-place.
    turn = MemoryTurn.prepare("忘掉纯茶偏好", 5, plan_access("忘掉纯茶偏好"), "me", "couple-space", rows)
    assert "comp-tea" in turn.targets
    assert "comp-tea" not in turn.updatable
    assert "other-pair" not in turn.targets
    assert "peer-comp" not in turn.targets
    ref = turn.targets["comp-tea"][0]
    turn.expose("comp-tea")
    desc = turn.describe("comp-tea", {"content": comp_chat["content"]})
    assert desc["can_forget"] is True
    assert desc["can_update"] is False
    res = turn.propose("forget_memory", ref=ref)
    assert isinstance(res, dict) and res.get("accepted") is True
    assert turn.pending == {"grantVersion": 5, "op": "forget", "target": "comp-tea", "version": 3}
