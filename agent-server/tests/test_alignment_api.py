"""Only a confirmed edition may cross from the private alignment drawer to the negotiation."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth import AuthUser, SupabaseRpcError
from app.agents.neutral_mediator import NeutralMediatorEngine
from app.config import Settings
from app.main import AppRuntime, create_app


class Identity:
    def __init__(self):
        self.owner = str(uuid4())
        self.nid = str(uuid4())
        self.calls = []
        self.fresh = []
        self.rev = str(uuid4())
        self.current = self.rev
        self.denied = False
        self.items = []

    async def verify_jwt(self, token, *, fresh=False):
        self.fresh.append(fresh)
        return AuthUser(self.owner, token)

    async def rpc_as_user(self, token, name, params):
        self.calls.append((name, params))
        if self.denied:
            raise SupabaseRpcError("FORBIDDEN", "权限已变", 403)
        if name == "negotiation_action":
            return {"id": self.nid}
        assert name == "negotiation_alignment_input" and params["p_negotiation_id"] == self.nid
        if params["p_version"] != 2 or params["p_revision"] != self.current:
            raise SupabaseRpcError("CONFLICT", "版本变化", 409)
        return {"topic": "见面", "items": list(self.items) if params["p_context"] else []}

    async def close(self):
        pass


@pytest.fixture
async def setup_editor():
    sb = Identity()
    app = create_app(runtime_override=AppRuntime(Settings(_env_file=None), supabase=sb))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                               headers={"Authorization": "Bearer test"}) as client:
            async def post(**params):
                return await client.post("/v1/negotiation", json={
                    "action": "align", "negotiationId": sb.nid, "version": 2,
                    "briefRevision": sb.rev, "brief": "这周我不想出门", **params,
                })
            yield sb, post


@pytest.mark.asyncio
async def test_private_multiturn_alignment_does_not_submit_or_write_history(setup_editor, monkeypatch):
    sb, post = setup_editor
    seen = []

    async def fake(_settings, **args):
        seen.append(args)
        return {"reply": "已按你的意思整理成温和版本。", "draft": "周末想在家休息。"}

    monkeypatch.setattr("app.main.align_brief", fake)
    turns = [
        {"role": "user", "content": "这周我不想出门"},
        {"role": "assistant", "content": "你是只想这周末在家休息吗？"},
        {"role": "user", "content": "是的，语气柔和一点"},
    ]
    r = await post(messages=turns)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json() == {"reply": "已按你的意思整理成温和版本。", "draft": "周末想在家休息。"}
    assert seen == [dict(topic="见面", brief="这周我不想出门", messages=turns, context=[])]
    assert sb.fresh == [True]
    assert [x[0] for x in sb.calls] == ["negotiation_alignment_input"] * 2
    assert all(p["p_context"] for _, p in sb.calls)
    assert (await post(action="approve", consent=True, originalBrief="最初原稿",
                       brief="确认内容", shareWithPeer=True, shareOriginal=True)).status_code == 200
    name, params = sb.calls[-1]
    assert name == "negotiation_action"
    assert params["payload"]["brief"] == "确认内容"
    assert params["payload"]["originalBrief"] == "最初原稿"


@pytest.mark.asyncio
async def test_only_private_reason_uses_snapshot_without_model_or_writes(setup_editor):
    sb, post = setup_editor
    r = await post(brief="周五我得去复诊，请保密。")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    data = r.json()
    assert data["needsPublicRequest"] and data["draft"] is None and data["reply"]
    assert "复诊" not in r.text
    assert [c[0] for c in sb.calls] == ["negotiation_alignment_input"] * 2
    assert all(p["p_context"] for _, p in sb.calls)
    assert (await post(action="approve", consent=True, referenceOriginal=True)).status_code == 400
    assert (await post(action="draft", referenceOriginal=True)).status_code == 400
    assert (await post(action="approve", consent=True, originalBrief="先保密。",
                       referenceOriginal=True, shareWithPeer=False)).status_code == 200
    payload = sb.calls[-1][1]["payload"]
    assert payload["referenceOriginal"] and not payload["shareWithPeer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario,status", [("repair", 200), ("leak", 422)])
async def test_private_original_reaches_mediator_but_never_shared_response_or_rpc(scenario, status):
    original = "我准备辞职，请保密。我希望通勤在一小时以内。"
    approved = "我希望通勤在一小时以内。"
    calls, writes = [], []

    class DB(Identity):
        async def rpc_as_admin(self, name, params):
            if name == "start_negotiation_generation":
                assert "revisionFeedback" not in params
                return {"topic": "租房", "briefs": [
                    {"approved_brief": approved, "original_brief": original},
                    {"approved_brief": "租金最好不涨。", "original_brief": "周五复诊，别告诉对方。"},
                ]}
            assert name == "generation_action"
            writes.append(params)
            return {"saved": params.get("result")}

    class Model:
        async def invoke(self, messages, **kwargs):
            calls.append(messages[1].content)
            summary = "找住处时先把单程路上的时间控制在一小时以内。"
            reason = "先把能接受的范围说清楚，再决定是否换房。"
            if scenario == "leak" or (scenario == "repair" and len(calls) == 1):
                reason = "考虑到离职后的压力，先确认租金。"
            return SimpleNamespace(parser_content={
                "title": "先圈定找房范围", "summary": summary, "reason": reason, "steps": ["一起核对通勤路线。"],
            })

    sb = DB()
    settings = Settings(_env_file=None)
    engine = NeutralMediatorEngine(settings, llm_override=Model())
    app = create_app(runtime_override=AppRuntime(settings, supabase=sb, mediator_engine=engine))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/v1/negotiation", headers={"Authorization": "Bearer test"}, json={
                "action": "generate", "negotiationId": sb.nid, "version": 1, "requestId": str(uuid4()),
            })
    assert r.status_code == status and len(calls) == (3 if scenario == "leak" else 2)
    assert all(original in call and approved in call and "复诊" in call for call in calls)
    assert [w["action"] for w in writes] == (["finish"] if status == 200 else ["fail"])
    visible = r.text + json.dumps(writes, ensure_ascii=False)
    assert not any(term in visible for term in ("复诊", "辞职", "离职", "private_original", "rewrote_for_privacy"))


@pytest.mark.asyncio
async def test_private_alignment_stale_or_revoked_is_never_returned(setup_editor, monkeypatch):
    sb, post = setup_editor
    calls = []

    async def fake(_settings, **args):
        calls.append(args)
        if len(calls) == 1:
            sb.current = str(uuid4())
        else:
            sb.denied = True
        return {"reply": "过期答复", "draft": "过期答复"}

    monkeypatch.setattr("app.main.align_brief", fake)
    assert (await post(version=1)).status_code == 409 and not calls
    for status in (409, 403):
        sb.current = sb.rev
        r = await post()
        assert r.status_code == status and "过期答复" not in r.text
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_private_alignment_duplicate_failures_and_validation(setup_editor, monkeypatch):
    sb, post = setup_editor
    entered, finish = asyncio.Event(), asyncio.Event()

    async def fail(_settings, **args):
        entered.set()
        await finish.wait()
        raise ValueError("隐私供应商错误")

    monkeypatch.setattr("app.main.align_brief", fail)
    for extra in [
        dict(brief=" "),
        dict(brief="字" * 2001),
        dict(messages=[{"role": "system", "content": "bad"}]),
        dict(messages=[{"role": "user", "content": "   "}]),
        dict(shareWithPeer=True),
        dict(originalBrief="x"),
    ]:
        assert (await post(**extra)).status_code == 422
    assert (await post(action="approve", consent=True, shareOriginal=True)).status_code == 400
    assert not sb.calls
    first = asyncio.create_task(post())
    await asyncio.wait_for(entered.wait(), 3)
    try:
        assert (await post()).status_code == 409
    finally:
        finish.set()
    r = await first
    assert r.status_code == 502 and "隐私供应商错误" not in r.text
    assert (await post()).status_code == 502


@pytest.mark.asyncio
async def test_explicit_reference_context_setting_and_revocation_during_inference(setup_editor, monkeypatch):
    sb, post = setup_editor
    sb.items = [{"kind": "life", "id": str(uuid4()), "version": 1, "text": "临时加班"}]
    seen = []

    async def fake(_settings, **args):
        seen.append(args["context"])
        if args["context"]:
            sb.items.clear()
        return {"reply": "好的。", "draft": "周末在家"}

    monkeypatch.setattr("app.main.align_brief", fake)
    r = await post(referenceContext=False)
    assert r.status_code == 200 and seen == [[]]
    assert r.json()["referenceContext"] is False
    assert not any(p["p_context"] for _, p in sb.calls)
    r = await post()
    assert r.status_code == 409 and "周末在家" not in r.text
    assert seen[-1] == [{"kind": "life", "text": "临时加班"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("extra,expected", [
    ({"originalBrief": "我想周末休息。", "referenceContext": False}, False),
    ({"originalBrief": "我去复诊，请保密。我希望周末休息。"}, True),
])
async def test_approval_preserves_explicit_reference_context_flag(setup_editor, extra, expected):
    sb, post = setup_editor
    assert (await post(action="approve", consent=True, brief="我希望周末休息。", **extra)).status_code == 200
    assert sb.calls[-1][1]["payload"]["referenceContext"] is expected


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = [line[5:].lstrip() for line in block.splitlines() if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    return events


@pytest.mark.asyncio
async def test_streaming_alignment_sse_emits_deltas_done_and_aborts_on_stale_snapshot(
    setup_editor, monkeypatch
):
    sb, post = setup_editor
    stale = False

    async def fake_stream(_settings, **args):
        yield {"type": "delta", "text": "我先帮你"}
        yield {"type": "delta", "text": "整理一下。"}
        if stale:
            sb.current = str(uuid4())
        yield {"type": "done", "reply": "我先帮你整理一下。", "draft": "周末想在家休息。"}

    monkeypatch.setattr("app.main.stream_align_brief", fake_stream)
    r = await post(stream=True)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "no-cache" in r.headers["cache-control"]
    events = _parse_sse(r.text)
    assert events == [
        {"type": "delta", "text": "我先帮你"},
        {"type": "delta", "text": "整理一下。"},
        {"type": "done", "reply": "我先帮你整理一下。", "draft": "周末想在家休息。"},
    ]

    stale = True
    r_stale = await post(stream=True)
    assert r_stale.status_code == 200
    stale_events = _parse_sse(r_stale.text)
    assert stale_events[-2] == {"type": "reset"}
    assert stale_events[-1]["type"] == "error"
    assert stale_events[-1]["code"] == "CONFLICT"
    assert "周末想在家休息" not in r_stale.text

    # Snapshot items mutating during stream must emit STALE_CONTEXT without leaking draft.
    sb.current = sb.rev
    sb.items = [{"kind": "life", "id": str(uuid4()), "version": 1, "text": "临时加班"}]

    async def fake_stream_items(_settings, **args):
        yield {"type": "delta", "text": "我先帮你整理一下。"}
        sb.items.clear()
        yield {"type": "done", "reply": "我先帮你整理一下。", "draft": "周末想在家休息。"}

    monkeypatch.setattr("app.main.stream_align_brief", fake_stream_items)
    r_items = await post(stream=True)
    assert r_items.status_code == 200
    item_events = _parse_sse(r_items.text)
    assert item_events[-2] == {"type": "reset"}
    assert item_events[-1]["type"] == "error"
    assert item_events[-1]["code"] == "STALE_CONTEXT"
    assert "周末想在家休息" not in r_items.text

    # Lock must be cleanly released after streaming completes or errors.
    monkeypatch.setattr("app.main.stream_align_brief", fake_stream)
    stale = False
    sb.current = sb.rev
    r_again = await post(stream=True)
    assert r_again.status_code == 200
    assert _parse_sse(r_again.text)[-1]["type"] == "done"
