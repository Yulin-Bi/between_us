"""openJiuwen Rail enforcing evidence-bound memory extraction, third-party guard, and conflict safety."""

from __future__ import annotations

import re
from typing import Any

from openjiuwen.core.single_agent.prompts.builder import PromptSection

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

_SECTION_NAME = "verifiable_hybrid_recall_policy"
_PROMPT_CONTENT = {
    "cn": (
        "【长期记忆与检索纪律】只提炼用户本人的稳定偏好与习惯，不把他人习惯记到用户头上；"
        "每条候选记忆必须附带原文里一字不差的短摘录；与旧记忆冲突时保留旧版本并注明冲突类型交由用户确认，"
        "不得用更早的旧证据覆盖新记忆，也不要静默改写用户手动编辑过的记忆。"
    ),
    "en": (
        "[Memory Grounding Policy] Extract only the user's own durable preferences and habits, "
        "never another person's habits. Bind every candidate to a verbatim source quote, classify "
        "conflicts for user confirmation instead of silently overwriting older or user-authored memories."
    ),
}
_THIRD_PARTY_PREFIX_RE = re.compile(
    r"^\s*(?:平时|通常|一般|每天|最近)?(?:我的?)?(?:同事|朋友|室友|同学|老板|邻居|伴侣|对象|对方|家人|他|她|TA)"
    r"[^\s，,。！？!?]{0,8}(?:喜欢|偏爱|偏好|习惯|讨厌|不爱|不吃|不喝|爱喝|爱吃|过敏)"
)
_SELF_EXP_RE = re.compile(r"(?:让我|使我|我会|我感到|我觉得|我希望|我需要|我喜欢|我习惯)")


class EvidenceGroundingRail(DeepAgentRail):
    """Injects concise evidence-grounding rules and filters ungrounded or third-party candidates."""

    def __init__(self) -> None:
        super().__init__()
        self._agent: Any | None = None
        self.filtered_candidates: int = 0

    def init(self, agent: Any) -> None:
        self._agent = agent

    def uninit(self, agent: Any) -> None:
        builder = getattr(self._agent, "system_prompt_builder", None)
        if builder is not None and hasattr(builder, "remove_section"):
            builder.remove_section(_SECTION_NAME)
        self._agent = None

    async def before_model_call(self, ctx: Any) -> None:
        builder = getattr(self._agent, "system_prompt_builder", None)
        if builder is not None and hasattr(builder, "add_section"):
            builder.add_section(PromptSection(name=_SECTION_NAME, content=_PROMPT_CONTENT))

    async def after_tool_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        if inputs is None:
            return
        result = getattr(inputs, "tool_result", None)
        if not isinstance(result, dict):
            return
        accepted = result.get("accepted")
        if not isinstance(accepted, list):
            return

        clean: list[dict[str, Any]] = []
        for item in accepted:
            if not isinstance(item, dict):
                self.filtered_candidates += 1
                continue
            content = str(item.get("content") or "")
            if _THIRD_PARTY_PREFIX_RE.search(content) and not _SELF_EXP_RE.search(content):
                self.filtered_candidates += 1
                continue
            evidence = item.get("evidence")
            has_quote = (
                isinstance(evidence, list)
                and len(evidence) > 0
                and all(
                    isinstance(ev, dict) and isinstance(ev.get("quote"), str) and len(ev["quote"].strip()) >= 2
                    for ev in evidence
                )
            )
            if not has_quote:
                self.filtered_candidates += 1
                continue
            if item.get("decision") == "conflicting" and not item.get("related_memory"):
                self.filtered_candidates += 1
                continue
            if item.get("recommended_action") == "block_stale":
                self.filtered_candidates += 1
                continue
            clean.append(item)

        if len(clean) != len(accepted):
            result["accepted"] = clean
