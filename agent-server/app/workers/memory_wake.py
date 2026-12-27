"""One dedicated PostgreSQL session delivers lossy hints to the memory poller."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import logging

import asyncpg

logger = logging.getLogger(__name__)
_CHANNEL = "zhijian_memory_work"
_COALESCE_SECONDS = 0.25
_BURST_NOTICES = 5
_MAX_WINDOWS = 12  # At most three seconds, including the first window.


class MemoryWake:
    def __init__(self) -> None:
        self.signal = asyncio.Event()
        self.listening = False
        self.notifications = 0
        self.early_polls = 0
        self.disconnects = 0

    def snapshot(self) -> dict[str, int | bool]:
        return {
            "listening": self.listening,
            "notifications": self.notifications,
            "earlyPolls": self.early_polls,
            "disconnects": self.disconnects,
        }

    def notify(self, user_id: str | None = None) -> None:
        """Trigger a non-blocking local wake-up hint after a committed memory mutation.

        Never retains user identifiers or payload text; the database RPC remains authoritative.
        """
        del user_id
        self.notifications += 1
        self.signal.set()

    def _notify(self, _conn, _pid, _channel, _payload) -> None:
        # Neither trust nor retain the payload. The RPC is authoritative.
        self.notify()

    async def wait_idle(self, delay: float) -> None:
        # Preserve the existing deadline. Under sustained foreground writes
        # give producers a head start, without starving the worker.
        try:
            async with asyncio.timeout(delay):
                await self.signal.wait()
                for _ in range(_MAX_WINDOWS):
                    start = self.notifications
                    await asyncio.sleep(_COALESCE_SECONDS)
                    if self.notifications - start < _BURST_NOTICES:
                        break
        except TimeoutError:
            return
        self.early_polls += 1

    async def listen(self, database_url: str) -> None:
        dsn = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        backoff = 2
        while True:
            conn = None
            try:
                conn = await asyncpg.connect(
                    dsn, timeout=5, command_timeout=5,
                    server_settings={"application_name": "zhijian-memory-wake"},
                )
                ended = asyncio.Event()
                conn.add_termination_listener(lambda _, event=ended: event.set())
                await conn.add_listener(_CHANNEL, self._notify)
                self.listening = True
                # Recheck work committed while disconnected, including the
                # race between starting LISTEN and the first due snapshot.
                self.signal.set()
                while True:
                    try:
                        async with asyncio.timeout(60):
                            await ended.wait()
                        break
                    except TimeoutError:
                        await conn.execute("SELECT 1")
                        backoff = 2
            except Exception as exc:
                # A DSN or a PostgreSQL error can contain credentials.
                logger.warning("Memory listener unavailable (%s), polling continues", type(exc).__name__)
            finally:
                self.listening = False
                if conn is not None:
                    with suppress(Exception):
                        await conn.close(timeout=2)
            self.disconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)
