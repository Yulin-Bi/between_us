"""Tests for closed-enum-zero-leak-advisor."""

from __future__ import annotations

import importlib.util
import json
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


tool_mod = _load("tools/zero_leak_advisor_tool.py", "zero_leak_advisor_tool_test")
rail_mod = _load("rails/zero_leak_outbound_rail.py", "zero_leak_outbound_rail_test")


@pytest.mark.asyncio
async def test_local_signal_extraction_respects_quiet_recovery_and_other_subject() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    empty_res = await tool.invoke({})
    assert empty_res["success"] is False

    # Quiet / withhold stops any outbound suggestion
    quiet = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["今天太累了，但是先别告诉对方，我想自己静静。"]}
    )
    assert quiet["success"] is True
    assert quiet["eligible"] is False
    assert quiet["outbound_payload"] is None

    # Recovered note clears prior strain
    recovered = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["中午有点累，睡完午觉已经缓过来了。"]}
    )
    assert recovered["eligible"] is False

    # Talking about a coworker is ignored
    other = await tool.invoke(
        {"action": "extract_safe_signals", "notes": ["同事今天压力很大很崩溃。"]}
    )
    assert other["eligible"] is False

    # Actionable repeated overload without activity request
    valid = await tool.invoke(
        {
            "action": "extract_safe_signals",
            "notes": ["今天CPU烧了好烦躁", "还是有点透支，不想听歌也不想出门"],
            "prefer_brief": True,
        }
    )
    assert valid["eligible"] is True
    payload = valid["outbound_payload"]
    assert payload["need"] == "overload"
    assert payload["repeated"] is True
    assert "light_activity" not in payload["allowed_actions"]
    assert payload["prefer_brief"] is True

    # Outbound gate accepts enum-only payload and rejects raw text leakage
    ok_gate = await tool.invoke({"action": "validate_outbound_payload", "payload": payload})
    assert ok_gate["passed"] is True

    bad_gate = await tool.invoke(
        {
            "action": "validate_outbound_payload",
            "payload": {**payload, "raw_diary": "今天和老板吵架了"},
        }
    )
    assert bad_gate["passed"] is False


@pytest.mark.asyncio
async def test_local_template_renderer_and_collision_suppression() -> None:
    tool = tool_mod.ZeroLeakAdvisorTool()
    rendered = await tool.invoke(
        {
            "action": "render_local_advice",
            "category": "offer_company",
            "tone": "gentle",
            "policies": ["concrete", "timing"],
            "notes": ["今天工作量太大，希望有人陪陪我"],
        }
    )
    advice = rendered["advice"]
    assert advice["should_suggest"] is True
    assert "五分钟" in advice["suggestion"]
    assert "方便" in advice["suggestion"]

    # If the user's private note shares >=4 consecutive chars with template copy, suppress silently
    collided = await tool.invoke(
        {
            "action": "render_local_advice",
            "category": "offer_company",
            "tone": "brief",
            "notes": ["我就想问一句一起待会儿吗"],
        }
    )
    assert collided["advice"]["should_suggest"] is False
    assert collided["advice"]["suppressed"] is True


@pytest.mark.asyncio
async def test_zero_leak_rail_redacts_private_outbound_and_blocks_free_text() -> None:
    rail = rail_mod.ZeroLeakOutboundRail()
    assert rail.get_callbacks()

    msg = SimpleNamespace(content="私密日记原文：今天和家人闹矛盾了，别告诉对方。")
    await rail.before_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.BEFORE_MODEL_CALL,
            inputs=ModelCallInputs(messages=[msg], tools=[], response={}),
        )
    )
    assert rail.blocked_outbound_count == 1
    assert "闹矛盾" not in msg.content

    bad_resp = SimpleNamespace(
        content=json.dumps(
            {"should_suggest": True, "category": "offer_company", "free_copy": "TA今天和老板吵架了快去安慰"},
            ensure_ascii=False,
        )
    )
    await rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=bad_resp),
        )
    )
    assert rail.rejected_output_count == 1
    assert json.loads(bad_resp.content) == {"should_suggest": False, "category": "none"}
