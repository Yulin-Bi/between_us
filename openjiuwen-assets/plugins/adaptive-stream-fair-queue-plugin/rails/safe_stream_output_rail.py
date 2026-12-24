"""openJiuwen Rail guarding model outputs against leaked UUIDs, internal tokens, and control chars."""

from __future__ import annotations

import re
from typing import Any

try:
    from openjiuwen.harness.rails.base import DeepAgentRail
except Exception:  # pragma: no cover - fallback when harness extras are absent
    from openjiuwen.core.single_agent.rail import AgentRail as DeepAgentRail

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class SafeStreamOutputRail(DeepAgentRail):
    """Switches leaky replies to a clean buffered fallback and strips invisible control chars."""

    def __init__(self) -> None:
        super().__init__()
        self._agent: Any | None = None
        self.reset_count: int = 0

    def init(self, agent: Any) -> None:
        self._agent = agent

    def uninit(self, agent: Any) -> None:
        self._agent = None

    async def after_model_call(self, ctx: Any) -> None:
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if not isinstance(content, str) or not content:
            return

        if _UUID_RE.search(content) or _INTERNAL_META_RE.search(content):
            self.reset_count += 1
            setattr(
                response,
                "content",
                "刚才生成的回复里带入了内部系统标识，已自动拦截并切回安全提示，请换一种说法重试。",
            )
            return

        cleaned = _CONTROL_CHAR_RE.sub("", content)
        if cleaned != content:
            setattr(response, "content", cleaned)
