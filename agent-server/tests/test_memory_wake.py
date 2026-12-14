from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.workers import background, memory_wake
from app.workers.memory_wake import MemoryWake


@pytest.mark.asyncio
async def test_hints_coalesce_without_extending_the_poll_deadline(monkeypatch):
    wake = MemoryWake()
    monkeypatch.setattr(memory_wake, "_COALESCE_SECONDS", 0.001)
    for i in range(100):
        wake._notify(None, i, "channel", "untrusted")
    await wake.wait_idle(1)
    assert wake.early_polls == 1 and wake.notifications == 100
    assert "untrusted" not in str(wake.snapshot())
    wake.signal.clear()
    await wake.wait_idle(0.01)
    assert wake.early_polls == 1
    monkeypatch.setattr(memory_wake, "_COALESCE_SECONDS", 1)
    wake.signal.set()
    async with asyncio.timeout(0.5):
        await wake.wait_idle(0.01)
    assert wake.early_polls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("rate,windows", [(0, 1), (4, 1), (5, 12)])
async def test_only_sustained_writes_extend_coalescing_with_a_hard_cap(monkeypatch, rate, windows):
    wake = MemoryWake()
    slices = []

    async def sleep(delay):
        slices.append(delay)
        for _ in range(rate):
            wake._notify(None, 0, "", "")
        assert len(slices) <= 12

    wake.signal.set()
    monkeypatch.setattr(memory_wake, "asyncio", SimpleNamespace(
        sleep=sleep, timeout=asyncio.timeout,
    ))
    await wake.wait_idle(10)
    assert slices == [0.25] * windows
    assert wake.early_polls == 1


@pytest.mark.asyncio
async def test_listener_survives_connect_failure_and_disconnect(monkeypatch, caplog):
    wake = MemoryWake()
    attempts, closed, delays = [], [], []
    ready = asyncio.Event()
    release = asyncio.Event()

    class Connection:
        def add_termination_listener(self, cb):
            self.end = cb

        async def add_listener(self, channel, callback):
            assert channel == "zhijian_memory_work"
            callback(self, 1, channel, "")
            if len(attempts) == 2:
                self.end(self)
            else:
                ready.set()

        async def close(self, timeout):
            closed.append(timeout)

    async def connect(dsn, **kwargs):
        assert dsn == "postgresql://user:sensitive@db:5432/postgres"
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise OSError(dsn)
        return Connection()

    async def sleep(delay):
        delays.append(delay)
        if len(delays) > 2:
            await release.wait()

    monkeypatch.setattr(memory_wake.asyncpg, "connect", connect)
    monkeypatch.setattr(memory_wake, "asyncio", SimpleNamespace(
        sleep=sleep, Event=asyncio.Event, timeout=asyncio.timeout,
    ))
    task = asyncio.create_task(wake.listen("postgresql+asyncpg://user:sensitive@db:5432/postgres"))
    try:
        await asyncio.wait_for(ready.wait(), 1)
        assert wake.listening and wake.signal.is_set()
        assert wake.disconnects == 2 and wake.notifications == 2
        assert delays == [2, 4]
        assert "sensitive" not in caplog.text
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert closed == [2, 2] and not wake.listening


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,dsn", [(False, "postgresql://db"), (True, ""), (True, "postgresql://db")])
async def test_scheduler_owns_listener_and_cleans_up_on_stop(monkeypatch, enabled, dsn):
    settings = Settings(_env_file=None, database_url=dsn, memory_wake_enabled=enabled)
    worker = background.BackgroundWorkerOrchestrator(settings, None, None, None, None, None, None)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def listen(url):
        assert url == dsn
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def poll(*, use_hints):
        assert use_hints == bool(enabled and dsn)
        await asyncio.sleep(0)
        assert started.is_set() == use_hints
        raise asyncio.CancelledError

    monkeypatch.setattr(worker.memory_wake, "listen", listen)
    monkeypatch.setattr(worker, "_poll_queues", poll)
    with pytest.raises(asyncio.CancelledError):
        await worker._schedule()
    assert stopped.is_set() == bool(enabled and dsn)


@pytest.mark.asyncio
async def test_hint_during_snapshot_survives_and_cannot_skip_busy_wait_or_backoff(monkeypatch):
    checks, sleeps, waits = [], [], []

    async def sleep(delay):
        sleeps.append(delay)
        await asyncio.sleep(0)
        if len(sleeps) == 4:
            raise asyncio.CancelledError

    class DB:
        async def rpc_as_admin(self, name, args):
            if name == "set_review_runtime_ready":
                return True
            checks.append(name)
            assert not worker.memory_wake.signal.is_set()
            worker.memory_wake.signal.set()
            if len(checks) == 3:
                raise OSError()
            return {"extract": len(checks) in (2, 4)}

    async def wait_idle(delay):
        assert worker.memory_wake.signal.is_set()
        waits.append(delay)
        if len(waits) > 1:
            raise asyncio.CancelledError

    async def drain(name):
        pass

    worker = background.BackgroundWorkerOrchestrator(
        Settings(_env_file=None), DB(), SimpleNamespace(vector_backend="pgvector"), None, None, None, None
    )
    monkeypatch.setattr(background, "asyncio", SimpleNamespace(
        sleep=sleep, get_running_loop=asyncio.get_running_loop, create_task=asyncio.create_task,
        gather=asyncio.gather,
    ))
    monkeypatch.setattr(worker.memory_wake, "wait_idle", wait_idle)
    monkeypatch.setattr(worker, "_drain", drain)
    with pytest.raises(asyncio.CancelledError):
        await worker._poll_queues(use_hints=True)
    assert waits == [10]
    assert sleeps == [15, 2, 40, 2]
    assert checks == ["worker_due"] + ["memory_worker_due"] * 3
