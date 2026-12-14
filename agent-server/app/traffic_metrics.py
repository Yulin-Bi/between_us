"""Per-process Agent API traffic. No path, body, headers or user identifiers are retained."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil
from time import monotonic

from starlette.types import ASGIApp, Message, Receive, Scope, Send


@dataclass(slots=True)
class _Second:
    start: int
    completed: int = 0
    server_errors: int = 0
    limited: int = 0
    interrupted: int = 0


class TrafficMetrics:
    """Called only from the worker's event loop, including snapshot()."""

    def __init__(self) -> None:
        self.active = 0
        self._seconds: deque[_Second] = deque(maxlen=60)
        self._durations: deque[tuple[int, int]] = deque(maxlen=4096)

    def finish(self, started: float, status: int, finished: bool) -> None:
        now = monotonic()
        sec = int(now)
        if not self._seconds or self._seconds[-1].start != sec:
            self._seconds.append(_Second(sec))
        counter = self._seconds[-1]
        if not finished:
            counter.interrupted += 1
            return
        counter.completed += 1
        counter.server_errors += status >= 500
        counter.limited += status == 429
        self._durations.append((sec, round((now - started) * 1000)))

    def snapshot(self) -> dict[str, int | None]:
        cutoff = int(monotonic()) - 60
        rows = [r for r in self._seconds if r.start > cutoff]
        times = sorted(ms for sec, ms in self._durations if sec > cutoff)
        return {
            "active": self.active,
            "completed": sum(r.completed for r in rows),
            "peakPerSecond": max((r.completed for r in rows), default=0),
            "serverErrors": sum(r.server_errors for r in rows),
            "limited": sum(r.limited for r in rows),
            "interrupted": sum(r.interrupted for r in rows),
            "samples": len(times),
            "p95Ms": times[ceil(0.95 * len(times)) - 1] if times else None,
        }


class TimingWindow:
    """Bounded timings from this process only. Ignore abandoned waits."""

    def __init__(self) -> None:
        self._times: deque[tuple[float, int]] = deque(maxlen=4096)

    @contextmanager
    def measure(self) -> Iterator[None]:
        started = monotonic()
        try:
            yield
        except Exception:
            self._record(started)
            raise
        else:
            self._record(started)

    def _record(self, started: float) -> None:
        now = monotonic()
        self._times.append((now, round((now - started) * 1000)))

    def snapshot(self) -> dict[str, int | None]:
        cutoff = monotonic() - 3600
        times = sorted(ms for at, ms in self._times if at > cutoff)
        return {
            "samples": len(times),
            "p95Ms": times[ceil(0.95 * len(times)) - 1] if times else None,
        }


auth_checks = TimingWindow()
ai_queue = TimingWindow()
traffic = TrafficMetrics()


class TrafficMetricsMiddleware:
    """Observe the final body sent by ASGI, including the end of streamed responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] == "OPTIONS"
            or not scope["path"].startswith("/v1/")
            or scope["path"].startswith(("/v1/admin/", "/v1/internal/"))
        ):
            await self.app(scope, receive, send)
            return
        started = monotonic()
        status = 0
        finished = False

        async def observed(message: Message) -> None:
            nonlocal status, finished
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                finished = True

        traffic.active += 1
        try:
            await self.app(scope, receive, observed)
        finally:
            traffic.active -= 1
            traffic.finish(started, status, finished)
