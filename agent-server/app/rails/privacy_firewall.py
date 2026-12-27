"""openJiuwen AgentRail: Dual-Domain Privacy Firewall Rail.

Enforces n-gram verbatim leakage detection against private source texts, internal
metadata/UUID scrubbing, control-char/length hygiene, and third-party private attribution
guards as a reusable `openjiuwen` `AgentRail`.
"""

from __future__ import annotations

import time
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

import regex
from openjiuwen.core.single_agent.rail import (
    AgentCallbackContext,
    AgentRail,
    ModelCallInputs,
)

from app.rails.credential_guard import DEFAULT_TIMEOUT_MS, scan_credentials

# Matches UUIDs and internal privacy governance field names that must never leak to user output.
_UUID_RE = regex.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", regex.IGNORECASE
)
_INTERNAL_FIELDS = ("authorization_snapshot", "memory_snapshot", "source_revisions", "service_role", "p_token")
_INTERNAL_META_RE = regex.compile("|".join(_INTERNAL_FIELDS), regex.IGNORECASE)
_PARTIAL_IDENTIFIER = regex.compile(
    r"(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{0,11}|"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){0,2}[0-9a-f]{0,4}|[0-9a-f]{1,8}|"
    + "|".join(field[:i] for field in _INTERNAL_FIELDS for i in range(1, len(field)))
    + r")\Z", regex.IGNORECASE,
)
# Direct private-source attribution phrases in third-party mediation outputs.
# Avoid matching ordinary neutral phrases like "对方提到" or symmetric conditional rules
# like "如果一方需要临时加班可顺延" / "若有一方希望调整时间".
_ATTRIBUTION_VERBS = r"(?:提到|表示|认为|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
_ATTRIBUTION_RE = regex.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|第\s*[12一二]\s*份|甲方|乙方"
    rf"|另一方\s*{_ATTRIBUTION_VERBS}"
    rf"|(?<!(?:若|如果|当|任何|哪)\s?(?:有\s?)?)(?<!另)一方\s*{_ATTRIBUTION_VERBS}"
)
_CONTROL_CHAR_RE = regex.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NORMALIZE_RE = regex.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_PRIVACY_VIOLATIONS = frozenset({
    "UUID_LEAK",
    "INTERNAL_METADATA_LEAK",
    "PRIVATE_ATTRIBUTION_LEAK",
    "VERBATIM_QUOTE_LEAK",
    "CREDENTIAL_LEAK",
    "PRIVACY_SCAN_TIMEOUT",
})


def _bounded_search(pattern: regex.Pattern[str], text: str, deadline: float) -> regex.Match[str] | None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Privacy regex deadline exceeded")
    return pattern.search(text, timeout=remaining)


def split_stream_fragment(text: str) -> tuple[str, str]:
    """Return safe-to-emit text and a possible identifier prefix (at most 35 chars)."""
    try:
        match = _PARTIAL_IDENTIFIER.search(text, max(0, len(text) - 35), timeout=0.05)
    except TimeoutError:
        return "", text[max(0, len(text) - 35):]
    if not match:
        return text, ""
    return text[:match.start()], text[match.start():]


def normalize_for_leak_check(text: str, *, deadline: float | None = None) -> str:
    nfkc = unicodedata.normalize("NFKC", text)
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Privacy regex deadline exceeded")
        return _NORMALIZE_RE.sub("", nfkc, timeout=remaining).casefold()
    return _NORMALIZE_RE.sub("", nfkc, timeout=DEFAULT_TIMEOUT_MS / 1000.0).casefold()


@dataclass
class PrivacyAuditResult:
    passed: bool
    violations: list[str] = field(default_factory=list)
    redacted_snippets: list[str] = field(default_factory=list)


def audit_private_disclosure(
    public_text: str,
    private_sources: Iterable[str],
    *,
    allowed_texts: Iterable[str] = (),
    window_size: int = 10,
    block_attribution: bool = True,
    max_length: int = 8000,
    regex_timeout_ms: float = DEFAULT_TIMEOUT_MS,
) -> PrivacyAuditResult:
    """Audit generated text against private source texts, S3 credentials, and internal identifiers."""
    violations: list[str] = []
    redacted: list[str] = []

    if not public_text or not public_text.strip():
        return PrivacyAuditResult(passed=False, violations=["EMPTY_OUTPUT"])
    if len(public_text) > max_length:
        violations.append("OUTPUT_TOO_LONG")

    if regex_timeout_ms <= 0:
        violations.append("PRIVACY_SCAN_TIMEOUT")
        return PrivacyAuditResult(passed=False, violations=sorted(set(violations)), redacted_snippets=redacted)

    deadline = time.monotonic() + (float(regex_timeout_ms) / 1000.0)
    try:
        if _bounded_search(_CONTROL_CHAR_RE, public_text, deadline):
            violations.append("CONTROL_CHARS")
        if _bounded_search(_UUID_RE, public_text, deadline):
            violations.append("UUID_LEAK")
        if _bounded_search(_INTERNAL_META_RE, public_text, deadline):
            violations.append("INTERNAL_METADATA_LEAK")
        if block_attribution and _bounded_search(_ATTRIBUTION_RE, public_text, deadline):
            violations.append("PRIVATE_ATTRIBUTION_LEAK")

        remaining_ms = max(0.0, (deadline - time.monotonic()) * 1000.0)
        cred_scan = scan_credentials(public_text, timeout_ms=remaining_ms)
        if cred_scan.has_credential:
            violations.append("CREDENTIAL_LEAK")
            if cred_scan.fail_closed and cred_scan.reason == "timeout":
                violations.append("PRIVACY_SCAN_TIMEOUT")

        norm_public = normalize_for_leak_check(public_text, deadline=deadline)
        if norm_public and window_size >= 4:
            norm_allowed = [
                norm
                for raw_allowed in allowed_texts
                if isinstance(raw_allowed, str)
                and (norm := normalize_for_leak_check(raw_allowed, deadline=deadline))
            ]
            for raw_source in private_sources:
                if not isinstance(raw_source, str):
                    continue
                norm_src = normalize_for_leak_check(raw_source, deadline=deadline)
                if len(norm_src) < window_size:
                    if (
                        len(norm_src) >= 6
                        and norm_src in norm_public
                        and not any(norm_src in allowed for allowed in norm_allowed)
                    ):
                        violations.append("VERBATIM_QUOTE_LEAK")
                        redacted.append(norm_src)
                        break
                    continue
                found = False
                for idx in range(len(norm_src) - window_size + 1):
                    gram = norm_src[idx : idx + window_size]
                    if gram in norm_public and not any(gram in allowed for allowed in norm_allowed):
                        violations.append("VERBATIM_QUOTE_LEAK")
                        redacted.append(gram)
                        found = True
                        break
                if found:
                    break
    except TimeoutError:
        violations.append("PRIVACY_SCAN_TIMEOUT")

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
        format_fallback_message: str = "这次回复内容过长或格式异常，请稍后重试，或告诉我你想先看哪一部分。",
    ) -> None:
        super().__init__()
        self._private_sources = list(private_sources or [])
        self._block_attribution = block_attribution
        self._fallback_message = fallback_message
        self._format_fallback_message = format_fallback_message
        self.last_audit: PrivacyAuditResult | None = None

    def fallback_for(self, violations: list[str]) -> str:
        if any(v in _PRIVACY_VIOLATIONS for v in violations):
            return self._fallback_message
        return self._format_fallback_message

    async def after_model_call(self, ctx: AgentCallbackContext) -> None:
        if not isinstance(ctx.inputs, ModelCallInputs) or ctx.inputs.response is None:
            return
        content = getattr(ctx.inputs.response, "content", "") or ""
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
            is_privacy = any(v in _PRIVACY_VIOLATIONS for v in result.violations)
            ctx.request_force_finish(
                {
                    "output": self.fallback_for(result.violations),
                    "result_type": "answer",
                    "privacy_blocked": is_privacy,
                    "violations": result.violations,
                }
            )
