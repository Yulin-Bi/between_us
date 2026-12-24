"""Reusable openJiuwen AgentRail & Dual-Domain Privacy Memory Guard.

Solves a real gap in multi-party AI agent applications (couples, family, healthcare,
HR-employee, teacher-student, legal-client):
1. Dual-Domain Scope Isolation: enforces strict separation between private personal
   memory (`personal:<user_id>`) and mutually consented shared memory (`shared:<space_id>`).
2. Purpose-Scoped Consent Enforcement: only memories whose consent snapshot explicitly
   authorizes the active scenario/purpose may enter LLM context.
3. Time-Decay & Provenance Scoring: applies configurable half-life exponential decay to
   inferred patterns while preserving user-confirmed core preferences, and drops any
   entry whose underlying source has been revoked or forgotten.
4. Output Privacy Firewall (`PrivacyFirewallRail`): sliding-window n-gram verbatim
   leakage detector + private-attribution blocker + UUID/internal-metadata scrubber
   that never false-positives normal numbers or constructive proposals.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Literal

from openjiuwen.core.single_agent.rail import (
    AgentCallbackContext,
    AgentRail,
    ModelCallInputs,
)

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
_ATTRIBUTION_RE = re.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|(?:一方|另一方|甲方|乙方)\s*(?:提到|表示|希望|期待|担心|在意|需要|要求|不愿)"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_PRIVACY_VIOLATIONS = frozenset({
    "UUID_LEAK",
    "INTERNAL_METADATA_LEAK",
    "PRIVATE_ATTRIBUTION_LEAK",
    "VERBATIM_QUOTE_LEAK",
})


def normalize_for_leak_check(text: str) -> str:
    return _NORMALIZE_RE.sub("", text).lower()


@dataclass(frozen=True)
class DecayPolicy:
    """Exponential half-life decay policy for memory relevance scoring."""

    inferred_half_life_days: float = 45.0
    confirmed_preference_floor: float = 0.85
    min_retention_weight: float = 0.15

    def compute_weight(
        self,
        *,
        age_days: float,
        confirmed: bool = False,
        memory_kind: Literal["preference", "pattern", "episodic", "shared_fact"] = "pattern",
    ) -> float:
        age = max(0.0, float(age_days))
        if confirmed and memory_kind == "preference":
            return max(self.confirmed_preference_floor, 1.0 - 0.0005 * age)
        half_life = max(1.0, self.inferred_half_life_days)
        raw = math.pow(0.5, age / half_life)
        return max(self.min_retention_weight, min(1.0, raw))


@dataclass(frozen=True)
class ScopedMemoryRecord:
    """Normalized memory entry subject to dual-domain privacy & consent checks."""

    memory_id: str
    content: str
    scope_type: Literal["personal", "shared"]
    owner_id: str
    space_id: str | None = None
    memory_kind: Literal["preference", "pattern", "episodic", "shared_fact"] = "pattern"
    confirmed: bool = True
    revoked: bool = False
    allowed_purposes: tuple[str, ...] = ("personal_chat",)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    base_score: float = 1.0


@dataclass
class DualDomainFilterResult:
    allowed: list[dict[str, Any]]
    blocked_count: int
    blocked_reasons: dict[str, int] = field(default_factory=dict)


class DualDomainMemoryGuard:
    """Enforces dual-domain isolation, purpose consent, revocation, and time decay."""

    def __init__(self, decay_policy: DecayPolicy | None = None) -> None:
        self._decay = decay_policy or DecayPolicy()

    def filter_for_context(
        self,
        records: Iterable[ScopedMemoryRecord],
        *,
        viewer_id: str,
        purpose: str,
        active_space_id: str | None = None,
        allow_unconfirmed: bool = False,
        now: datetime | None = None,
        top_k: int = 8,
    ) -> DualDomainFilterResult:
        ref_now = now or datetime.now(timezone.utc)
        kept: list[dict[str, Any]] = []
        blocked_reasons: dict[str, int] = {}

        def _reject(reason: str) -> None:
            blocked_reasons[reason] = blocked_reasons.get(reason, 0) + 1

        for rec in records:
            if rec.revoked:
                _reject("REVOKED")
                continue
            if not allow_unconfirmed and not rec.confirmed:
                _reject("UNCONFIRMED")
                continue
            if purpose not in rec.allowed_purposes:
                _reject("PURPOSE_NOT_AUTHORIZED")
                continue
            if rec.scope_type == "personal":
                if rec.owner_id != viewer_id:
                    _reject("CROSS_USER_PERSONAL_ISOLATION")
                    continue
            elif rec.scope_type == "shared":
                if not active_space_id or rec.space_id != active_space_id:
                    _reject("SPACE_MISMATCH")
                    continue

            created = (
                rec.created_at
                if rec.created_at.tzinfo is not None
                else rec.created_at.replace(tzinfo=timezone.utc)
            )
            age_days = max(0.0, (ref_now - created).total_seconds() / 86400.0)
            decay_weight = self._decay.compute_weight(
                age_days=age_days,
                confirmed=rec.confirmed,
                memory_kind=rec.memory_kind,
            )
            kept.append(
                {
                    "memory_id": rec.memory_id,
                    "scope_type": rec.scope_type,
                    "memory_kind": rec.memory_kind,
                    "content": rec.content,
                    "decay_weight": round(decay_weight, 4),
                    "final_score": round(rec.base_score * decay_weight, 4),
                }
            )

        kept.sort(key=lambda item: item["final_score"], reverse=True)
        return DualDomainFilterResult(
            allowed=kept[:top_k],
            blocked_count=sum(blocked_reasons.values()),
            blocked_reasons=blocked_reasons,
        )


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
    """Audit generated text against private source texts and internal identifiers."""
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
    """Reusable openJiuwen AgentRail enforcing zero-verbatim-disclosure privacy boundaries."""

    priority = 95

    def __init__(
        self,
        *,
        private_sources: list[str] | None = None,
        block_attribution: bool = True,
        window_size: int = 10,
        fallback_message: str = "为了保护各方隐私边界，我已拦截可能涉及未授权原文或内部标识的片段，请调整表述后继续。",
        format_fallback_message: str = "这次回复内容过长或格式异常，请稍后重试，或告诉我你想先看哪一部分。",
    ) -> None:
        super().__init__()
        self._private_sources = list(private_sources or [])
        self._block_attribution = block_attribution
        self._window_size = window_size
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
            window_size=self._window_size,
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
