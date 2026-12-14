import asyncio

import pytest

from app import traffic_metrics as metrics


def test_traffic_window_and_recent_duration_cap(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(metrics, "monotonic", lambda: clock[0])
    traffic = metrics.TrafficMetrics()
    for ms in range(1, 21):
        traffic.finish(clock[0] - ms / 1000, 200, True)
    assert traffic.snapshot()["p95Ms"] == 19
    clock[0] += 59
    traffic.finish(clock[0], 503, True)
    traffic.finish(clock[0], 429, True)
    traffic.finish(clock[0], 200, False)
    assert traffic.snapshot() == {
        "active": 0, "completed": 22, "peakPerSecond": 20, "serverErrors": 1,
        "limited": 1, "interrupted": 1, "samples": 22, "p95Ms": 19,
    }
    clock[0] += 1
    assert traffic.snapshot()["completed"] == 2
    for _ in range(4100):
        traffic.finish(clock[0], 200, True)
    assert traffic.snapshot()["samples"] == 4096
    assert traffic.snapshot()["completed"] == 4102
    clock[0] += 60
    assert traffic.snapshot()["p95Ms"] is None
    assert traffic.snapshot()["interrupted"] == 0


def test_meter_tracks_entire_stream_cancellation_and_exclusions(monkeypatch):
    traffic = metrics.TrafficMetrics()
    monkeypatch.setattr(metrics, "traffic", traffic)
    clock = [100.0]
    monkeypatch.setattr(metrics, "monotonic", lambda: clock[0])

    async def send(message):
        pass

    async def stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200})
        await send({"type": "http.response.body", "more_body": True, "body": b"private"})
        assert traffic.active == int(scope["path"] == "/v1/chat" and scope["method"] == "POST")
        clock[0] += 3
        if scope.get("cancel"):
            raise asyncio.CancelledError
        await send({"type": "http.response.body", "body": b""})

    async def run():
        middleware = metrics.TrafficMetricsMiddleware(stream)
        scope = {"type": "http", "path": "/v1/chat", "method": "POST"}
        for path in ("/health", "/v1/admin/overview", "/v1/internal/task"):
            await middleware(dict(scope, path=path), None, send)
        await middleware(dict(scope, method="OPTIONS"), None, send)
        await middleware(scope, None, send)
        with pytest.raises(asyncio.CancelledError):
            await middleware(dict(scope, cancel=True), None, send)

    asyncio.run(run())
    assert traffic.snapshot() == {
        "active": 0, "completed": 1, "peakPerSecond": 1, "serverErrors": 0,
        "limited": 0, "interrupted": 1, "samples": 1, "p95Ms": 3000,
    }
