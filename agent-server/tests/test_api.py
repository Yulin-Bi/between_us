import asyncio
import base64
import hashlib
import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.agents.neutral_mediator import MediationOutput
from app.agents.personal_assistant import PersonalChatResult
from app import readiness
from app.auth import AuthUser, SupabaseBridge, SupabaseRpcError
from app.config import Settings
from app.main import AppRuntime, create_app
from app.memory.dual_domain import DualDomainMemoryService


class FakeSupabaseBridge:
    def __init__(self) -> None:
        self.saved_metadata: list[dict] = []
        self.user_rpcs: list[tuple[str, dict]] = []
        self.admin_rpcs: list[tuple[str, dict]] = []

    async def verify_jwt(self, access_token: str, *, fresh: bool = False) -> AuthUser:
        return AuthUser(user_id="10000000-0000-0000-0000-000000000001", access_token=access_token)

    async def rpc_as_user(self, access_token: str, fn_name: str, params: dict):
        self.user_rpcs.append((fn_name, params))
        if fn_name == "begin_chat_request":
            return {
                "claimed": True,
                "status": "running",
                "mode": "stream",
                "token": str(uuid.uuid4()),
            }
        return {"ok": True}

    async def rpc_as_admin(self, fn_name: str, params: dict):
        self.admin_rpcs.append((fn_name, params))
        if fn_name == "chat_request_context":
            return {
                "history": [],
                "confirmed_memories": [],
            }
        if fn_name == "finish_chat_request":
            if params["p_metadata"]:
                self.saved_metadata.append(params["p_metadata"])
            return {
                "status": "completed",
                "threadId": "20000000-0000-0000-0000-000000000001",
                "answer": params["p_answer"],
                "userMessageId": "30000000-0000-0000-0000-000000000001",
                "assistantMessageId": "30000000-0000-0000-0000-000000000002",
            }
        if fn_name == "start_negotiation_generation":
            return {"briefs": [{"brief": "希望周末多一点独处时间"}], "shared_facts": []}
        if fn_name == "generation_action":
            return {"proposalId": "40000000-0000-0000-0000-000000000001", "result": params.get("result")}
        return {"ok": True}

    async def close(self) -> None:
        return None


class FakePersonalEngine:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run_turn(self, **kwargs) -> PersonalChatResult:
        self.calls.append(kwargs)
        is_solo = kwargs.get("relationship_id") is None
        return PersonalChatResult(
            answer="听起来你这周辛苦了，今晚先好好休息一下。",
            recalled_memories=[{"id": "m1", "domain": "personal_preference", "content": "沟通时希望温和简短", "score": 0.9}],
            tool_calls=[{"tool": "read_my_memos", "count": 2}],
            privacy_audit={"passed": True, "violations": []},
            context_stats={
                "mode": "solo" if is_solo else "space",
                "engine": "openjiuwen.ReActAgent+ContextEngine",
            },
        )


class FakeMediatorEngine:
    async def generate_proposal(self, **kwargs) -> MediationOutput:
        return MediationOutput(
            proposal={
                "title": "周末各自充电再共进晚餐",
                "summary": "周六白天保留各自安静恢复的时间，晚上一起吃顿轻松的饭。",
                "reason": "兼顾独处恢复与陪伴连接。",
                "steps": ["周六上午各自休息", "晚上 7 点一起吃饭"],
            },
            privacy_audit={"passed": True, "rewrote_for_privacy": False, "violations": []},
            workflow_meta={"engine": "openjiuwen.Workflow"},
        )


class FakeStreamingPersonalEngine:
    async def stream_turn(self, **kwargs):
        yield {"type": "delta", "text": "我先看看"}
        yield {"type": "reset"}
        yield {"type": "status", "text": "正在查阅近期备忘…"}
        yield {"type": "delta", "text": "今晚十点半"}
        yield {"type": "delta", "text": "去散步哦。"}
        yield {
            "type": "result",
            "result": PersonalChatResult(
                answer="今晚十点半去散步哦。",
                recalled_memories=[],
                tool_calls=[{"tool": "read_my_memos", "count": 1}],
                privacy_audit={"passed": True, "violations": []},
                context_stats={"mode": "space", "engine": "openjiuwen.ReActAgent+ContextEngine"},
            ),
        }


@pytest.mark.asyncio
async def test_streaming_personal_agent_emits_status_reset_and_live_deltas(monkeypatch) -> None:
    monkeypatch.setattr("app.main._CHAT_PROGRESS_MS", 0)
    settings = Settings()
    fake_sb = FakeSupabaseBridge()
    runtime = AppRuntime(
        settings,
        supabase=fake_sb,  # type: ignore[arg-type]
        memory=DualDomainMemoryService(settings),
        personal_engine=FakeStreamingPersonalEngine(),  # type: ignore[arg-type]
        mediator_engine=FakeMediatorEngine(),  # type: ignore[arg-type]
    )
    app = create_app(runtime_override=runtime)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            sse_resp = await client.post(
                "/v1/personal-agent",
                headers={"Authorization": "Bearer fake-jwt"},
                json={
                    "requestId": str(uuid.uuid4()),
                    "relationshipId": str(uuid.uuid4()),
                    "message": "今晚有什么备忘",
                    "consent": True,
                },
            )
            assert sse_resp.status_code == 200
            frames = [
                json.loads(line[5:].strip())
                for line in sse_resp.text.splitlines()
                if line.startswith("data:")
            ]
            types = [f["type"] for f in frames]
            assert types == [
                "mode",
                "delta",
                "reset",
                "mode",
                "status",
                "status",
                "delta",
                "insight",
                "done",
            ]
            assert frames[3]["mode"] == "buffered"
            assert frames[4]["text"] == "正在查阅近期备忘…"
            assert frames[5]["text"] == "正在整理回复…"
            assert frames[6]["text"] == frames[-1]["answer"]
            assert frames[-1]["answer"] == "今晚十点半去散步哦。"
            assert len(fake_sb.saved_metadata) == 1


@pytest.mark.asyncio
async def test_health_and_sse_personal_agent_and_negotiation_endpoints() -> None:
    settings = Settings()
    runtime = AppRuntime(
        settings,
        supabase=FakeSupabaseBridge(),  # type: ignore[arg-type]
        memory=DualDomainMemoryService(settings),
        personal_engine=FakePersonalEngine(),  # type: ignore[arg-type]
        mediator_engine=FakeMediatorEngine(),  # type: ignore[arg-type]
    )
    app = create_app(runtime_override=runtime)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1) /health
            h = await client.get("/health")
            assert h.status_code == 200
            body = h.json()
            assert body["status"] == "ok"
            assert "openjiuwen" in body["engines"]["personal_assistant"]

            # 2) /v1/personal-agent SSE contract
            sse_resp = await client.post(
                "/v1/personal-agent",
                headers={"Authorization": "Bearer fake-jwt"},
                json={
                    "requestId": str(uuid.uuid4()),
                    "relationshipId": str(uuid.uuid4()),
                    "message": "今天好累",
                    "consent": True,
                },
            )
            assert sse_resp.status_code == 200
            frames = [
                json.loads(line[5:].strip())
                for line in sse_resp.text.splitlines()
                if line.startswith("data:")
            ]
            types = [f["type"] for f in frames]
            assert "mode" in types
            assert "insight" in types
            view = next(frame for frame in frames if frame["type"] == "insight")
            assert view["recalledMemories"] == []
            assert view["toolCalls"] == [{"tool": "read_my_memos", "count": 2}]
            assert "沟通时希望温和简短" not in sse_resp.text
            assert runtime.supabase.saved_metadata[-1]["recalledMemories"] == [{"id": "m1"}]
            assert "delta" in types
            assert types[-1] == "done"
            done_frame = frames[-1]
            assert done_frame["answer"] == "听起来你这周辛苦了，今晚先好好休息一下。"

            # 3) /v1/negotiation generate
            neg_resp = await client.post(
                "/v1/negotiation",
                headers={"Authorization": "Bearer fake-jwt"},
                json={
                    "action": "generate",
                    "negotiationId": str(uuid.uuid4()),
                    "version": 1,
                    "requestId": str(uuid.uuid4()),
                },
            )
            assert neg_resp.status_code == 200
            neg_data = neg_resp.json()
            assert neg_data["result"]["title"] == "周末各自充电再共进晚餐"
            assert neg_data["result"]["description"] == "周六白天保留各自安静恢复的时间，晚上一起吃顿轻松的饭。"
            assert neg_data["result"]["rationale_public"] == "兼顾独处恢复与陪伴连接。"
            assert neg_data["result"]["tasks"] == [
                {"title": "周六上午各自休息"},
                {"title": "晚上 7 点一起吃饭"},
            ]
            assert neg_data["result"]["privacy_risk_flag"] is False
            assert neg_data["_agentMeta"]["privacyAudit"]["passed"] is True


@pytest.mark.asyncio
async def test_negotiation_and_invitation_revisions_survive_the_http_boundary() -> None:
    settings = Settings()
    bridge = FakeSupabaseBridge()
    runtime = AppRuntime(
        settings,
        supabase=bridge,  # type: ignore[arg-type]
        memory=DualDomainMemoryService(settings),
        personal_engine=FakePersonalEngine(),  # type: ignore[arg-type]
        mediator_engine=FakeMediatorEngine(),  # type: ignore[arg-type]
    )
    app = create_app(runtime_override=runtime)
    headers = {"Authorization": "Bearer fake-jwt"}
    negotiation = {"negotiationId": str(uuid.uuid4()), "version": 2}
    revision = str(uuid.uuid4())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers) as client:
            for retired in (
                {"action": "task"},
                {"action": "task", "taskId": str(uuid.uuid4()), "status": "done"},
                {**negotiation, "action": "join", "status": "open"},
            ):
                assert (await client.post("/v1/negotiation", json=retired)).status_code == 422
            assert not bridge.user_rpcs
            assert not bridge.admin_rpcs
            approval = {
                **negotiation, "action": "approve", "brief": "synthetic",
                "briefRevision": revision, "consent": True, "shareWithPeer": True,
            }
            assert (await client.post("/v1/negotiation", json=approval)).status_code == 200
            assert bridge.user_rpcs[-1][1]["payload"]["briefRevision"] == revision
            assert bridge.user_rpcs[-1][1]["payload"]["shareWithPeer"] is True
            for expected in (0, 2):
                generate = {**negotiation, "action": "generate", "requestId": str(uuid.uuid4())}
                if expected:
                    generate["expectedAttempts"] = expected
                assert (await client.post("/v1/negotiation", json=generate)).status_code == 200
                assert bridge.admin_rpcs[-2][0] == "start_negotiation_generation"
                assert bridge.admin_rpcs[-2][1]["expected_attempts"] == expected
                assert "expected_attempts" not in bridge.admin_rpcs[-1][1]
            invitation = {"action": "reply", "cardId": str(uuid.uuid4()), "decision": "accepted"}
            assert (await client.post("/v1/wish-cards", json=invitation)).status_code == 422
            invitation["expectedRevision"] = 3
            assert (await client.post("/v1/wish-cards", json=invitation)).status_code == 200
            assert bridge.user_rpcs[-1][1]["payload"]["expectedRevision"] == 3


@pytest.mark.asyncio
async def test_supabase_bridge_retries_transient_connect_error_and_caches_jwt() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise httpx.ConnectError("simulated proxy reset", request=request)
        return httpx.Response(
            200,
            json={"id": "10000000-0000-0000-0000-000000000001", "email": "u@example.com"},
        )

    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="pk_test",
        supabase_service_role_key="sr_test",
    )
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    bridge = SupabaseBridge(settings, http=client)
    try:
        payload = base64.urlsafe_b64encode(b'{"exp":4102444800}').decode()
        token = f"synthetic.{payload}.signature"
        u1 = await bridge.verify_jwt(token)
        u2 = await bridge.verify_jwt(token)
        assert u1.user_id == "10000000-0000-0000-0000-000000000001"
        assert u2.user_id == u1.user_id
        # 1 failed attempt + 1 succeeded attempt; 2nd call hit 60s JWT cache
        assert attempts["n"] == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rpc", "failure", "attempts"),
    [
        ("begin_chat_request", httpx.ConnectTimeout, 2),
        ("begin_chat_request", httpx.ReadTimeout, 1),
        ("begin_chat_request", httpx.WriteError, 1),
        ("begin_chat_request", 503, 1),
        ("get_my_ace_playbook", httpx.ReadTimeout, 2),
        ("get_my_ace_playbook", 504, 2),
    ],
)
async def test_supabase_replays_rpc_only_when_safe(rpc, failure, attempts) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.method == "POST"
        if calls == 1:
            if isinstance(failure, int):
                return httpx.Response(failure)
            raise failure("simulated upstream failure", request=request)
        return httpx.Response(200, json={"ok": True})

    settings = Settings(
        supabase_url="http://supabase.test", supabase_publishable_key="public", supabase_service_role_key="private",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bridge = SupabaseBridge(settings, http=client)
        if attempts == 1:
            with pytest.raises(SupabaseRpcError) as error:
                await bridge.rpc_as_user("token", rpc, {})
            assert (error.value.code, error.value.status_code) == ("UPSTREAM_WRITE_UNCERTAIN", 502)
        else:
            assert await bridge.rpc_as_user("token", rpc, {}) == {"ok": True}
        assert calls == attempts


@pytest.mark.asyncio
async def test_auth_gateway_failure_does_not_report_expired_login() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == "/auth/v1/user"
        return httpx.Response(503)

    settings = Settings(
        supabase_url="http://supabase.test", supabase_publishable_key="public", supabase_service_role_key="private",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bridge = SupabaseBridge(settings, http=client)
        with pytest.raises(SupabaseRpcError) as error:
            await bridge.verify_jwt("token")
        assert (error.value.code, error.value.status_code) == ("UPSTREAM_NETWORK_ERROR", 502)
        assert calls == 3


@pytest.mark.asyncio
async def test_ready_probes_dependencies_without_affecting_liveness(monkeypatch) -> None:
    rest_available = True
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/auth/v1/health":
            return httpx.Response(200)
        assert request.headers["Authorization"] == "Bearer private"
        if not rest_available:
            await asyncio.sleep(1)
        return httpx.Response(200)

    monkeypatch.setattr(readiness, "_PROBE_TIMEOUT_SECONDS", 0.05)
    settings = Settings(
        supabase_url="http://supabase.test", supabase_publishable_key="public", supabase_service_role_key="private",
        memory_vector_backend="memory",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as upstream:
        runtime = AppRuntime(settings, supabase=SupabaseBridge(settings, http=upstream))
        app = create_app(runtime_override=runtime)
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.get("/health")).status_code == 200
            assert calls == []
            ready_response, concurrent = await asyncio.gather(client.get("/ready"), client.get("/ready"))
            assert ready_response.status_code == concurrent.status_code == 200
            assert ready_response.headers["Cache-Control"] == "no-store"
            assert ready_response.json()["checks"] == {
                "supabase_auth": "ok", "postgrest": "ok", "pgvector": "disabled",
            }
            assert sorted(calls) == [("GET", "/auth/v1/health"), ("HEAD", "/rest/v1/deletion_requests")]

            rest_available = False
            runtime.readiness = readiness.Readiness(settings, runtime.supabase, runtime.memory)
            degraded = await client.get("/ready")
            assert degraded.status_code == 503
            assert degraded.json()["checks"]["postgrest"] == "timeout"
            assert (await client.get("/health")).status_code == 200


@pytest.mark.asyncio
async def test_ready_fails_when_configured_pgvector_is_unavailable(monkeypatch) -> None:
    async def unavailable() -> bool:
        return False

    settings = Settings(
        supabase_url="http://supabase.test", supabase_publishable_key="public", supabase_service_role_key="private",
        memory_vector_backend="pgvector", database_url="postgresql+asyncpg://localhost/test",
        embedding_api_key="test", embedding_api_base="http://model.test", embedding_model="test",
        llm_api_key="test", llm_api_base="http://model.test", llm_model="test",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200))) as upstream:
        runtime = AppRuntime(settings, supabase=SupabaseBridge(settings, http=upstream))
        monkeypatch.setattr(runtime.memory, "check_pgvector_ready", unavailable)
        app = create_app(runtime_override=runtime)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            app.state.runtime = runtime
            response = await client.get("/ready")
            assert response.status_code == 503
            assert response.json()["checks"] == {
                "supabase_auth": "ok", "postgrest": "ok", "pgvector": "unavailable",
            }


@pytest.mark.asyncio
async def test_upstream_network_error_preserves_cors_header() -> None:
    class FailingAuthBridge(FakeSupabaseBridge):
        async def verify_jwt(self, access_token: str) -> AuthUser:
            raise SupabaseRpcError("UPSTREAM_NETWORK_ERROR", "连接 Supabase 网络波动，请稍后重试。", status_code=502)

    settings = Settings()
    runtime = AppRuntime(
        settings,
        supabase=FailingAuthBridge(),  # type: ignore[arg-type]
        memory=DualDomainMemoryService(settings),
        personal_engine=FakePersonalEngine(),  # type: ignore[arg-type]
        mediator_engine=FakeMediatorEngine(),  # type: ignore[arg-type]
    )
    app = create_app(runtime_override=runtime)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/v1/personal-agent",
                headers={
                    "Authorization": "Bearer fake-jwt",
                    "Origin": "http://127.0.0.1:5173",
                },
                json={
                    "requestId": str(uuid.uuid4()),
                    "relationshipId": str(uuid.uuid4()),
                    "message": "你好",
                    "consent": True,
                },
            )
            assert resp.status_code == 502
            assert resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
            assert resp.json()["code"] == "UPSTREAM_NETWORK_ERROR"


@pytest.mark.asyncio
async def test_relationships_and_wish_cards_routes_replace_edge_functions() -> None:
    settings = Settings()
    fake_sb = FakeSupabaseBridge()
    runtime = AppRuntime(
        settings,
        supabase=fake_sb,  # type: ignore[arg-type]
        memory=DualDomainMemoryService(settings),
        personal_engine=FakePersonalEngine(),  # type: ignore[arg-type]
        mediator_engine=FakeMediatorEngine(),  # type: ignore[arg-type]
    )
    app = create_app(runtime_override=runtime)
    rel_id = str(uuid.uuid4())
    card_id = str(uuid.uuid4())
    req_id = str(uuid.uuid4())
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            create_body = {"action": "create", "type": "friend", "name": " Pair "}
            for extra in ({}, {"requestId": req_id}, {"requestId": "bad"}):
                before = len(fake_sb.user_rpcs)
                created = await client.post(
                    "/v1/relationships", headers={"Authorization": "Bearer fake-jwt"},
                    json={**create_body, **extra},
                )
                if extra.get("requestId") == "bad":
                    assert created.status_code == 422 and len(fake_sb.user_rpcs) == before
                else:
                    assert created.status_code == 200
                    assert fake_sb.user_rpcs[-1][1]["payload"] == {
                        **create_body, "name": "Pair", **extra,
                    }

            # 1) invite generates 64-hex token and sends SHA-256 tokenHash to RPC
            inv = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "invite", "relationshipId": rel_id},
            )
            assert inv.status_code == 200
            inv_data = inv.json()
            token = inv_data["token"]
            assert len(token) == 64
            fn_name, rpc_params = fake_sb.user_rpcs[-1]
            assert fn_name == "relationship_action"
            assert rpc_params["action"] == "invite"
            assert rpc_params["payload"]["relationshipId"] == rel_id
            assert rpc_params["payload"]["tokenHash"] == hashlib.sha256(token.encode()).hexdigest()

            # 2) accept hashes incoming 64-hex token
            acc = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "accept", "token": token},
            )
            assert acc.status_code == 200
            assert fake_sb.user_rpcs[-1][1]["payload"] == {
                "tokenHash": hashlib.sha256(token.encode()).hexdigest()
            }

            # 3) accept also supports 8-char Crockford short invite code
            acc_code = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "accept", "code": " ab2c 9xyz "},
            )
            assert acc_code.status_code == 200
            assert fake_sb.user_rpcs[-1][1]["payload"] == {"shortCode": "AB2C-9XYZ"}

            # 4) invalid token / invalid short code / empty accept rejected with 422
            bad_acc = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "accept", "token": "not-hex"},
            )
            assert bad_acc.status_code == 422

            bad_code = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "accept", "code": "0000-1111"},
            )
            assert bad_code.status_code == 422

            empty_acc = await client.post(
                "/v1/relationships",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "accept"},
            )
            assert empty_acc.status_code == 422

            # 4) wish-cards send + complete
            send = await client.post(
                "/v1/wish-cards",
                headers={"Authorization": "Bearer fake-jwt"},
                json={
                    "action": "send",
                    "relationshipId": rel_id,
                    "requestId": req_id,
                    "content": "  周末一起去散步吧  ",
                    "confirm": True,
                },
            )
            assert send.status_code == 200
            fn_name, rpc_params = fake_sb.user_rpcs[-1]
            assert fn_name == "wish_card_action"
            assert rpc_params["payload"]["content"] == "周末一起去散步吧"
            assert rpc_params["payload"]["kind"] == "invitation"

            comp = await client.post(
                "/v1/wish-cards",
                headers={"Authorization": "Bearer fake-jwt"},
                json={"action": "complete", "cardId": card_id, "done": True},
            )
            assert comp.status_code == 200
            assert fake_sb.user_rpcs[-1][1] == {
                "action": "complete",
                "payload": {"action": "complete", "cardId": card_id, "done": True},
            }
