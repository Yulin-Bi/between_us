"""openJiuwen AgentRail: Dual-Domain Privacy Firewall Rail.

Replaces and fixes the broken regex-only privacy filter in `supabase/functions/_shared/privacy-filter.ts`:
1. Fixes the production bug where `containsPrivateDisclosure` received an object instead of `list[str]`
   and silently returned `False` (disabling all verbatim-quote leakage checks!).
2. Removes the over-aggressive blanket rejection of digits (`\\d`) and Chinese quotation marks that
   false-positived legitimate proposals like "周末散步 30 分钟".
3. Implements proper n-gram / sliding-window verbatim leakage detection, internal metadata/UUID
   scrubbing, and private-source attribution guards as a reusable `openjiuwen` `AgentRail`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

from openjiuwen.core.single_agent.rail import (
    AgentCallbackContext,
    AgentRail,
    ModelCallInputs,
)

# Matches UUIDs and internal privacy governance field names that must never leak to user output.
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_INTERNAL_FIELDS = ("authorization_snapshot", "memory_snapshot", "source_revisions", "service_role", "p_token")
_INTERNAL_META_RE = re.compile("|".join(_INTERNAL_FIELDS), re.IGNORECASE)
# A chunk can end at any position in a UUID or an internal field name. Hold
# only that undecided suffix. The full patterns above reject complete matches.
_PARTIAL_IDENTIFIER = re.compile(
    r"(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{0,11}|"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){0,2}[0-9a-f]{0,4}|[0-9a-f]{1,8}|"
    + "|".join(field[:i] for field in _INTERNAL_FIELDS for i in range(1, len(field)))
    + r")\Z", re.IGNORECASE,
)
# Direct attribution phrases that reveal private raw inputs in third-party mediation outputs.
_ATTRIBUTION_RE = re.compile(
    r"(一方|对方|另一方|TA|他|她|甲方|乙方)\s*(原话|提到|表示|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|(?:一方|另一方|甲方|乙方)\s*(?:希望|期待|担心|在意|需要|要求|不愿)"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")


def split_stream_fragment(text: str) -> tuple[str, str]:
    """Return safe-to-emit text and a possible identifier prefix (at most 35 chars)."""
    match = _PARTIAL_IDENTIFIER.search(text, max(0, len(text) - 35))
    if not match:
        return text, ""
    return text[:match.start()], text[match.start():]


def normalize_for_leak_check(text: str) -> str:
    return _NORMALIZE_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()


@dataclass
class PrivacyAuditResult:
    passed: bool
    violations: list[str] = field(default_factory=list)
    redacted_snippets: list[str] = field(default_factory=list)


def audit_private_disclosure(
    public_text: str,
    private_sources: Iterable[str],
    *,
    window_size: int = 10,
    block_attribution: bool = True,
    max_length: int = 8000,
) -> PrivacyAuditResult:
    """Audit generated text against private source texts and internal governance identifiers."""
    violations: list[str] = []
    redacted: list[str] = []

    if not public_text or not public_text.strip():
        return PrivacyAuditResult(passed=False, violations=["EMPTY_OUTPUT"])
    if len(public_text) > max_length:
        violations.append("OUTPUT_TOO_LONG")
    if _CONTROL_CHAR_RE.search(public_text):
        violations.append("CONTROL_CHARS")
    if _UUID_RE.search(public_text):
        violations.append("UUID_LEAK")
    if _INTERNAL_META_RE.search(public_text):
        violations.append("INTERNAL_METADATA_LEAK")
    if block_attribution and _ATTRIBUTION_RE.search(public_text):
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    norm_public = normalize_for_leak_check(public_text)
    if norm_public and window_size >= 4:
        for raw_source in private_sources:
            if not isinstance(raw_source, str):
                continue
            norm_src = normalize_for_leak_check(raw_source)
            if len(norm_src) < window_size:
                if len(norm_src) >= 6 and norm_src in norm_public:
                    violations.append("VERBATIM_QUOTE_LEAK")
                    redacted.append(norm_src)
                    break
                continue
            # Check every starting position, including an exact match at odd offsets.
            found = False
            for idx in range(len(norm_src) - window_size + 1):
                gram = norm_src[idx : idx + window_size]
                if gram in norm_public:
                    violations.append("VERBATIM_QUOTE_LEAK")
                    redacted.append(gram)
                    found = True
                    break
            if found:
                break

    return PrivacyAuditResult(
        passed=len(violations) == 0,
        violations=sorted(set(violations)),
        redacted_snippets=redacted,
    )


class PrivacyFirewallRail(AgentRail):
    """Reusable openJiuwen AgentRail enforcing dual-domain privacy boundaries on model output."""

    priority = 95

    def __init__(
        self,
        *,
        private_sources: list[str] | None = None,
        block_attribution: bool = False,
        fallback_message: str = "为了保护双方隐私边界，我已拦截可能涉及未授权原文或内部标识的片段，请换一种方式继续。",
    ) -> None:
        super().__init__()
        self._private_sources = list(private_sources or [])
        self._block_attribution = block_attribution
        self._fallback_message = fallback_message
        self.last_audit: PrivacyAuditResult | None = None

    async def after_model_call(self, ctx: AgentCallbackContext) -> None:
        if not isinstance(ctx.inputs, ModelCallInputs) or ctx.inputs.response is None:
            return
        content = getattr(ctx.inputs.response, "content", "") or ""
        # Empty tool calls are intermediate. For empty no-tool responses the SDK
        # must be allowed to retry and return its error frame on exhaustion.
        if not content.strip():
            return

        result = audit_private_disclosure(
            content,
            self._private_sources,
            block_attribution=self._block_attribution,
        )
        self.last_audit = result
        ctx.extra["privacy_audit"] = {
            "passed": result.passed,
            "violations": result.violations,
        }
        if not result.passed:
            ctx.request_force_finish(
                {
                    "output": self._fallback_message,
                    "result_type": "answer",
                    "privacy_blocked": True,
                    "violations": result.violations,
                }
            )
