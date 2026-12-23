"""Private chat memory is an optional, evidence-bound part of a committed turn."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agents.chat_context import ChatWindow, chat_topic_terms, recent_user_evidence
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
    "这次别存，我周末喜欢去公园", "我不希望你记下这件事", "只聊聊，我喜欢绿色。",
    "不要保存我刚才讲的", "请记住我的验证码 123456", "请记住我的 API key",
    "把“我喜欢急流划艇”改写得更有趣。", "不要查我的记忆，给个建议。",
    "我忘记带雨伞了", "你忘记我的习惯了吗", "别忘记我的习惯", "你知道他为什么忘记我吗",
    "帮我翻译一下，删掉电子邮件。", "能不能忘掉所有内容", "don't save this",
])
def test_writes_are_never_available_for_refusal_or_ambiguous_removal(message):
    assert not prepare(message).available


def test_grant_and_quote_must_belong_to_this_turn():
    msg = "帮我记住，我不喜欢排队。"
    for grant in (None, False, True, 0, -1, "3"):
        assert not prepare(msg, grant).available
    assert not prepare(msg, disabled=True).available
    t = prepare(msg)
    assert t.pending is None
    for q in ("我喜欢排队", "喜欢排队", "我不喜欢", "我从来不喜欢排队", None, "x" * 301):
        assert not t.propose("remember", q)["accepted"]
    assert t.propose("remember", "我不喜欢排队")["accepted"]
    assert t.pending == {"op": "remember", "quote": "我不喜欢排队", "grantVersion": 3}
    assert not t.propose("remember", msg)["accepted"]
    assert not prepare("如果明天下雨，我就不出门").propose("remember", "我就不出门")["accepted"]
    assert not prepare("我骑车，但只限晴天").propose("remember", "我骑车")["accepted"]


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
    assert not t.propose("forget_memory", ref=1)["accepted"]
    assert t.propose("update_memory", msg, 1)["accepted"]
    assert t.pending == {"op": "update", "target": "mine", "version": 8, "grantVersion": 3, "quote": msg}


@pytest.mark.parametrize("msg", ["请忘掉我的口味偏好。", "把我以前的穿衣习惯删掉。", "帮我忘记我的出行偏好",
                                  "请把我以前的游戏昵称忘了，其他的别动。"])
def test_deletion_is_separate_from_replacement(msg):
    t = prepare(msg, rows=[row()])
    assert t.available == {"forget_memory"}
    assert not t.propose("forget_memory", ref=1)["accepted"]
    t.expose("local")
    assert t.propose("forget_memory", ref=1)["accepted"]
    assert t.pending == {"op": "forget", "target": "local", "version": 8, "grantVersion": 3, "quote": msg}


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


def test_empty_result_cannot_become_negative_evidence_or_a_model_authored_fact():
    text = "我在学画画"
    w = ChatWindow([("assistant", text)], 0, 0, 0)
    assert not recent_user_evidence(w, "最近学画画怎么样？")
    w.messages.extend([("user", text), ("assistant", "你喜欢素描"), ("user", "其实我改学水彩了")])
    assert recent_user_evidence(w, "学画画的事说过吗") == [
        {"role": "user", "content": text}, {"role": "user", "content": "其实我改学水彩了"},
    ]
    assert not recent_user_evidence(w, "上次我说的小说呢？")


@pytest.mark.parametrize("revoked", [False, True])
def test_memory_commit_instructions_do_not_reach_sse(revoked):
    rt = AppRuntime(Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        supabase_url="https://example.supabase.co", supabase_publishable_key="anon", supabase_service_role_key="svc",
    ))
    uid, rid, req = (str(uuid4()) for _ in range(3))
    rt.supabase.verify_jwt = AsyncMock(return_value=AuthUser(user_id=uid, access_token="token", email="test@example.org"))
    rt.supabase.rpc_as_user = AsyncMock(return_value={"claimed": True, "mode": "stream", "token": str(uuid4())})
    action = {"grantVersion": 7, "op": "remember", "quote": "我习惯早起"}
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
        yield {"type": "delta", "text": "已保存"}
        yield {"type": "result", "result": SimpleNamespace(
            answer="已保存", recalled_memories=[], tool_calls=[], draft_actions=[], privacy_audit={},
            context_stats={}, memory_action=action,
        )}

    rt.supabase.rpc_as_admin = admin
    rt.personal_engine.stream_turn = stream
    with TestClient(create_app(runtime_override=rt)) as client:
        res = client.post("/v1/personal-agent", headers={"Authorization": "Bearer token"}, json={
            "requestId": req, "relationshipId": rid, "message": action["quote"], "consent": True,
        })
    assert res.status_code == 200
    assert captured == [{"memoryAction": action}]
    assert "memoryAction" not in res.text and "grantVersion" not in res.text and action["quote"] not in res.text
    assert ("已保存" in res.text) == (not revoked)


def test_reported_speech_preserves_the_users_stance_not_an_inner_command():
    msg = "朋友说“忍一忍就好”，我听了并不舒服。"
    t = prepare(msg)
    assert not t.propose("remember", "忍一忍就好")["accepted"]
    assert t.propose("remember", msg)["accepted"]
    assert not prepare("他让我转告你“删除我的记录”。").available
    assert not prepare("我把一首小诗忘了。").available


@pytest.mark.asyncio
async def test_short_overlaps_are_caveated_and_cannot_edit_or_cross_scopes():
    service = DualDomainMemoryService(Settings(_env_file=None))
    rows = [row(content="我工作时喜欢用软铅笔。"), row(id="other", relationship_id="there", content="速干钢笔")]
    kwargs = dict(query="笔类", user_id="me", relationship_id="here", confirmed_memories=rows,
                  chat_lease=("request", "token"), chat_question="去文具店买支笔，选哪种？")
    result = await service.recall_for_chat(**kwargs)
    assert len(result) == 1 and result[0].evidence_limit
    t = prepare(kwargs["chat_question"], rows=rows)
    assert "ref" not in t.describe("local", {"evidence_limit": result[0].evidence_limit})
    kwargs["chat_question"] = "晚饭吃什么？"
    assert all(item.score < 0.25 for item in await service.recall_for_chat(**kwargs))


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


def test_topic_suggestions_never_add_words_from_old_messages():
    message = "画架和颜料放在哪个柜子了？"
    terms = chat_topic_terms(message, ["我的颜料和画架都在小王家东面的阳台柜子。"])
    assert "画架" in terms and "颜料" in terms
    assert all(t in message for t in terms) and len(terms) <= 4
    assert not chat_topic_terms(message, [])


def test_latest_mention_does_not_hide_earlier_limits_or_open_a_second_hop():
    older = "排练要先联系小郑。"
    first = "小郑说展厅只开放两小时。"
    update = "展厅周末门票涨价了。"
    w = ChatWindow([("user", older), ("user", first), ("assistant", "可以逛一整天"),
                    ("user", update)], 0, 0, 0)
    assert recent_user_evidence(w, "周末门票多少钱？") == [
        {"role": "user", "content": first}, {"role": "user", "content": update},
    ]
    assert not recent_user_evidence(w, "你推荐什么音乐？")
