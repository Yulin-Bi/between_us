"""openJiuwen Rail enforcing evidence-bound memory extraction and user-only scope."""

from __future__ import annotations

from typing import Any

from openjiuwen.core.single_agent.prompts.builder import PromptSection

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

_SECTION_NAME = "verifiable_hybrid_recall_policy"
_PROMPT_CONTENT = {
    "cn": (
        "【长期记忆与检索纪律】只提炼用户本人的稳定偏好与习惯，不把别人的习惯记到用户头上；"
        "每条候选记忆必须附带原文里一字不差的短摘录；与旧记忆冲突时保留旧版本并交由用户确认，不要静默覆盖。"
    ),
    "en": (
        "[Memory Grounding Policy] Extract only the user's own durable preferences and habits, "
        "never another person's habits. Bind every candidate to a verbatim source quote, and flag "
        "conflicts for user confirmation instead of silently overwriting older memories."
    ),
}


class EvidenceGroundingRail(DeepAgentRail):
    """Injects concise evidence-grounding rules and filters ungrounded memory candidates."""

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
            clean.append(item)

        if len(clean) != len(accepted):
            result["accepted"] = clean
