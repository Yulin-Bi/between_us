"""Offline concurrency checks. No provider or database connections."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app import main
from app.agents.personal_assistant import PersonalChatResult
from app.foreground_ai import AIBusy, ForegroundAI
from tests.test_chat_integrity import settings, setup_chat


def capacity(limit=1, queue=1, wait=2):
    cfg = settings()
    cfg.foreground_ai_concurrency = limit
    cfg.foreground_ai_queue_limit = queue
    cfg.foreground_ai_wait_seconds = wait
    return ForegroundAI(cfg)


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0)


async def test_repeated_user_cannot_overtake_an_admitted_waiter(monkeypatch):
    from app import foreground_ai
    from app.traffic_metrics import TimingWindow

    timings = TimingWindow()
    monkeypatch.setattr(foreground_ai, "ai_queue", timings)
    gate = capacity(queue=3)
    first = await gate.acquire()
    arrivals = []

    async def submit(label):
        release = await gate.acquire()
        arrivals.append(label)
        release()

    queued = []
    for label in ("A", "B", "A"):
        queued.append(asyncio.create_task(submit(label)))
        await until(lambda: gate.snapshot()["waiting"] == len(queued))
    for _ in range(20):
        with pytest.raises(AIBusy):
            await gate.acquire()
    first()
    next_request = asyncio.create_task(submit("A"))
    await asyncio.gather(*queued, next_request)
    assert arrivals == ["A", "B", "A", "A"]
    assert gate.snapshot()["rejected"] == 20
    assert timings.snapshot()["samples"] == 4
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


async def test_full_queue_timeout_and_cancellation_during_handoff():
    gate = capacity(wait=0.03)
    release = await gate.acquire()
    with pytest.raises(AIBusy):
        await gate.acquire()
    assert gate.snapshot()["timed_out"] == 1
    assert gate.snapshot()["waiting"] == 0
    waiter = asyncio.create_task(gate.acquire())
    await until(lambda: gate.snapshot()["waiting"] == 1)
    release()
    release()
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    (await gate.acquire())()
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


async def test_chat_keeps_fifo_position_when_its_lane_advances(monkeypatch):
    from app import foreground_ai

    monkeypatch.setattr(foreground_ai, "_CHAT_PROGRESS_CHECK_SECONDS", 0.05)
    gate = capacity(queue=3)
    first = await gate.acquire(chat=True)
    second = asyncio.create_task(gate.acquire(chat=True))
    third = asyncio.create_task(gate.acquire(chat=True))
    await until(lambda: gate.snapshot()["waiting"] == 2)
    first()
    release = await second
    await asyncio.sleep(0.09)
    assert not third.done()
    later = asyncio.create_task(gate.acquire(chat=True))
    await until(lambda: gate.snapshot()["waiting"] == 2)
    release()
    (await third)()
    (await later)()
    assert gate.snapshot()["timed_out"] == gate.snapshot()["active"] == 0


async def test_chat_stall_checks_each_lane_and_keeps_absolute_deadline(monkeypatch):
    from app import foreground_ai

    monkeypatch.setattr(foreground_ai, "_CHAT_PROGRESS_CHECK_SECONDS", 0.05)
    cfg = settings()
    cfg.foreground_ai_concurrency = 1
    cfg.chat_queue_wait_seconds = 0.25
    gate = ForegroundAI(cfg)
    first = await gate.acquire(chat=True)
    second = asyncio.create_task(gate.acquire(chat=True))
    third = asyncio.create_task(gate.acquire(chat=True))
    own = asyncio.create_task(gate.acquire(chat=True, personal=True))
    await until(lambda: gate.snapshot()["waiting"] == 3)
    first()
    release = await second
    with pytest.raises(AIBusy):
        await own
    assert not third.done()
    with pytest.raises(AIBusy):
        await third
    assert gate.snapshot()["timed_out"] == 2
    release()
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


async def test_chat_handoff_cancel_during_progress_check_returns_slot():
    gate = capacity(queue=2)
    first = await gate.acquire(chat=True)
    cancelled = asyncio.create_task(gate.acquire(chat=True))
    next_chat = asyncio.create_task(gate.acquire(chat=True))
    await until(lambda: gate.snapshot()["waiting"] == 2)
    first()
    assert gate.snapshot()["reserved"] == 1
    assert gate.snapshot()["waiting"] == gate.snapshot()["platform_waiting"] == 1
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    (await next_chat)()
    assert not gate.busy
    assert gate.snapshot()["reserved"] == 0
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


async def test_chat_burst_requires_fast_recent_platform_wave_and_preserves_personal_lane(monkeypatch):
    from app import foreground_ai

    now = 10.0
    monkeypatch.setattr(foreground_ai, "monotonic", lambda: now)
    gate = capacity(limit=2, queue=4)
    active = [await gate.acquire(chat=True) for _ in range(2)]
    pending = [asyncio.create_task(gate.acquire(chat=True)) for _ in range(4)]
    await until(lambda: gate.snapshot()["waiting"] == 4)

    # Neither a cold start nor a partial wave can extend the queue.
    for release in active:
        with pytest.raises(AIBusy):
            await gate.acquire(chat=True)
        release(committed=True)
        pending.append(asyncio.create_task(gate.acquire(chat=True)))
        await until(lambda: gate.snapshot()["waiting"] == 4)
    with pytest.raises(AIBusy):
        await gate.acquire()  # Other platform features keep the base cap.

    extra = asyncio.create_task(gate.acquire(chat=True))
    await until(lambda: gate.snapshot()["waiting"] == 5)
    own = [asyncio.create_task(gate.acquire(chat=True, personal=True)) for _ in range(4)]
    await until(lambda: gate.snapshot()["waiting"] == 9)
    for personal in (True, False):
        with pytest.raises(AIBusy):
            await gate.acquire(chat=True, personal=personal)
    for task in own:
        task.cancel()
    await asyncio.gather(*own, return_exceptions=True)
    pending.extend([extra, asyncio.create_task(gate.acquire(chat=True))])
    await until(lambda: gate.snapshot()["waiting"] == 6)
    with pytest.raises(AIBusy):
        await gate.acquire(chat=True)
    assert gate.snapshot()["burst_queued"] == 2
    for task in pending:
        (await task)()
    assert gate.snapshot()["peak_active"] == 2
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


async def test_chat_burst_expires_and_slow_releases_clear_history(monkeypatch):
    from app import foreground_ai

    now = 0.0
    monkeypatch.setattr(foreground_ai, "monotonic", lambda: now)
    gate = capacity(limit=2, queue=4)
    slow = await gate.acquire(chat=True)
    now = 8.0
    for _ in range(2):
        (await gate.acquire(chat=True))(committed=True)
    assert gate._can_burst()
    slow(committed=True)
    assert not gate._can_burst()
    for _ in range(2):
        (await gate.acquire(chat=True))(committed=True)
    assert gate._can_burst()
    replay = await gate.acquire(chat=True)
    replay()
    replay(committed=True)  # Releasing twice must not count a failed turn.
    assert not gate._can_burst()
    for _ in range(2):
        (await gate.acquire(chat=True))(committed=True)
    now += 7.01  # Three waves have 21 seconds in total.
    assert not gate._can_burst()
    for _ in range(2):
        (await gate.acquire(chat=True, personal=True))()
    assert not gate._can_burst()
    disabled = capacity(queue=0)
    (await disabled.acquire(chat=True))()
    first = await disabled.acquire(chat=True)
    with pytest.raises(AIBusy):
        await disabled.acquire(chat=True)
    first()
    assert disabled.snapshot()["queue_limit"] == 0


def client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fixture",
        headers={"Authorization": "Bearer fixture", "Origin": "http://127.0.0.1:5173"},
    )


def proposal():
    return {"action": "generate", "negotiationId": str(uuid4()), "version": 1,
            "requestId": str(uuid4()), "expectedAttempts": 2}


async def test_burst_uses_shared_bounded_queue_before_paid_claims():
    release = asyncio.Event()
    active = peak = 0
    order = []

    async def stream(**params):
        nonlocal active, peak
        order.append(params["request_id"])
        active += 1
        peak = max(peak, active)
        try:
            await release.wait()
            yield {"type": "result", "result": PersonalChatResult(answer="ok")}
        finally:
            active -= 1

    app, body, calls = setup_chat(stream)
    rt = app.state.runtime
    rt.foreground_ai = gate = capacity(2, 3)
    bodies = [dict(body, requestId=str(uuid4())) for _ in range(5)]
    async with client(app) as http:
        pending = []
        for index, payload in enumerate(bodies):
            pending.append(asyncio.create_task(http.post("/v1/personal-agent", json=payload)))
            await until(lambda: len(order) + gate.snapshot()["waiting"] == index + 1)
        overflow = await asyncio.gather(
            *(http.post("/v1/personal-agent", json=dict(body, requestId=str(uuid4()))) for _ in range(20)),
            http.post("/v1/negotiation", json=proposal()),
        )
        for response in overflow:
            assert response.status_code == 503 and response.json()["code"] == "AI_BUSY"
            assert response.headers["retry-after"] == "2"
            assert "retry-after" in response.headers["access-control-expose-headers"].lower()
        assert rt.supabase.rpc_as_user.await_count == 2
        assert [name for name, _ in calls] == ["chat_request_context"] * 2
        assert gate.snapshot()["rejected"] == 21
        assert (await http.post("/v1/negotiation", json={"action": "join"})).status_code == 200
        release.set()
        results = await asyncio.gather(*pending)
        assert all('"type": "done"' in r.text for r in results)
    assert peak == gate.snapshot()["peak_active"] == 2
    assert order == [payload["requestId"] for payload in bodies]
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0
    assert gate.snapshot()["peak_waiting"] == 3
    assert all(isinstance(value, (float, int)) for value in gate.snapshot().values())


async def raw_post(app, path, payload, incoming, sent):
    await incoming.put({"type": "http.request", "body": json.dumps(payload).encode()})
    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "POST", "path": path, "scheme": "http", "query_string": b"",
        "headers": [(b"authorization", b"Bearer fixture"), (b"content-type", b"application/json")],
    }

    async def send(message):
        sent.append(message)

    await app(scope, incoming.get, send)


@pytest.mark.parametrize("queued", [True, False])
async def test_disconnect_while_waiting_or_silent_stream(queued):
    running = asyncio.Event()
    stopped = asyncio.Event()

    async def stream(**kwargs):
        try:
            running.set()
            await asyncio.Event().wait()
            yield {}
        finally:
            stopped.set()

    app, body, calls = setup_chat(stream)
    rt = app.state.runtime
    rt.foreground_ai = gate = capacity()
    if queued:
        release = await gate.acquire()
    incoming, sent = asyncio.Queue(), []
    task = asyncio.create_task(raw_post(app, "/v1/personal-agent", body, incoming, sent))
    await until(lambda: gate.snapshot()["waiting"] if queued else running.is_set())
    await incoming.put({"type": "http.disconnect"})
    await asyncio.wait_for(task, 2)
    if queued:
        release()
        rt.supabase.rpc_as_user.assert_not_called()
        assert sent[0]["status"] == 499
    else:
        assert stopped.is_set()
        assert [name for name, _ in calls] == ["chat_request_context", "fail_chat_request"]
        assert calls[-1][1]["p_code"] == "CANCELLED"
    assert gate.snapshot()["active"] == gate.snapshot()["waiting"] == 0


@pytest.mark.parametrize("end", ["cancel", "disconnect", "timeout", "existing"])
async def test_negotiation_releases_only_its_own_lease(monkeypatch, end):
    app, _, _ = setup_chat(None)
    rt = app.state.runtime
    started = asyncio.Event()

    async def generate(**kwargs):
        started.set()
        await asyncio.Event().wait()

    rt.mediator_engine = SimpleNamespace(generate_proposal=generate)
    rt.supabase.rpc_as_admin = AsyncMock(return_value={"existing": end == "existing", "briefs": []})
    incoming, sent, payload = asyncio.Queue(), [], proposal()
    if end == "timeout":
        monkeypatch.setattr(main, "_AI_JSON_BUDGET_SECONDS", 0.04)
    task = asyncio.create_task(raw_post(app, "/v1/negotiation", payload, incoming, sent))
    if end == "cancel":
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        if end == "disconnect":
            await asyncio.wait_for(started.wait(), 2)
            await incoming.put({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        assert sent[0]["status"] == {"timeout": 504, "existing": 200, "disconnect": 499}[end]
    calls = rt.supabase.rpc_as_admin.await_args_list
    assert rt.foreground_ai.snapshot()["active"] == 0
    if end == "existing":
        assert len(calls) == 1 and not started.is_set()
    else:
        assert len(calls) == 2
        assert calls[-1].args == ("generation_action", {
            "action": "fail", "request_id": payload["requestId"], "nid": payload["negotiationId"],
            "actor": rt.supabase.verify_jwt.return_value.user_id, "version": 1,
        })


async def test_claim_timeout_never_retries_or_guesses_a_lease(monkeypatch):
    app, body, calls = setup_chat(None)
    rt = app.state.runtime
    monkeypatch.setattr(main, "_AI_CLAIM_SECONDS", 0.03)

    async def blocked(*args):
        await asyncio.Event().wait()

    rt.supabase.rpc_as_user.side_effect = blocked
    async with client(app) as http:
        response = await http.post("/v1/personal-agent", json=body)
    assert response.status_code == 504
    rt.supabase.rpc_as_user.assert_awaited_once()
    assert not calls and rt.foreground_ai.snapshot()["active"] == 0


async def test_feedback_replay_does_not_wait_for_a_model_slot():
    app, body, _ = setup_chat(None)
    rt = app.state.runtime
    rt.foreground_ai = gate = capacity(limit=1, queue=0)
    release = await gate.acquire()

    async def rpc(_token, name, params):
        if name == "verify_relationship_membership":
            return True
        assert name == "claim_advice_feedback_evolution"
        return {"duplicate": True, "vote": "helpful"}

    rt.supabase.rpc_as_user.side_effect = rpc
    payload = {"adviceId": str(uuid4()), "relationshipId": body["relationshipId"], "vote": "not_now"}
    try:
        async with client(app) as http:
            result = await http.post("/v1/advice/feedback", json=payload)
        assert result.status_code == 200 and result.json()["vote"] == "helpful"
        assert gate.snapshot()["active"] == 1 and gate.snapshot()["rejected"] == 0
    finally:
        release()


async def test_disconnect_during_feedback_claim_releases_returned_token_without_model():
    app, body, _ = setup_chat(None)
    rt = app.state.runtime
    incoming, sent = asyncio.Queue(), []
    resolved = asyncio.Event()
    pending = asyncio.Event()

    async def claim(_token, name, params):
        if name == "verify_relationship_membership":
            return True
        assert name == "claim_advice_feedback_evolution"
        pending.set()
        await resolved.wait()
        return {"claimed": True, "token": "ticket", "reason": "private", "vote": "helpful",
                "suggestion_text": "private", "applied_rule_ids": [], "ace_playbook": []}

    rt.advice_engine = SimpleNamespace(record_feedback=AsyncMock(return_value={}))
    rt.supabase.rpc_as_user.side_effect = claim
    rt.supabase.rpc_as_admin = AsyncMock()
    payload = {"adviceId": str(uuid4()), "relationshipId": body["relationshipId"], "vote": "helpful"}
    task = asyncio.create_task(raw_post(app, "/v1/advice/feedback", payload, incoming, sent))
    await asyncio.wait_for(pending.wait(), 2)
    await incoming.put({"type": "http.disconnect"})
    await until(incoming.empty)
    resolved.set()
    await asyncio.wait_for(task, 2)
    rt.advice_engine.record_feedback.assert_not_called()
    rt.supabase.rpc_as_admin.assert_awaited_once_with("release_advice_feedback_evolution", {
        "p_user": rt.supabase.verify_jwt.return_value.user_id,
        "p_token": "ticket", "p_advice": payload["adviceId"],
    })
    assert sent[0]["status"] == 499
    assert rt.foreground_ai.snapshot()["active"] == 0
