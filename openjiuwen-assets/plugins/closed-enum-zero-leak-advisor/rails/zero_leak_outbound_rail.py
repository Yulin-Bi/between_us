"""openJiuwen Rail preventing private raw text from leaking outbound and constraining model choices."""

from __future__ import annotations

import json
import re
from typing import Any

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

_ALLOWED_ACTIONS = frozenset(
    {"offer_company", "give_space", "light_activity", "gentle_check_in", "none"}
)
_ALLOWED_TONES = frozenset({"gentle", "brief"})
_PRIVATE_MARKER_RE = re.compile(
    r"请保密|不要外传|别告诉对方|别让对方知道|免打扰|勿扰|私密日记原文"
)


class ZeroLeakOutboundRail(DeepAgentRail):
    """Redacts raw private notes before outbound LLM calls and validates closed-enum replies."""

    def __init__(self) -> None:
        super().__init__()
        self._agent: Any | None = None
        self.blocked_outbound_count: int = 0
        self.rejected_output_count: int = 0

    def init(self, agent: Any) -> None:
        self._agent = agent

    def uninit(self, agent: Any) -> None:
        self._agent = None

    async def before_model_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        messages = getattr(inputs, "messages", None) if inputs is not None else None
        if not isinstance(messages, list):
            return
        for msg in messages:
            content = getattr(msg, "content", None)
            if isinstance(content, str) and _PRIVATE_MARKER_RE.search(content):
                self.blocked_outbound_count += 1
                setattr(
                    msg,
                    "content",
                    json.dumps(
                        {"should_suggest": False, "reason": "private_note_redacted_locally"},
                        ensure_ascii=False,
                    ),
                )

    async def after_model_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if not isinstance(content, str) or not content.strip():
            return
        stripped = content.strip()
        if not stripped.startswith("{"):
            return
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return
        if not isinstance(parsed, dict) or "should_suggest" not in parsed:
            return

        category = parsed.get("category")
        tone = parsed.get("tone", "gentle")
        extra_keys = set(parsed.keys()) - {"should_suggest", "category", "tone"}
        if (
            extra_keys
            or not isinstance(parsed.get("should_suggest"), bool)
            or category not in _ALLOWED_ACTIONS
            or tone not in _ALLOWED_TONES
        ):
            self.rejected_output_count += 1
            setattr(
                response,
                "content",
                json.dumps({"should_suggest": False, "category": "none"}, ensure_ascii=False),
            )
