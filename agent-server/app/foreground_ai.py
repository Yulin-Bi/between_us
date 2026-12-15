"""Per-event-loop admission for user-triggered model work, before paid claims."""

import asyncio
from collections import deque
from time import monotonic
from typing import Protocol

from app.config import Settings
from app.traffic_metrics import ai_queue

# Do not keep users waiting longer than the original budget if their lane
# made no progress. The hard deadline still includes this initial wait.
_CHAT_PROGRESS_CHECK_SECONDS = 12.0


class AIBusy(Exception):
    """Capacity was unavailable. No model or database claim was started."""


class ReleaseSlot(Protocol):
    def __call__(self, *, committed: bool = False) -> None: ...


class ForegroundAI:
    def __init__(self, settings: Settings) -> None:
        self._limit = settings.foreground_ai_concurrency
        self._queue_limit = settings.foreground_ai_queue_limit
        self._wait_seconds = settings.foreground_ai_wait_seconds
        self._chat_wait = settings.chat_queue_wait_seconds
        # A short platform burst can fill up to one more wave of waiting
        # positions. Never borrow personal slots or start more model calls.
        self._burst = min(settings.platform_chat_burst_limit, self._limit, self._queue_limit)
        waves = (self._queue_limit + self._burst + self._limit - 1) // self._limit
        self._wave_seconds = self._chat_wait / max(1, waves)
        self._fast_releases: deque[float] = deque(maxlen=self._limit)
        self._burst_queued = 0
        self._lanes: tuple[deque[asyncio.Future], deque[asyncio.Future]] = (deque(), deque())
        self._next = 0
        self._lane_admissions = [0, 0]
        self._reserved = 0
        self._active = 0
        self._admitted = self._rejected = self._timed_out = 0
        self._peak_active = self._peak_waiting = 0

    @property
    def busy(self) -> bool:
        return self._active + self._reserved >= self._limit

    def _can_burst(self) -> bool:
        # Require an entire wave of recent, individually fast releases.
        # This is an admission estimate. The normal deadlines still apply.
        return (
            len(self._lanes[0]) < self._queue_limit + self._burst
            and not self._lanes[1]
            and len(self._fast_releases) == self._limit
            and monotonic() - self._fast_releases[0] <= self._wave_seconds
        )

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

    async def acquire(self, *, chat: bool = False, personal: bool = False) -> ReleaseSlot:
        """Return an idempotent release callback transferable to an SSE response."""
        # FIFO within each lane, alternate when both have work. Idle capacity
        # is shared. Personal credentials never increase the process limit.
        if self.busy:
            index = int(personal)
            lane = self._lanes[index]
            wait = self._chat_wait if chat else self._wait_seconds
            overflow = len(lane) >= self._queue_limit
            if wait == 0 or (overflow and (personal or not chat or not self._can_burst())):
                self._rejected += 1
                raise AIBusy
            if overflow:
                self._burst_queued += 1
            waiter = asyncio.get_running_loop().create_future()
            before = self._lane_admissions[index]
            lane.append(waiter)
            received = False
            # A woken task already owns a reservation and no longer occupies
            # a queue position, even before its coroutine resumes.
            self._peak_waiting = max(self._peak_waiting, len(self._lanes[0]) + len(self._lanes[1]))
            try:
                with ai_queue.measure():
                    async with asyncio.timeout(wait):
                        if chat and wait > _CHAT_PROGRESS_CHECK_SECONDS:
                            # wait() leaves the original FIFO ticket in place. Requeueing
                            # here would let new arrivals overtake the second wave.
                            await asyncio.wait((waiter,), timeout=_CHAT_PROGRESS_CHECK_SECONDS)
                            if not waiter.done() and self._lane_admissions[index] == before:
                                raise TimeoutError
                        await waiter
                received = True
            except TimeoutError as exc:
                self._timed_out += 1
                self._rejected += 1
                raise AIBusy from exc
            finally:
                if waiter in lane:
                    lane.remove(waiter)
                elif not waiter.cancelled():
                    self._reserved -= 1
                    if not received:
                        # Cancelled between set_result and resumption.
                        self._wake()

        self._active += 1
        self._lane_admissions[int(personal)] += 1
        self._admitted += 1
        self._peak_active = max(self._peak_active, self._active)
        started = monotonic()
        released = False

        def release(*, committed: bool = False) -> None:
            nonlocal released
            if not released:
                released = True
                if chat and not personal and self._burst:
                    now = monotonic()
                    # A replay, cancellation or fast upstream failure does
                    # not establish that a new answer can be saved quickly.
                    if committed and now - started <= self._wave_seconds:
                        self._fast_releases.append(now)
                    else:
                        self._fast_releases.clear()
                self._active -= 1
                self._wake()

        return release

    def snapshot(self) -> dict[str, int | float]:
        """Process-lifetime counts only. Rejections include queue timeouts."""
        return {
            "limit": self._limit,
            "queue_limit": 2 * self._queue_limit + self._burst,
            "platform_chat_burst_limit": self._burst,
            "burst_queued": self._burst_queued,
            "lane_limit": self._queue_limit,
            "wait_seconds": self._wait_seconds,
            "chat_wait_seconds": self._chat_wait,
            "platform_waiting": len(self._lanes[0]),
            "personal_waiting": len(self._lanes[1]),
            "active": self._active,
            "reserved": self._reserved,
            "waiting": len(self._lanes[0]) + len(self._lanes[1]),
            "admitted": self._admitted,
            "rejected": self._rejected,
            "timed_out": self._timed_out,
            "peak_active": self._peak_active,
            "peak_waiting": self._peak_waiting,
        }
