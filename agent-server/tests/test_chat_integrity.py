"""Offline tests for leased chat delivery, live tools, and cached identities."""

import asyncio
import base64
import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import ClientDisconnect

from app import auth, chat_metrics, main
from app.agents import personal_assistant as assistant
from app.auth import AuthUser, SupabaseBridge, SupabaseRpcError
from app.config import Settings
from app.foreground_ai import ForegroundAI
from app.memory.dual_domain import DualDomainMemoryService
from app.rails.privacy_firewall import audit_private_disclosure


def settings():
    return Settings(
        _env_file=None, enable_background_workers=False, memory_vector_backend="memory",
        supabase_url="https://fixture.invalid", supabase_publishable_key="fixture",
        supabase_service_role_key="fixture", llm_api_key="",
    )


def setup_chat(stream, *, history=None, reject=False, context_mode="stream"):
    owner, rid, lease = (str(uuid4()) for _ in range(3))
    calls = []

    async def admin(name, params):
        calls.append((name, params))
        if name == "chat_request_context":
            return {"history": history or [], "confirmed_memories": [], "mode": context_mode}
        if name == "finish_chat_request":
            if reject:
                raise SupabaseRpcError("STALE_CONTEXT", "stale", 409)
            return {"status": "completed", "threadId": "thread", "answer": params["p_answer"],
                    "userMessageId": "q", "assistantMessageId": "a"}
        assert name == "fail_chat_request"

    bridge = SimpleNamespace(
        verify_jwt=AsyncMock(return_value=AuthUser(owner, "fixture")),
        rpc_as_user=AsyncMock(return_value={"claimed": True, "mode": "stream", "token": lease}),
        rpc_as_admin=admin,
    )
    config = settings()
    rt = SimpleNamespace(settings=config, supabase=bridge, foreground_ai=ForegroundAI(config),
                         personal_engine=SimpleNamespace(stream_turn=stream))
    app = main.create_app(rt)
    app.state.runtime = rt
    payload = {"requestId": str(uuid4()), "relationshipId": rid, "message": "hello", "consent": True}
    return app, payload, calls


async def post(app, body):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.post("/v1/personal-agent", headers={"Authorization": "Bearer fixture"}, json=body)
        assert response.status_code == 200
        return [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]


@pytest.mark.parametrize("failure", ["error", "draft", "answer"])
async def test_failed_turn_resets_provisional_text_without_saving(failure):
    marker = str(uuid4())

    async def stream(**kwargs):
        yield {"type": "delta", "text": "provisional"}
        if failure == "error":
            raise RuntimeError("MODEL_UNAVAILABLE: " + marker)
        result = assistant.PersonalChatResult(answer=marker if failure == "answer" else "ok")
        if failure == "draft":
            result.draft_actions.append({"kind": "wish_card", "title": "draft", "detail": marker})
        yield {"type": "result", "result": result}

    app, body, calls = setup_chat(stream)
    frames = await post(app, body)
    assert [f["type"] for f in frames] == ["mode", "delta", "reset", "error"]
    assert marker not in repr(frames)
    assert [name for name, _ in calls] == ["chat_request_context", "fail_chat_request"]


@pytest.mark.parametrize("stale", [False, True])
async def test_todo_draft_and_trace_are_published_only_after_commit(stale):
    draft = {
        "kind": "todo_update",
        "title": "周末取货",
        "detail": "",
        "dueDate": "2027-01-09",
        "previousTitle": "旧的内容",
        "previousDueDate": None,
        "previousCreatedAt": "2026-12-20T17:00:00+08:00",
        "requires_confirmation": True,
    }

    async def stream(**kwargs):
        yield {"type": "status", "text": "正在起草待办修改…"}
        yield {"type": "result", "result": assistant.PersonalChatResult(
            answer="已为你起草待办修改，确认后生效。",
            draft_actions=[draft],
            tool_calls=[{"tool": "draft_update_todo", "kind": "todo_update"}],
        )}

    app, body, calls = setup_chat(stream, reject=stale)
    frames = await post(app, body)
    assert calls[1][0] == "finish_chat_request"
    assert calls[1][1]["p_metadata"]["draftActions"] == [draft]
    assert frames[-1]["type"] == ("error" if stale else "done")
    assert ("已为你起草待办修改" in repr(frames)) is not stale
    assert ("draft_update_todo" in repr(frames)) is not stale


async def test_guard_fallback_resets_before_emitting_saved_answer():
    async def stream(**kwargs):
        yield {"type": "delta", "text": "provisional"}
        yield {"type": "result", "result": assistant.PersonalChatResult(
            answer="safe", privacy_audit={"passed": False},
        )}

    app, body, calls = setup_chat(stream)
    frames = await post(app, body)
    assert [f["type"] for f in frames] == ["mode", "delta", "reset", "delta", "done"]
    assert frames[-2]["text"] == frames[-1]["answer"] == "safe"
    assert calls[-1][1]["p_answer"] == "safe"


@pytest.fixture
def timings(monkeypatch):
    monkeypatch.setattr(chat_metrics, "_samples", deque())
    return chat_metrics.chat_metrics


@pytest.mark.parametrize("path", ["stream", "history", "tool", "context_guard", "unspecified", "single", "whitespace"])
async def test_chat_timings_distinguish_live_and_committed_output(path, timings, monkeypatch):
    now = 100.0
    monkeypatch.setattr(main, "monotonic", lambda: now)
    monkeypatch.setattr(chat_metrics, "monotonic", lambda: now)
    approved = "approved answer " * 100
    private = "draft to discard"

    async def stream(**kwargs):
        nonlocal now
        now += 0.020
        yield {"type": "delta", "text": " "}
        if path == "tool":
            yield {"type": "delta", "text": "preamble"}
            yield {"type": "status", "text": "reading"}
        if path != "whitespace":
            yield {"type": "delta", "text": approved if path == "stream" else private}
        now += 0.080
        yield {"type": "result", "result": assistant.PersonalChatResult(answer=approved)}

    history = [{"role": "user", "content": "old"}] if path == "history" else []
    app, body, calls = setup_chat(
        stream, history=history, context_mode="buffered" if path == "context_guard" else "stream",
    )
    rt = app.state.runtime
    if path == "single":
        rt.personal_engine = SimpleNamespace(run_turn=AsyncMock(
            return_value=assistant.PersonalChatResult(answer=approved),
        ))
    if path == "unspecified":
        rt.supabase.rpc_as_user.return_value.pop("mode")
    admin = rt.supabase.rpc_as_admin

    async def delayed_admin(name, params):
        nonlocal now
        now += 0.010 if name == "chat_request_context" else 0.030
        return await admin(name, params)

    rt.supabase.rpc_as_admin = delayed_admin
    frames = await post(app, body)
    assert frames[-1]["type"] == "done"
    assert [name for name, params in calls] == ["chat_request_context", "finish_chat_request"]
    assert private not in repr(frames)
    assert "正在整理回复" not in repr(frames)
    if path == "tool":
        frames = frames[frames.index({"type": "reset"}) + 1:]
    assert [f["text"] for f in frames if f["type"] == "delta"] == [approved]
    report = timings()
    live = path == "stream"
    row = report["stream" if live else "buffered"]
    assert row["completed"] == 1
    assert report["buffered" if live else "stream"]["completed"] == 0
    assert row["claim"]["p50Ms"] == 0
    assert row["context"]["p50Ms"] == 10
    assert row["firstModelText"]["p50Ms"] == (None if path in ("single", "whitespace") else 30)
    assert row["firstAnswer"]["p50Ms"] == (30 if live else 40 if path == "single" else 140)
    assert row["save"]["p50Ms"] == 30
    assert row["generation"]["p50Ms"] == (0 if path == "single" else 100)
    assert row["total"]["p50Ms"] == (40 if path == "single" else 140)
    for value in (approved, private, body["requestId"], body["relationshipId"], body["message"]):
        assert value not in repr(chat_metrics._samples)
        assert value not in repr(report)


@pytest.mark.parametrize("status", ["completed", "running"])
async def test_replays_and_pending_requests_do_not_generate_samples(status, timings):
    app, body, calls = setup_chat(None)
    app.state.runtime.supabase.rpc_as_user.return_value = {
        "claimed": False, "status": status, "threadId": "t", "answer": "existing",
        "userMessageId": "q", "assistantMessageId": "a",
    }
    frames = await post(app, body)
    assert frames[-1]["type"] == ("done" if status == "completed" else "pending")
    assert not calls and not chat_metrics._samples


@pytest.mark.parametrize("prior", [True, False])
async def test_live_tool_and_history_are_buffered_until_commit(prior, timings):
    async def stream(**kwargs):
        assert kwargs["lease_token"] and kwargs["request_id"]
        if not prior:
            yield {"type": "status", "text": "reading"}
        yield {"type": "delta", "text": "synthetic sensitive answer"}
        yield {"type": "result", "result": assistant.PersonalChatResult(answer="synthetic sensitive answer")}

    history = [{"role": "assistant", "content": "previous"}] if prior else []
    app, body, calls = setup_chat(stream, history=history, reject=True)
    frames = await post(app, body)
    assert {"type": "mode", "mode": "buffered"} in frames
    assert not any(f["type"] in {"delta", "done", "insight"} for f in frames)
    assert frames[-1]["code"] == "STALE_CONTEXT"
    assert calls[-1][1]["p_code"] == "STALE_CONTEXT"
    assert timings()["failed"] == 1
    assert timings()["buffered"]["firstAnswer"]["samples"] == 0
    assert "synthetic sensitive answer" not in repr(frames)


@pytest.mark.parametrize("cut", ["headers", "mode", "delta", "done", "stalled", None])
async def test_asgi_send_times_successful_writes_and_finalizes_only_a_running_lease(cut, monkeypatch, timings):
    if cut == "stalled":
        monkeypatch.setattr(main, "_CHAT_SEND_TIMEOUT_SECONDS", 0.05)
    now = 100.0
    monkeypatch.setattr(main, "monotonic", lambda: now)
    monkeypatch.setattr(chat_metrics, "monotonic", lambda: now)
    closed = asyncio.Event()

    async def stream(**kwargs):
        try:
            yield {"type": "delta", "text": "hello"}
            yield {"type": "result", "result": assistant.PersonalChatResult(answer="hello")}
        finally:
            closed.set()

    app, body, calls = setup_chat(stream)
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "POST", "path": "/v1/personal-agent", "scheme": "http", "query_string": b"",
        "headers": [(b"authorization", b"Bearer fixture"), (b"content-type", b"application/json")],
    }
    incoming = asyncio.Queue()
    await incoming.put({"type": "http.request", "body": json.dumps(body).encode()})
    seen = []

    async def send(message):
        nonlocal now
        if message["type"] == "http.response.start":
            event = "headers"
        elif message.get("body"):
            event = json.loads(message["body"][6:])["type"]
        else:
            return
        seen.append(event)
        if event == "delta":
            now += 0.025
        if cut == "stalled" and event == "delta":
            await asyncio.Event().wait()
        if event == cut:
            raise OSError("fixture closed")

    try:
        await asyncio.wait_for(app(scope, incoming.get, send), 3)
    except (ClientDisconnect, OSError):
        pass
    assert app.state.runtime.foreground_ai.snapshot()["active"] == 0
    if cut is None:
        assert seen[-1] == "done"
        assert timings()["stream"]["firstAnswer"]["p50Ms"] == 25
        assert timings()["cancelled"] == 0
        assert not any(name == "fail_chat_request" for name, _ in calls)
        return
    assert ("delta" if cut == "stalled" else cut) in seen
    assert timings()["cancelled"] == 1
    assert timings()["stream"]["completed"] == 0
    failures = [p for name, p in calls if name == "fail_chat_request"]
    if cut == "done":
        assert not failures and closed.is_set()
    else:
        assert len(failures) == 1 and failures[0]["p_code"] == "CANCELLED"
        if cut in {"delta", "stalled"}:
            assert closed.is_set()


async def test_total_chat_deadline_closes_hung_engine(monkeypatch):
    closed = asyncio.Event()

    async def stream(**kwargs):
        try:
            yield {"type": "status", "text": "waiting"}
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(main, "_CHAT_BUDGET_SECONDS", 0.1)
    app, body, calls = setup_chat(stream)
    frames = await asyncio.wait_for(post(app, body), 3)
    assert closed.is_set() and frames[-1]["type"] == "error"
    assert calls[-1][0] == "fail_chat_request"


async def test_expiry_bounds_identity_cache_and_sensitive_requests_revalidate(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: 0, time=lambda: clock[0]))
    token = "fixture." + base64.urlsafe_b64encode(b'{"exp":1001}').decode() + ".sig"
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(200, json={"id": "owner"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        bridge = SupabaseBridge(settings(), http=http)
        await bridge.verify_jwt(token)
        await bridge.verify_jwt(token)
        assert len(requests) == 1
        assert token not in repr(bridge._jwt_cache)
        await bridge.verify_jwt(token, fresh=True)
        assert len(requests) == 2
        clock[0] = 1001.0
        with pytest.raises(HTTPException) as error:
            await bridge.verify_jwt(token)
        assert error.value.status_code == 401 and not bridge._jwt_cache


async def test_recall_scopes_personal_and_shared_records():
    svc = DualDomainMemoryService(settings())
    rows = [
        {"id": "global", "owner_id": "u", "content": "global"},
        {"id": "local", "owner_id": "u", "relationship_id": "b", "content": "local"},
        {"id": "other", "owner_id": "u", "relationship_id": "a", "content": "other"},
        {"id": "shared", "scope_type": "shared", "relationship_id": "b", "content": "shared"},
        {"id": "outsider", "owner_id": "v", "relationship_id": "b", "content": "outsider"},
    ]
    hits = await svc.recall_for_chat(query="local", user_id="u", relationship_id="b", confirmed_memories=rows)
    assert {h.mem_id for h in hits} == {"global", "local", "shared"}


async def test_recall_uses_only_server_ledger_even_with_client_candidates():
    app, body, _ = setup_chat(None)
    runtime = app.state.runtime
    owner = runtime.supabase.verify_jwt.return_value.user_id
    runtime.memory = DualDomainMemoryService(runtime.settings)
    runtime.supabase.rpc_as_user = AsyncMock(return_value=True)
    runtime.supabase.rpc_as_admin = AsyncMock(return_value=[
        {"id": "trusted", "owner_id": owner, "content": "fixture", "version": 1},
    ])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        response = await client.post("/v1/memory/recall", headers={"Authorization": "Bearer fixture"}, json={
            "relationshipId": body["relationshipId"], "query": "fixture",
            "confirmedMemories": [{"id": "untrusted", "owner_id": owner, "content": "fixture"}],
        })
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == ["trusted"]
    runtime.supabase.rpc_as_user.assert_awaited_once_with("fixture", "verify_relationship_membership", {
        "p_relationship": body["relationshipId"],
    })
    runtime.supabase.rpc_as_admin.assert_awaited_with("chat_recall_ledger", {
        "p_owner": owner, "p_relationship": body["relationshipId"],
    })


async def test_draft_card_routes_only_complete_source_pairs_to_atomic_resolution():
    app, body, _ = setup_chat(None)
    bridge = app.state.runtime.supabase
    bridge.rpc_as_user = AsyncMock(return_value={"state": "saved", "id": str(uuid4())})
    card = {
        "relationshipId": body["relationshipId"], "requestId": body["requestId"],
        "action": "send", "confirm": True, "kind": "message", "content": "edited",
    }
    source = str(uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        async def send(**extra):
            return await client.post("/v1/wish-cards", headers={"Authorization": "Bearer fixture"},
                                     json={**card, **extra})

        assert (await send(sourceMessageId=source)).status_code == 422
        assert (await send(draftIndex=0)).status_code == 422
        bridge.rpc_as_user.assert_not_awaited()
        assert (await send(sourceMessageId=source, draftIndex=0)).status_code == 200
        bridge.rpc_as_user.assert_awaited_once_with("fixture", "resolve_agent_draft", {
            "p_message": source, "p_index": 0, "p_action": "wish_card", "p_card": card,
        })
        assert (await send(sourceMessageId=source, draftIndex=0, kind="invitation")).status_code == 200
        bridge.rpc_as_user.assert_awaited_with("fixture", "resolve_agent_draft", {
            "p_message": source, "p_index": 0, "p_action": "invitation", "p_card": {**card, "kind": "invitation"},
        })
        assert (await send()).status_code == 200
        bridge.rpc_as_user.assert_awaited_with("fixture", "wish_card_action", {
            "action": "send", "payload": card,
        })


@pytest.mark.parametrize("offset", [0, 1, 2])
@pytest.mark.parametrize("count", [7, 8, 9, 10])
def test_all_normalized_quote_offsets(offset, count):
    source = "周末坐火车去海边和朋友一起玩"
    sample = source[offset:offset+count]
    public = f"安排为{sample[:4]}， {sample[4:]}。"
    assert audit_private_disclosure(public, [source], window_size=8).passed == (count < 8)


@pytest.mark.parametrize("failure", ["registration", "rail", "full_queue"])
async def test_partial_registration_and_slow_reader_release_all_tools(monkeypatch, failure):
    registered = {}
    stopped = asyncio.Event()

    def add(tool):
        if failure == "registration" and len(registered) == 2:
            raise RuntimeError("registration")
        registered[tool.card.id] = tool
        return SimpleNamespace(is_ok=lambda: True)

    def decorate(*, name, **kwargs):
        def wrap(fn):
            fn.card = SimpleNamespace(id=uuid4().hex, name=name)
            return fn
        return wrap

    async def stream(*args, **kwargs):
        try:
            reader = next(fn for fn in registered.values() if fn.card.name == "read_my_memos")
            await reader()
            for _ in range(200):
                yield SimpleNamespace(type="llm_output", payload={"content": "x"})
        finally:
            stopped.set()

    agent = MagicMock()
    agent.context_engine.create_context = AsyncMock()
    agent.aclose = AsyncMock()
    agent.register_rail = AsyncMock(side_effect=RuntimeError("rail") if failure == "rail" else None)
    agent.stream = stream
    monkeypatch.setattr(assistant, "Runner", SimpleNamespace(
        resource_mgr=SimpleNamespace(add_tool=add, remove_tool=registered.pop),
    ))
    monkeypatch.setattr(assistant, "tool", decorate)
    monkeypatch.setattr(assistant, "ReActAgent", MagicMock(return_value=agent))
    for name in ("ReActAgentConfig", "create_agent_session"):
        monkeypatch.setattr(assistant, name, MagicMock())
    bridge = SimpleNamespace(rpc_as_user=AsyncMock(return_value=[]))
    cfg = settings().model_copy(update={"llm_api_key": "synthetic-platform"})
    engine = assistant.PersonalAssistantEngine(cfg, bridge, SimpleNamespace())
    events = engine.stream_turn(user_id="u", access_token="fixture", request_id="r", lease_token="lease",
                                relationship_id="space", session_id="thread", message="hello",
                                history=[], confirmed_memories=[])
    if failure == "full_queue":
        assert (await anext(events))["type"] == "status"
        bridge.rpc_as_user.assert_awaited_once_with("fixture", "chat_read_sources", {
            "p_request": "r", "p_token": "lease", "p_tool": "personal_items", "p_limit": 8,
        })
        assert not stopped.is_set()
        await asyncio.wait_for(events.aclose(), 2)
        await asyncio.wait_for(stopped.wait(), 1)
    else:
        with pytest.raises(RuntimeError, match=failure):
            await anext(events)
    assert not registered
    agent.aclose.assert_awaited_once()
