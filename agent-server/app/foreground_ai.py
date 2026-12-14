"""Per-event-loop admission for user-triggered model work, before paid claims."""

import asyncio
from collections.abc import Callable

from app.config import Settings
from app.traffic_metrics import ai_queue


class AIBusy(Exception):
    """Capacity was unavailable. No model or database claim was started."""


class ForegroundAI:
    def __init__(self, settings: Settings) -> None:
        self._limit = settings.foreground_ai_concurrency
        self._queue_limit = settings.foreground_ai_queue_limit
        self._wait_seconds = settings.foreground_ai_wait_seconds
        self._slots = asyncio.BoundedSemaphore(self._limit)
        self._active = self._waiting = 0
        self._admitted = self._rejected = self._timed_out = 0
        self._peak_active = self._peak_waiting = 0

    @property
    def busy(self) -> bool:
        return self._slots.locked()

    async def acquire(self) -> Callable[[], None]:
        """Return an idempotent release callback transferable to an SSE response."""
        # The check and waiter registration have no intervening await. The
        # semaphore also returns a reserved slot if its waiter is cancelled.
        if self.busy:
            if self._waiting >= self._queue_limit or self._wait_seconds == 0:
                self._rejected += 1
                raise AIBusy
            self._waiting += 1
            self._peak_waiting = max(self._peak_waiting, self._waiting)
            try:
                with ai_queue.measure():
                    async with asyncio.timeout(self._wait_seconds):
                        await self._slots.acquire()
            except TimeoutError as exc:
                self._timed_out += 1
                self._rejected += 1
                raise AIBusy from exc
            finally:
                self._waiting -= 1
        else:
            await self._slots.acquire()

        self._active += 1
        self._admitted += 1
        self._peak_active = max(self._peak_active, self._active)
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self._active -= 1
                self._slots.release()

        return release

    def snapshot(self) -> dict[str, int | float]:
        """Process-lifetime counts only. Rejections include queue timeouts."""
        return {
            "limit": self._limit,
            "queue_limit": self._queue_limit,
            "wait_seconds": self._wait_seconds,
            "active": self._active,
            "waiting": self._waiting,
            "admitted": self._admitted,
            "rejected": self._rejected,
            "timed_out": self._timed_out,
            "peak_active": self._peak_active,
            "peak_waiting": self._peak_waiting,
        }
