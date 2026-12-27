"""openJiuwen Rail that enforces human confirmation, single-turn write exclusivity, and honest replies (v1.1.0)."""

from __future__ import annotations

import json
import re
from typing import Any

from openjiuwen.core.foundation.llm import ToolMessage

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

PLUGIN_VERSION = "1.1.0"
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_FALSE_COMMIT_RE = re.compile(
    r"(?:已经|已)(?:帮你|为你)?(?:修改|更新|保存|创建|删除|完成|发送)(?:好了|成功|完成|完毕)?"
)
_DRAFT_ACTIONS = frozenset({"draft_create", "draft_create_memo", "draft_update", "draft_complete"})
_INTERNAL_DRAFT_ID_KEYS = frozenset({"targetId", "target_id", "target_record_id", "record_id", "id"})


def _parse_tool_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


class WriteConfirmationRail(DeepAgentRail):
    """Blocks unconfirmed direct writes, invented UUIDs, conflicting drafts, and false success claims."""

    def __init__(self) -> None:
        super().__init__()
        self._agent: Any | None = None
        self._turn_draft_count: int = 0
        self._turn_blocked_writes: int = 0

    def init(self, agent: Any) -> None:
        self._agent = agent
        self._turn_draft_count = 0
        self._turn_blocked_writes = 0

    def uninit(self, agent: Any) -> None:
        self._agent = None
        self._turn_draft_count = 0
        self._turn_blocked_writes = 0

    @staticmethod
    def _reject_tool_call(ctx: Any, reason: str) -> None:
        inputs = getattr(ctx, "inputs", None)
        payload = {"success": False, "blocked": True, "error": reason}
        if hasattr(ctx, "extra") and isinstance(ctx.extra, dict):
            ctx.extra["_skip_tool"] = True
        if inputs is not None:
            inputs.tool_result = payload
            tool_call = getattr(inputs, "tool_call", None)
            call_id = getattr(tool_call, "id", None) or getattr(inputs, "tool_call_id", None) or "blocked_write"
            inputs.tool_msg = ToolMessage(
                tool_call_id=str(call_id),
                content=json.dumps(payload, ensure_ascii=False),
            )

    async def before_invoke(self, ctx: Any) -> None:
        self._turn_draft_count = 0
        self._turn_blocked_writes = 0

    async def before_tool_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        if inputs is None:
            return
        tool_name = str(getattr(inputs, "tool_name", "") or "")
        args = _parse_tool_args(getattr(inputs, "tool_args", None))
        action = str(args.get("action") or "")

        is_draft_call = tool_name == "confirmable_write_draft" and action in _DRAFT_ACTIONS
        is_direct_mutation = (
            tool_name
            and tool_name != "confirmable_write_draft"
            and any(k in tool_name.lower() for k in ("delete", "update", "write", "commit"))
            and not args.get("confirmed_by_user")
        )

        if is_direct_mutation:
            self._turn_blocked_writes += 1
            self._reject_tool_call(
                ctx,
                "写操作必须先生成确认卡片并等待用户点击确认，已拦截直接修改。",
            )
            return

        if is_draft_call:
            if self._turn_draft_count >= 1:
                self._turn_blocked_writes += 1
                self._reject_tool_call(
                    ctx,
                    "同一轮对话只允许生成一张待确认卡片，避免同时出现多张冲突操作。",
                )
                return
            if action in ("draft_update", "draft_complete"):
                ref = args.get("ref")
                if isinstance(ref, str) and _UUID_RE.search(ref):
                    self._turn_blocked_writes += 1
                    self._reject_tool_call(
                        ctx,
                        "禁止直接传入数据库 UUID，请先查询记录并使用本轮返回的整数编号 ref。",
                    )
                    return

    async def after_tool_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        if inputs is None:
            return
        result = getattr(inputs, "tool_result", None)
        if not isinstance(result, dict):
            return
        if result.get("success") and isinstance(result.get("draft"), dict):
            draft = result["draft"]
            for internal_key in _INTERNAL_DRAFT_ID_KEYS:
                draft.pop(internal_key, None)
            if draft.get("requires_confirmation") is not True:
                draft["requires_confirmation"] = True
            self._turn_draft_count += 1
        elif result.get("success") is False:
            tool_name = str(getattr(inputs, "tool_name", "") or "")
            args = _parse_tool_args(getattr(inputs, "tool_args", None))
            if tool_name == "confirmable_write_draft" and args.get("action") in _DRAFT_ACTIONS:
                self._turn_blocked_writes += 1

    async def after_model_call(self, ctx: Any) -> None:
        if self._turn_blocked_writes <= 0 or self._turn_draft_count > 0:
            return
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if isinstance(content, str) and _FALSE_COMMIT_RE.search(content):
            setattr(
                response,
                "content",
                "这一轮的修改卡片还没生成成功，数据目前没有被改动。你可以先让我查一下原记录，再发你确认卡片。",
            )
