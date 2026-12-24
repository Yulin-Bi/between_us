"""Tests for adaptive-stream-fair-queue-plugin."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from openjiuwen.core.single_agent.rail.base import AgentCallbackContext, AgentCallbackEvent, ModelCallInputs

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool_mod = _load("tools/fair_queue_stream_tool.py", "fair_queue_stream_tool_test")
rail_mod = _load("rails/safe_stream_output_rail.py", "safe_stream_output_rail_test")


@pytest.mark.asyncio
async def test_split_identifier_across_chunks_is_held_and_reset() -> None:
    tool = tool_mod.StreamQueueControlTool()
    empty_res = await tool.invoke({})
    assert empty_res["success"] is False

    # Boundary check holds trailing partial internal field prefix
    boundary = await tool.invoke({"action": "check_chunk_boundary", "text": "当前权限由 service_"})
    assert boundary["success"] is True
    assert boundary["safe_to_emit"] == "当前权限由 "
    assert boundary["held_back"] == "service_"

    # Split UUID across two chunks triggers reset and buffered fallback
    res = await tool.invoke(
        {
            "action": "sanitize_stream",
            "chunks": [
                "你好，记录是 550e8400-e29b-",
                "41d4-a716-446655440000 请查收。",
            ],
        }
    )
    assert res["success"] is True
    assert res["mode"] == "buffered"
    assert res["reset_triggered"] is True
    assert "UUID_LEAK" in res["violations"]
    assert "550e8400" not in res["final_text"]

    # Clean stream emits smoothly without reset
    ok = await tool.invoke(
        {
            "action": "sanitize_stream",
            "chunks": ["今天天气不错，", "记得按时休息。"],
        }
    )
    assert ok["mode"] == "stream"
    assert ok["reset_triggered"] is False
    assert ok["final_text"] == "今天天气不错，记得按时休息。"


@pytest.mark.asyncio
async def test_dual_lane_fair_queue_alternates_and_trips_stall_breaker() -> None:
    queue = tool_mod.DualLaneFairQueue(
        concurrency_limit=1,
        lane_queue_limit=4,
        wait_seconds=1.0,
        chat_wait_seconds=1.0,
        progress_check_seconds=0.05,
        platform_burst_limit=0,
    )
    first_release = await queue.acquire(chat=True, personal=False)
    order: list[str] = []

    async def waiter(name: str, personal: bool) -> None:
        rel = await queue.acquire(chat=True, personal=personal)
        order.append(name)
        rel(committed=True)

    # Queue two platform waiters then one personal waiter
    p1 = asyncio.create_task(waiter("platform-1", False))
    p2 = asyncio.create_task(waiter("platform-2", False))
    k1 = asyncio.create_task(waiter("personal-1", True))
    await asyncio.sleep(0.01)

    first_release(committed=True)
    await asyncio.gather(p1, p2, k1)
    # Personal lane is NOT starved behind all platform waiters
    assert order == ["platform-1", "personal-1", "platform-2"]

    # Stall breaker trips early when slot makes zero progress
    stall_release = await queue.acquire(chat=True, personal=False)
    with pytest.raises(tool_mod.QueueBusyError):
        await queue.acquire(chat=True, personal=False)
    stall_release(committed=False)


@pytest.mark.asyncio
async def test_safe_stream_output_rail_scrubs_leaks() -> None:
    rail = rail_mod.SafeStreamOutputRail()
    assert rail.get_callbacks()
    resp = SimpleNamespace(content="内部字段 service_role 不该出现")
    await rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=resp),
        )
    )
    assert rail.reset_count == 1
    assert "service_role" not in resp.content
