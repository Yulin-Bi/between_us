"""Only a confirmed edition may cross from the private editor to the negotiation."""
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
async def test_private_alignment_does_not_submit_or_read_history(setup_editor, monkeypatch):
    sb, post = setup_editor
    seen = []

    async def fake(_settings, **args):
        seen.append(args)
        return {"draft": "周末想在家。", "question": None}

    monkeypatch.setattr("app.main.align_brief", fake)
    r = await post(question="只是这周吗？", clarification="是的")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert seen == [dict(topic="见面", brief="这周我不想出门", question="只是这周吗？", clarification="是的", context=[])]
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
    assert data["needsPublicRequest"] and data["draft"] == "" and data["question"]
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
@pytest.mark.parametrize("scenario,status", [("repair", 200), ("leak", 422), ("omission", 422)])
async def test_private_original_reaches_mediator_but_never_shared_response_or_rpc(scenario, status):
    original = "我准备辞职，请保密。我希望通勤在一小时以内。"
    approved = "我希望通勤在一小时以内。"
    calls, writes = [], []

    class DB(Identity):
        async def rpc_as_admin(self, name, params):
            if name == "start_negotiation_generation":
                assert params.get("reference_context", True) is (scenario != "repair")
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
            if scenario == "omission":
                summary = "先看预算再一起考虑搬家。"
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
                **({"revisionFeedback": "本轮不要参考近况。"} if scenario == "repair" else {}),
            })
    assert r.status_code == status and len(calls) == (3 if scenario == "leak" else 2)
    assert all(original in call and approved in call and "复诊" in call for call in calls)
    assert [w["action"] for w in writes] == (["finish"] if status == 200 else ["fail"])
    visible = r.text + json.dumps(writes, ensure_ascii=False)
    assert not any(term in visible for term in ("复诊", "辞职", "离职", "private_original", "rewrote_for_privacy"))
    if scenario == "omission":
        assert r.json()["detail"]["code"] == "MEDIATION_CONDITIONS_UNMET"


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
        return {"draft": "过期答复", "question": None}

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
    for extra in [dict(brief=" "), dict(brief="字"*2001), dict(clarification="未被询问"),
                  dict(question="问", clarification="长"*601), dict(shareWithPeer=True), dict(originalBrief="x")]:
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
async def test_context_default_denial_and_revoked_during_inference(setup_editor, monkeypatch):
    sb, post = setup_editor
    sb.items = [{"kind": "life", "id": str(uuid4()), "version": 1, "text": "临时加班"}]
    seen = []

    async def fake(_settings, **args):
        seen.append(args["context"])
        if args["context"]:
            sb.items.clear()
        return {"draft": "周末在家", "question": None}

    monkeypatch.setattr("app.main.align_brief", fake)
    r = await post(brief="请别参考我最近的生活记录，只看这句话。")
    assert r.status_code == 200 and seen == [[]]
    assert r.json()["referenceContext"] is False
    assert not any(p["p_context"] for _, p in sb.calls)
    r = await post()
    assert r.status_code == 409 and "周末在家" not in r.text
    assert seen[-1] == [{"kind": "life", "text": "临时加班"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("extra,expected", [
    ({"originalBrief": "不参考我的画像和记忆。周末休息。", "referenceContext": True}, False),
    ({"originalBrief": "我想周末休息。", "referenceContext": False}, False),
    ({"originalBrief": "我去复诊，请保密。我希望周末休息。"}, True),
])
async def test_approval_does_not_undo_an_earlier_refusal(setup_editor, extra, expected):
    sb, post = setup_editor
    assert (await post(action="approve", consent=True, brief="我希望周末休息。", **extra)).status_code == 200
    assert sb.calls[-1][1]["payload"]["referenceContext"] is expected
