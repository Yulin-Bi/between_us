"""Only a confirmed edition may cross from the private editor to the negotiation."""
import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth import AuthUser, SupabaseRpcError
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
    app = create_app(runtime_override=AppRuntime(Settings(), supabase=sb))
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
    assert not any(p["p_context"] for _, p in sb.calls)
    r = await post()
    assert r.status_code == 409 and "周末在家" not in r.text
    assert seen[-1] == [{"kind": "life", "text": "临时加班"}]
