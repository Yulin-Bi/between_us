"""Only ordinary, concurrent checks for exactly the same token may share work."""

import asyncio
import base64

import httpx
import pytest
from fastapi import HTTPException

from app import traffic_metrics
from app.auth import SupabaseBridge, SupabaseRpcError
from tests.test_chat_integrity import settings


TOKEN = "test." + base64.urlsafe_b64encode(b'{"exp":4000000000}').decode() + ".sig"


async def test_cold_burst_isolated_by_token_and_fresh_checks_stay_independent():
    started = asyncio.Event()
    resume = asyncio.Event()
    hits = []

    async def handler(req):
        who = "a" if req.headers["authorization"] == "Bearer " + TOKEN else "b"
        hits.append(who)
        if len(hits) == 4:
            started.set()
        await resume.wait()
        return httpx.Response(200, json={"id": who})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        bridge = SupabaseBridge(settings(), http=http)
        tasks = [asyncio.create_task(bridge.verify_jwt(TOKEN)) for _ in range(20)]
        tasks.append(asyncio.create_task(bridge.verify_jwt(TOKEN + "b")))
        tasks.extend(asyncio.create_task(bridge.verify_jwt(TOKEN, fresh=True)) for _ in range(2))
        await asyncio.wait_for(started.wait(), 2)
        assert hits.count("a") == 3 and hits.count("b") == 1
        tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]
        resume.set()
        users = await asyncio.gather(*tasks[1:])
        assert [u.user_id for u in users] == ["a"] * 19 + ["b", "a", "a"]
        assert (await bridge.verify_jwt(TOKEN)).user_id == "a"
        assert len(hits) == 4 and not bridge._pending
        assert TOKEN not in repr(bridge._jwt_cache)


async def test_revocation_beats_a_late_positive_response():
    started = asyncio.Event()
    resume = asyncio.Event()

    async def handler(req):
        if started.is_set():
            return httpx.Response(401)
        started.set()
        await resume.wait()
        return httpx.Response(200, json={"id": "former"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        bridge = SupabaseBridge(settings(), http=http)
        old = asyncio.create_task(bridge.verify_jwt(TOKEN))
        await asyncio.wait_for(started.wait(), 2)
        with pytest.raises(HTTPException):
            await bridge.verify_jwt(TOKEN, fresh=True)
        resume.set()
        with pytest.raises(HTTPException):
            await old
        assert not bridge._pending and not bridge._jwt_cache


async def test_orphan_cancel_shared_failure_and_retry():
    started = asyncio.Event()
    cancelled = asyncio.Event()
    attempts = []

    async def handler(req):
        attempts.append(1)
        if len(attempts) == 1:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        if len(attempts) == 2:
            return httpx.Response(500)
        return httpx.Response(200, json={"id": "owner"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        bridge = SupabaseBridge(settings(), http=http)
        task = asyncio.create_task(bridge.verify_jwt(TOKEN))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set() and not bridge._pending
        results = await asyncio.gather(*(bridge.verify_jwt(TOKEN) for _ in range(5)), return_exceptions=True)
        assert all(isinstance(e, SupabaseRpcError) for e in results)
        assert len(attempts) == 2 and not bridge._pending and not bridge._jwt_cache
        assert (await bridge.verify_jwt(TOKEN)).user_id == "owner"


def test_hour_window_excludes_cancellations_and_ages_out(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(traffic_metrics, "monotonic", lambda: now[0])
    window = traffic_metrics.TimingWindow()
    with pytest.raises(asyncio.CancelledError), window.measure():
        raise asyncio.CancelledError
    with pytest.raises(TimeoutError), window.measure():
        now[0] += 2
        raise TimeoutError
    assert window.snapshot() == {"samples": 1, "p95Ms": 2000}
    now[0] += 3600
    assert window.snapshot() == {"samples": 0, "p95Ms": None}
