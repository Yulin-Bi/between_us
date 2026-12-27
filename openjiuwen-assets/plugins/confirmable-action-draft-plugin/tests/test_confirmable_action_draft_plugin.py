"""Tests for confirmable-action-draft-plugin (v1.1.0)."""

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


@pytest.mark.asyncio
async def test_memo_draft_and_complete_reopen_lifecycle_with_open_and_completed_refs() -> None:
    assert tool_mod.PLUGIN_VERSION == "1.1.0"
    assert rail_mod.PLUGIN_VERSION == "1.1.0"
    tool = tool_mod.ConfirmableWriteDraftTool()

    # 1. Confirmable memo draft (`kind="memo"`)
    memo_res = await tool.invoke(
        {
            "action": "draft_create_memo",
            "content": "周末整理书房清单：把旧书打包捐掉，再给阳台绿植换盆。\n顺便买两卷打包胶带。",
        }
    )
    assert memo_res["success"] is True
    memo = memo_res["draft"]
    assert memo["kind"] == "memo"
    assert memo["requires_confirmation"] is True
    assert len(memo["title"]) <= tool_mod.MAX_PREVIEW_LEN
    assert "顺便买两卷打包胶带" in memo["detail"]

    # 2. register_read assigns refs to BOTH open and completed todos and strips raw UUID `id` from both
    open_uuid = "11111111-1111-4111-8111-111111111111"
    done_uuid = "22222222-2222-4222-8222-222222222222"
    reg = await tool.invoke(
        {
            "action": "register_read",
            "records": [
                {
                    "id": open_uuid,
                    "content": "买猫砂",
                    "due_date": "2026-12-28",
                    "updated_at": "2026-12-26T09:00:00+08:00",
                },
                {
                    "id": done_uuid,
                    "content": "预约年度体检",
                    "completed_at": "2026-12-25T18:00:00+08:00",
                    "updated_at": "2026-12-25T18:00:00+08:00",
                },
            ],
        }
    )
    assert reg["success"] is True
    assert reg["registered_count"] == 2
    assert [r["ref"] for r in reg["records"]] == [1, 2]
    assert all("id" not in r for r in reg["records"])

    # 3. Open item -> draft_complete(done=True) succeeds and strips targetId from public draft
    done_res = await tool.invoke({"action": "draft_complete", "ref": 1, "done": True})
    assert done_res["success"] is True
    done_draft = done_res["draft"]
    assert done_draft["kind"] == "todo_complete"
    assert done_draft["done"] is True
    assert done_draft["requires_confirmation"] is True
    assert "targetId" not in done_draft
    assert open_uuid not in str(done_draft)

    # Open item cannot be reopened
    reopen_open = await tool.invoke({"action": "draft_complete", "ref": 1, "done": False})
    assert reopen_open["success"] is False

    # 4. Completed item -> draft_update is REJECTED; duplicate done=True is REJECTED; ONLY done=False reopens
    edit_done = await tool.invoke({"action": "draft_update", "ref": 2, "content": "改一下已完成待办"})
    assert edit_done["success"] is False
    assert "已完成" in edit_done["error"]

    done_again = await tool.invoke({"action": "draft_complete", "ref": 2, "done": True})
    assert done_again["success"] is False

    reopen_res = await tool.invoke({"action": "draft_complete", "ref": 2, "done": False})
    assert reopen_res["success"] is True
    reopen_draft = reopen_res["draft"]
    assert reopen_draft["kind"] == "todo_complete"
    assert reopen_draft["done"] is False
    assert "targetId" not in reopen_draft
    assert done_uuid not in str(reopen_draft)


def test_sanitize_public_draft_strips_internal_target_id_without_mutating_internal() -> None:
    tracker = tool_mod.DraftActionTracker()
    target_uuid = "33333333-3333-4333-8333-333333333333"
    tagged = tracker.register_records(
        [{"id": target_uuid, "content": "寄出快递", "due_date": "2026-12-29"}]
    )
    assert tagged[0]["ref"] == 1
    assert "id" not in tagged[0]

    internal = tracker.draft_complete(1, done=True)
    assert internal["targetId"] == target_uuid

    public = tool_mod.sanitize_public_draft(internal)
    assert "targetId" not in public
    assert target_uuid not in str(public)
    assert public["kind"] == "todo_complete"
    assert public["done"] is True
    # Original internal dict remains intact for trusted backend commit
    assert internal["targetId"] == target_uuid


@pytest.mark.asyncio
async def test_strong_credential_guard_blocks_secrets_and_allows_benign_text() -> None:
    tool = tool_mod.ConfirmableWriteDraftTool()
    api_key = "sk-" + "live-0123456789abcdef1234"
    jwt_tok = "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0" + ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    bank_card = "4532-0151-" + "1283-0366"
    cn_id = "1101051949" + "1231002X"

    for bad_text in (
        f"记住我的接口密钥 {api_key}",
        f"临时令牌 {jwt_tok}",
        f"还款卡号 {bank_card}",
        f"证件号 {cn_id}",
    ):
        todo_res = await tool.invoke({"action": "draft_create", "content": bad_text})
        assert todo_res["success"] is False, f"Expected credential block on todo: {bad_text}"
        memo_res = await tool.invoke({"action": "draft_create_memo", "content": bad_text})
        assert memo_res["success"] is False, f"Expected credential block on memo: {bad_text}"

    # Ordinary numbers / train ticket / everyday noun must pass
    ok_memo = await tool.invoke(
        {"action": "draft_create_memo", "content": "明天坐高铁 G20261225，买个新密码箱花了 299 元。"}
    )
    assert ok_memo["success"] is True
    assert ok_memo["draft"]["kind"] == "memo"


@pytest.mark.asyncio
async def test_write_confirmation_rail_guards_memo_complete_uuid_and_strips_target_id() -> None:
    rail = rail_mod.WriteConfirmationRail()
    await rail.before_invoke(
        AgentCallbackContext(agent=None, event=AgentCallbackEvent.BEFORE_INVOKE, inputs=InvokeInputs(query="勾完成"))
    )

    # Raw UUID passed to draft_complete ref is blocked
    bad_complete = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.BEFORE_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="confirmable_write_draft",
            tool_args={
                "action": "draft_complete",
                "ref": "44444444-4444-4444-8444-444444444444",
                "done": True,
            },
        ),
    )
    await rail.before_tool_call(bad_complete)
    assert bad_complete.extra.get("_skip_tool") is True
    assert bad_complete.inputs.tool_result["blocked"] is True

    # after_tool_call strips internal targetId defense-in-depth and counts the turn's draft
    after_ctx = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.AFTER_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="confirmable_write_draft",
            tool_args={"action": "draft_complete", "ref": 1, "done": True},
            tool_result={
                "success": True,
                "draft": {
                    "kind": "todo_complete",
                    "title": "买猫砂",
                    "targetId": "44444444-4444-4444-8444-444444444444",
                    "done": True,
                    "requires_confirmation": True,
                },
            },
        ),
    )
    await rail.after_tool_call(after_ctx)
    assert "targetId" not in after_ctx.inputs.tool_result["draft"]

    # Second draft (draft_create_memo) in same turn is blocked
    second_memo = AgentCallbackContext(
        agent=None,
        event=AgentCallbackEvent.BEFORE_TOOL_CALL,
        inputs=ToolCallInputs(
            tool_name="confirmable_write_draft",
            tool_args={"action": "draft_create_memo", "content": "顺手再记一条随记"},
        ),
    )
    await rail.before_tool_call(second_memo)
    assert second_memo.extra.get("_skip_tool") is True
    assert second_memo.inputs.tool_result["blocked"] is True
