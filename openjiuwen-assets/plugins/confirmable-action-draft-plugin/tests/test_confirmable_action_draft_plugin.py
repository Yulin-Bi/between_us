"""Tests for confirmable-action-draft-plugin."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from openjiuwen.core.single_agent.rail.base import AgentCallbackContext, AgentCallbackEvent, InvokeInputs, ModelCallInputs, ToolCallInputs

PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, PLUGIN_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tool_mod = _load("tools/confirmable_draft_tool.py", "confirmable_draft_tool_test")
rail_mod = _load("rails/write_confirmation_rail.py", "write_confirmation_rail_test")


@pytest.mark.asyncio
async def test_read_before_edit_preserves_fields_and_rejects_unseen_ref() -> None:
    tool = tool_mod.ConfirmableWriteDraftTool()
    empty_res = await tool.invoke({})
    assert empty_res["success"] is False

    reg = await tool.invoke(
        {
            "action": "register_read",
            "records": [
                {
                    "id": "11111111-1111-4111-8111-111111111111",
                    "content": "交周报",
                    "due_date": "2026-12-25",
                    "updated_at": "2026-12-24T10:00:00+08:00",
                }
            ],
        }
    )
    assert reg["success"] is True
    assert reg["registered_count"] == 1
    assert "id" not in reg["records"][0]
    ref = reg["records"][0]["ref"]
    assert ref == 1

    # Partial edit: change only due_date, keep original title intact
    upd = await tool.invoke({"action": "draft_update", "ref": ref, "due_date": "2026-12-27"})
    assert upd["success"] is True
    draft = upd["draft"]
    assert draft["requires_confirmation"] is True
    assert draft["title"] == "交周报"
    assert draft["due_date"] == "2026-12-27"
    assert draft["previous_due_date"] == "2026-12-25"

    # Unseen ref rejected
    bad = await tool.invoke({"action": "draft_update", "ref": 99, "content": "乱改"})
    assert bad["success"] is False

    # Identical no-op edit rejected
    noop = await tool.invoke({"action": "draft_update", "ref": ref, "content": "交周报"})
    assert noop["success"] is False


@pytest.mark.asyncio
async def test_confidential_clause_and_session_epoch_guard() -> None:
    tool = tool_mod.ConfirmableWriteDraftTool()
    leaked = await tool.invoke(
        {
            "action": "check_shareable",
            "content": "周末先不聚餐了，因为我体检指标偏高。",
            "user_messages": ["体检指标偏高这件事先保密，别告诉对方。帮我发个消息说周末先不聚餐了。"],
        }
    )
    assert leaked["success"] is True
    assert leaked["passed"] is False
    assert leaked["leaked_fragments"]

    clean = await tool.invoke(
        {
            "action": "check_shareable",
            "content": "周末我先休息一下，聚餐改到下周好不好？",
            "user_messages": ["体检指标偏高这件事先保密，别告诉对方。帮我发个消息说周末先不聚餐了。"],
        }
    )
    assert clean["passed"] is True

    switched = await tool.invoke(
        {
            "action": "verify_commit",
            "captured_owner": "user_a",
            "captured_epoch": 1,
            "current_owner": "user_b",
            "current_epoch": 2,
        }
    )
    assert switched["allowed"] is False


@pytest.mark.asyncio
async def test_write_confirmation_rail_blocks_conflicts_and_false_claims() -> None:
    rail = rail_mod.WriteConfirmationRail()
    assert rail.get_callbacks()
    await rail.before_invoke(
        AgentCallbackContext(agent=None, event=AgentCallbackEvent.BEFORE_INVOKE, inputs=InvokeInputs(query="改待办"))
    )

    # First draft succeeds
    after_ctx = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.AFTER_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="confirmable_write_draft",
            tool_args={"action": "draft_update", "ref": 1},
            tool_result={"success": True, "draft": {"kind": "task_update", "requires_confirmation": True}},
        ),
    )
    await rail.after_tool_call(after_ctx)

    # Second draft in the same turn is blocked
    second_ctx = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.BEFORE_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="confirmable_write_draft",
            tool_args={"action": "draft_create", "content": "再加一条"},
        ),
    )
    await rail.before_tool_call(second_ctx)
    assert second_ctx.extra.get("_skip_tool") is True
    assert second_ctx.inputs.tool_result["blocked"] is True

    # New turn where write fails: false "已经修改好了" gets corrected
    await rail.before_invoke(
        AgentCallbackContext(agent=None, event=AgentCallbackEvent.BEFORE_INVOKE, inputs=InvokeInputs(query="删记录"))
    )
    bad_direct = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.BEFORE_TOOL_CALL,
        inputs=ToolCallInputs(tool_name="delete_record_now", tool_args={"id": "1"}),
    )
    await rail.before_tool_call(bad_direct)
    assert bad_direct.extra.get("_skip_tool") is True

    fake_reply = SimpleNamespace(content="我已经帮你修改好了！")
    await rail.after_model_call(
        AgentCallbackContext(
            agent=None,
            event=AgentCallbackEvent.AFTER_MODEL_CALL,
            inputs=ModelCallInputs(messages=[], tools=[], response=fake_reply),
        )
    )
    assert "没有被改动" in fake_reply.content
