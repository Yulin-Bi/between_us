"""Per-event-loop admission for user-triggered model work, before paid claims."""

import asyncio
from collections import deque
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
        self._chat_wait = settings.chat_queue_wait_seconds
        self._lanes: tuple[deque[asyncio.Future], deque[asyncio.Future]] = (deque(), deque())
        self._next = 0
        self._reserved = 0
        self._active = self._waiting = 0
        self._admitted = self._rejected = self._timed_out = 0
        self._peak_active = self._peak_waiting = 0

    @property
    def busy(self) -> bool:
        return self._active + self._reserved >= self._limit

    def _wake(self) -> None:
        # Reserve before waking so a new arrival can't overtake the chosen waiter.
        for lane in (self._next, 1 - self._next):
            while self._lanes[lane]:
                future = self._lanes[lane].popleft()
                if not future.done():
                    self._reserved += 1
                    self._next = 1 - lane
                    future.set_result(None)
                    return

    async def acquire(self, *, chat: bool = False, personal: bool = False) -> Callable[[], None]:
        """Return an idempotent release callback transferable to an SSE response."""
        # FIFO within each lane, alternate when both have work. Idle capacity
        # is shared. Personal credentials never increase the process limit.
        if self.busy:
            lane = self._lanes[int(personal)]
            wait = self._chat_wait if chat else self._wait_seconds
            if len(lane) >= self._queue_limit or wait == 0:
                self._rejected += 1
                raise AIBusy
            waiter = asyncio.get_running_loop().create_future()
            lane.append(waiter)
            received = False
            self._waiting += 1
            self._peak_waiting = max(self._peak_waiting, self._waiting)
            try:
                with ai_queue.measure():
                    async with asyncio.timeout(wait):
                        await waiter
                received = True
            except TimeoutError as exc:
                self._timed_out += 1
                self._rejected += 1
                raise AIBusy from exc
            finally:
                self._waiting -= 1
                if waiter in lane:
                    lane.remove(waiter)
                elif not waiter.cancelled():
                    self._reserved -= 1
                    if not received:
                        # Cancelled between set_result and resumption.
                        self._wake()

        self._active += 1
        self._admitted += 1
        self._peak_active = max(self._peak_active, self._active)
        released = False

        def release() -> None:
            nonlocal released
            if not released:
                released = True
                self._active -= 1
                self._wake()

        return release

    def snapshot(self) -> dict[str, int | float]:
        """Process-lifetime counts only. Rejections include queue timeouts."""
        return {
            "limit": self._limit,
            "queue_limit": 2 * self._queue_limit,
            "lane_limit": self._queue_limit,
            "wait_seconds": self._wait_seconds,
            "chat_wait_seconds": self._chat_wait,
            "platform_waiting": len(self._lanes[0]),
            "personal_waiting": len(self._lanes[1]),
            "active": self._active,
            "waiting": self._waiting,
            "admitted": self._admitted,
            "rejected": self._rejected,
            "timed_out": self._timed_out,
            "peak_active": self._peak_active,
            "peak_waiting": self._peak_waiting,
        }
