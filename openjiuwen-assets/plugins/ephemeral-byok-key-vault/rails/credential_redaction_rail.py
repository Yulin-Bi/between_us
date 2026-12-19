"""openJiuwen AgentRail that scrubs leaked API keys and Bearer tokens from traces/outputs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

try:
    from openjiuwen.core.single_agent.rail import AgentCallbackContext, AgentRail
except ImportError:  # pragma: no cover - allows standalone import without SDK
    AgentCallbackContext = Any  # type: ignore[misc, assignment]

    class AgentRail:  # type: ignore[no-redef]
        """Lightweight base fallback when openjiuwen is not installed."""


_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OPENAI_STYLE_KEY", re.compile(r"\bsk-[A-Za-z0-9_-]{16,256}\b")),
    ("BEARER_HEADER", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    (
        "INLINE_API_KEY",
        re.compile(r"(?i)\b(api[_-]?key|authorization)\s*[:=]\s*['\"]?[A-Za-z0-9._~+/=-]{12,}['\"]?"),
    ),
    ("EPHEMERAL_TICKET", re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9_-]{32,}\b")),
)


@dataclass(frozen=True)
class RedactionReport:
    clean_text: str
    redacted_count: int
    matched_rules: tuple[str, ...]


def redact_credentials(text: str) -> RedactionReport:
    """Scrub API keys, Bearer headers, and ephemeral tickets before logging or returning text."""
    current = text or ""
    total = 0
    rules: list[str] = []
    for name, pattern in _SECRET_PATTERNS:
        current, count = pattern.subn("[REDACTED_CREDENTIAL]", current)
        if count > 0:
            total += count
            rules.append(name)
    return RedactionReport(
        clean_text=current,
        redacted_count=total,
        matched_rules=tuple(rules),
    )


class CredentialRedactionRail(AgentRail):
    """openJiuwen AgentRail scrubbing accidental BYOK credential leaks from model outputs."""

    def __init__(self) -> None:
        super().__init__()
        self.total_redactions = 0

    async def after_model_call(self, ctx: AgentCallbackContext) -> None:
        inputs = getattr(ctx, "inputs", None)
        response = getattr(inputs, "response", None) if inputs is not None else None
        if response is None:
            return
        content = getattr(response, "content", None)
        if isinstance(content, str) and content:
            report = redact_credentials(content)
            if report.redacted_count:
                self.total_redactions += report.redacted_count
                setattr(response, "content", report.clean_text)
