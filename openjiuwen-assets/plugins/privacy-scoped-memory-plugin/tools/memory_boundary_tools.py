"""openJiuwen LocalFunction tools exposed by `privacy-scoped-memory-plugin`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from openjiuwen.core.foundation.tool import LocalFunction, ToolCard

# Support direct import whether mounted as a Hub plugin directory or Python package
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from rails.privacy_firewall_rail import DecayPolicy, audit_private_disclosure  # noqa: E402


def build_privacy_memory_tools() -> list[LocalFunction]:
    """Return ready-to-register openJiuwen LocalFunction tools for privacy governance."""

    async def tool_audit_disclosure(
        public_text: str,
        private_sources: list[str] | None = None,
        block_attribution: bool = True,
    ) -> str:
        res = audit_private_disclosure(
            public_text,
            private_sources or [],
            block_attribution=block_attribution,
        )
        return json.dumps(
            {
                "passed": res.passed,
                "violations": res.violations,
                "redacted_snippets": res.redacted_snippets,
            },
            ensure_ascii=False,
        )

    async def tool_score_memory_decay(
        age_days: float,
        confirmed: bool = False,
        memory_kind: str = "pattern",
        half_life_days: float = 45.0,
    ) -> str:
        policy = DecayPolicy(inferred_half_life_days=half_life_days)
        kind: Any = (
            memory_kind
            if memory_kind in ("preference", "pattern", "episodic", "shared_fact")
            else "pattern"
        )
        weight = policy.compute_weight(
            age_days=age_days,
            confirmed=confirmed,
            memory_kind=kind,
        )
        return json.dumps(
            {
                "age_days": age_days,
                "confirmed": confirmed,
                "memory_kind": kind,
                "decay_weight": round(weight, 4),
            },
            ensure_ascii=False,
        )

    return [
        LocalFunction(
            card=ToolCard(
                id="audit_privacy_disclosure",
                name="audit_privacy_disclosure",
                description="校验对外输出文本是否泄漏任何私密原文片段、归因指代、UUID 或内部字段。",
                input_params={
                    "type": "object",
                    "properties": {
                        "public_text": {"type": "string", "description": "待发布的公共输出文本"},
                        "private_sources": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "受保护的私密原文列表",
                        },
                        "block_attribution": {
                            "type": "boolean",
                            "description": "是否拦截「一方提到/对方抱怨」等归因指代",
                            "default": True,
                        },
                    },
                    "required": ["public_text"],
                },
            ),
            func=tool_audit_disclosure,
        ),
        LocalFunction(
            card=ToolCard(
                id="score_memory_decay",
                name="score_memory_decay",
                description="按半衰期衰减策略计算某条记忆的当前有效权重（用户确认的核心偏好受保底保护）。",
                input_params={
                    "type": "object",
                    "properties": {
                        "age_days": {"type": "number", "description": "记忆距今天数"},
                        "confirmed": {"type": "boolean", "description": "是否已获用户确认"},
                        "memory_kind": {
                            "type": "string",
                            "enum": ["preference", "pattern", "episodic", "shared_fact"],
                        },
                        "half_life_days": {"type": "number", "default": 45.0},
                    },
                    "required": ["age_days"],
                },
            ),
            func=tool_score_memory_decay,
        ),
    ]
