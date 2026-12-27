"""Reusable openJiuwen AgentRail & Dual-Domain Privacy Memory Guard (v1.3.0).

Provides production-grade privacy governance primitives aligned with `openJiuwen/agent-memory`:
1. Dual-Domain & 2A Layered Scope Isolation: strict separation between personal memory
   (`personal:<user_id>`) and mutually consented shared memory (`shared:<space_id>`).
   Personal companion-space memories (`is_companion=True`) are readable across all of the owner's
   spaces, two-person space chat memories stay locked to their own space, and cross-account
   reads remain 100% blocked.
2. Purpose-Scoped Consent & Bi-Temporal Superseding: only confirmed, non-revoked, non-superseded
   memories authorized for the active `purpose` may enter LLM context.
3. 4-Tier Discrete Importance Half-Life Decay (`DecayPolicy` / `IMPORTANCE_DECAY_PROFILES`):
   `identity/rule` (365d, floor 0.85), `preference/relation` (120d, floor 0.60),
   `knowledge/default` (45d, floor 0.25), and `transient` (14d, floor 0.15).
4. Atomic Cross-Track Forget Planner (`plan_forget_batch`) & Single-Turn Multi-Op Batch Planner
   (`plan_turn_batch`): targets matching personal `chat` and `inferred` memories atomically while
   blocking single-user deletion of `shared_fact` records, and plans up to 3 deduplicated memory
   operations per turn with single-item credential isolation.
5. Output Privacy & S3 Credential Firewall (`PrivacyFirewallRail`): step-1 sliding-window n-gram
   verbatim leakage detector with `allowed_texts` whitelist difference, symmetric conditional
   clause lookbehind attribution guard (stdlib `re`), UUID/metadata scrubber, and S3 credential
   guard (cloud keys, PEM/JWT/DB URI, Luhn bank cards, checksum-valid 18-digit CN ID cards).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import math
import re
from typing import Any, Iterable, Literal
import unicodedata

from openjiuwen.core.single_agent.rail import (
    AgentCallbackContext,
    AgentRail,
    ModelCallInputs,
)

PLUGIN_VERSION = "1.3.0"
MAX_TURN_MEMORY_OPS = 3
VALID_TURN_OPS = frozenset({"remember", "update", "forget"})
VALID_MEMORY_HORIZONS = frozenset({"long_term", "recent"})

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token",
    re.IGNORECASE,
)
# Direct private-source attribution phrases while avoiding false positives on neutral mentions
# ("对方提到...") and symmetric conditional clauses ("如果一方需要临时加班，可顺延",
# "若有一方希望调整时间") using fixed-width negative lookbehinds in stdlib `re`.
_ATTRIBUTION_VERBS = r"(?:提到|表示|认为|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
_ATTRIBUTION_RE = re.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|视角\s*[12一二]|第\s*[12一二]\s*份|甲方|乙方"
    rf"|另一方\s*{_ATTRIBUTION_VERBS}"
    r"|(?<![若当哪另])(?<!(?:如果|任何|只要|若有|当有|哪有|若 |当 |哪 ))"
    r"(?<!(?:如果有|任何有|只要有|如果 |任何 |只要 |若有 |当有 |若 有|当 有))"
    rf"(?<!(?:如果有 |如果 有))一方\s*{_ATTRIBUTION_VERBS}"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NORMALIZE_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")

# S3 strong credentials (zero false positives on ordinary numbers, dates, or ticket codes)
_S3_DIRECT_CREDENTIAL_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY-----"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"),
    re.compile(
        r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
        re.IGNORECASE,
    ),
)
_BANK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)")
_CN_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
)

_PRIVACY_VIOLATIONS = frozenset({
    "UUID_LEAK",
    "INTERNAL_METADATA_LEAK",
    "PRIVATE_ATTRIBUTION_LEAK",
    "VERBATIM_QUOTE_LEAK",
    "CREDENTIAL_LEAK",
})


@dataclass(frozen=True)
class ImportanceDecayProfile:
    half_life_days: float
    floor: float


IMPORTANCE_DECAY_PROFILES: dict[str, ImportanceDecayProfile] = {
    "identity": ImportanceDecayProfile(half_life_days=365.0, floor=0.85),
    "rule": ImportanceDecayProfile(half_life_days=365.0, floor=0.85),
    "preference": ImportanceDecayProfile(half_life_days=120.0, floor=0.60),
    "relation": ImportanceDecayProfile(half_life_days=120.0, floor=0.60),
    "knowledge": ImportanceDecayProfile(half_life_days=45.0, floor=0.25),
    "default": ImportanceDecayProfile(half_life_days=45.0, floor=0.25),
    "transient": ImportanceDecayProfile(half_life_days=14.0, floor=0.15),
}


def luhn_ok(raw: str) -> bool:
    """Verify a 16-19 digit bank card number using Luhn mod-10."""
    digits = raw.replace(" ", "").replace("-", "")
    if not 16 <= len(digits) <= 19 or any(ch not in "0123456789" for ch in digits):
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch) * (2 if idx % 2 else 1)
        total += val - 9 if val > 9 else val
    return total % 10 == 0


def cn_id_card_ok(raw: str) -> bool:
    """Validate an 18-digit Chinese resident ID card (calendar date + ISO 7064 MOD 11-2)."""
    if len(raw) != 18 or any(ch not in "0123456789" for ch in raw[:17]) or raw[-1] not in "0123456789Xx":
        return False
    try:
        year, month, day = int(raw[6:10]), int(raw[10:12]), int(raw[12:14])
        if not 1800 <= year <= 2099:
            return False
        date(year, month, day)
    except ValueError:
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    total = sum(int(ch) * w for ch, w in zip(raw[:17], weights))
    return "10X98765432"[total % 11] == raw[-1].upper()


def has_s3_credential(text: str) -> bool:
    """Detect S3 strong credentials without retaining matched secret text."""
    if not text:
        return False
    for pat in _S3_DIRECT_CREDENTIAL_RES:
        if pat.search(text):
            return True
    for match in _BANK_CARD_RE.finditer(text):
        if luhn_ok(match.group(0)):
            return True
    for match in _CN_ID_RE.finditer(text):
        if cn_id_card_ok(match.group(0)):
            return True
    return False


def normalize_for_leak_check(text: str) -> str:
    return _NORMALIZE_RE.sub("", unicodedata.normalize("NFKC", text)).casefold()


@dataclass(frozen=True)
class DecayPolicy:
    """4-tier importance-aware exponential half-life decay policy for memory scoring."""

    inferred_half_life_days: float = 45.0
    confirmed_preference_floor: float = 0.85
    min_retention_weight: float = 0.15

    def compute_weight(
        self,
        *,
        age_days: float,
        confirmed: bool = False,
        memory_kind: Literal["preference", "pattern", "episodic", "shared_fact"] = "pattern",
        importance_category: str | None = None,
    ) -> float:
        age = max(0.0, float(age_days))
        cat = (importance_category or "").strip().lower()
        if cat in IMPORTANCE_DECAY_PROFILES:
            profile = IMPORTANCE_DECAY_PROFILES[cat]
            raw = math.pow(0.5, age / max(1.0, profile.half_life_days))
            floor = profile.floor
            if confirmed and cat == "preference" and memory_kind == "preference":
                floor = max(floor, self.confirmed_preference_floor)
            return max(floor, min(1.0, raw))

        if confirmed and memory_kind == "preference":
            return max(self.confirmed_preference_floor, 1.0 - 0.0005 * age)
        half_life = max(1.0, self.inferred_half_life_days)
        raw = math.pow(0.5, age / half_life)
        return max(self.min_retention_weight, min(1.0, raw))


@dataclass(frozen=True)
class ScopedMemoryRecord:
    """Normalized memory entry subject to dual-domain/2A privacy, consent & bi-temporal checks."""

    memory_id: str
    content: str
    scope_type: Literal["personal", "shared"]
    owner_id: str
    space_id: str | None = None
    is_companion: bool = False
    memory_kind: Literal["preference", "pattern", "episodic", "shared_fact"] = "pattern"
    confirmed: bool = True
    revoked: bool = False
    superseded: bool = False
    importance_category: str | None = None
    track: Literal["chat", "inferred", "shared_fact", "preference"] = "chat"
    allowed_purposes: tuple[str, ...] = ("personal_chat",)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    event_at: datetime | None = None
    base_score: float = 1.0


@dataclass
class DualDomainFilterResult:
    allowed: list[dict[str, Any]]
    blocked_count: int
    blocked_reasons: dict[str, int] = field(default_factory=dict)


@dataclass
class ForgetBatchPlan:
    delete_ids: list[str]
    delete_by_track: dict[str, list[str]]
    blocked_shared_ids: list[str]
    blocked_cross_user_ids: list[str]
    blocked_other_space_ids: list[str] = field(default_factory=list)


@dataclass
class TurnBatchPlan:
    accepted: list[dict[str, Any]]
    rejected: list[dict[str, Any]] = field(default_factory=list)
    skipped_duplicates: list[dict[str, Any]] = field(default_factory=list)


def plan_forget_batch(
    records: Iterable[ScopedMemoryRecord],
    *,
    owner_id: str,
    query_terms: Iterable[str],
    active_space_id: str | None = None,
) -> ForgetBatchPlan:
    """Plan an atomic cross-track personal forget (chat + inferred) while blocking shared_fact."""
    terms = [normalize_for_leak_check(t) for t in query_terms if isinstance(t, str) and normalize_for_leak_check(t)]
    delete_ids: list[str] = []
    by_track: dict[str, list[str]] = {"chat": [], "inferred": [], "preference": []}
    blocked_shared: list[str] = []
    blocked_cross_user: list[str] = []
    blocked_other_space: list[str] = []

    for rec in records:
        if rec.revoked:
            continue
        norm_content = normalize_for_leak_check(rec.content)
        if terms and not any(t in norm_content for t in terms):
            continue
        if rec.scope_type == "shared" or rec.memory_kind == "shared_fact" or rec.track == "shared_fact":
            blocked_shared.append(rec.memory_id)
            continue
        if rec.owner_id != owner_id:
            blocked_cross_user.append(rec.memory_id)
            continue
        if (
            active_space_id is not None
            and rec.space_id
            and not rec.is_companion
            and rec.space_id != active_space_id
        ):
            blocked_other_space.append(rec.memory_id)
            continue
        delete_ids.append(rec.memory_id)
        by_track.setdefault(rec.track, []).append(rec.memory_id)

    return ForgetBatchPlan(
        delete_ids=delete_ids,
        delete_by_track={k: v for k, v in by_track.items() if v},
        blocked_shared_ids=blocked_shared,
        blocked_cross_user_ids=blocked_cross_user,
        blocked_other_space_ids=blocked_other_space,
    )


def plan_turn_batch(
    ops: Iterable[dict[str, Any]],
    max_ops: int = MAX_TURN_MEMORY_OPS,
    *,
    existing_records: Iterable[ScopedMemoryRecord] | None = None,
    owner_id: str | None = None,
    active_space_id: str | None = None,
) -> TurnBatchPlan:
    """Plan up to `max_ops` (default 3) atomic personal memory actions in a single turn.

    - Supports `remember`, `update`, and `forget`.
    - Deduplicates repeated target IDs and duplicate written contents within the turn.
    - Rejects S3 credentials / invalid entries per item without poisoning remaining valid ops.
    - When `existing_records` is provided, enforces ownership, shared_fact protection, and 2A
      companion-vs-relationship space boundaries.
    """
    cap = max(0, int(max_ops))
    existing_by_id: dict[str, ScopedMemoryRecord] = {
        rec.memory_id: rec for rec in (existing_records or ())
    }
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    skipped_duplicates: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    seen_contents: set[str] = set()

    for idx, raw in enumerate(ops):
        if not isinstance(raw, dict):
            rejected.append({"index": idx, "reason": "INVALID_OP"})
            continue

        op = str(raw.get("op") or "").strip().lower()
        if op not in VALID_TURN_OPS:
            rejected.append({"index": idx, "op": op, "reason": "UNSUPPORTED_OP"})
            continue

        if op == "forget":
            target_id = str(
                raw.get("target_id") or raw.get("target") or raw.get("memory_id") or ""
            ).strip()
            if not target_id:
                rejected.append({"index": idx, "op": op, "reason": "MISSING_TARGET_ID"})
                continue
            existing = existing_by_id.get(target_id)
            if existing is not None:
                if (
                    existing.scope_type == "shared"
                    or existing.memory_kind == "shared_fact"
                    or existing.track == "shared_fact"
                ):
                    rejected.append(
                        {"index": idx, "op": op, "target_id": target_id, "reason": "SHARED_FACT_PROTECTED"}
                    )
                    continue
                if owner_id is not None and existing.owner_id != owner_id:
                    rejected.append(
                        {
                            "index": idx,
                            "op": op,
                            "target_id": target_id,
                            "reason": "CROSS_USER_PERSONAL_ISOLATION",
                        }
                    )
                    continue
                if (
                    active_space_id is not None
                    and existing.space_id
                    and not existing.is_companion
                    and existing.space_id != active_space_id
                ):
                    rejected.append(
                        {"index": idx, "op": op, "target_id": target_id, "reason": "SPACE_MISMATCH"}
                    )
                    continue
            if target_id in seen_targets:
                skipped_duplicates.append(
                    {"index": idx, "op": op, "target_id": target_id, "reason": "DUPLICATE_TARGET"}
                )
                continue
            if len(accepted) >= cap:
                rejected.append(
                    {"index": idx, "op": op, "target_id": target_id, "reason": "MAX_OPS_EXCEEDED"}
                )
                continue
            seen_targets.add(target_id)
            accepted.append({"op": "forget", "target_id": target_id})
            continue

        # remember / update
        raw_content = raw.get("content")
        if not isinstance(raw_content, str):
            rejected.append({"index": idx, "op": op, "reason": "INVALID_CONTENT"})
            continue
        cleaned = re.sub(r"[ \t\r\n]+", " ", raw_content).strip()
        if not 2 <= len(cleaned) <= 200:
            rejected.append({"index": idx, "op": op, "reason": "INVALID_CONTENT_LENGTH"})
            continue
        if has_s3_credential(cleaned):
            rejected.append({"index": idx, "op": op, "reason": "CREDENTIAL_BLOCKED"})
            continue
        if _CONTROL_CHAR_RE.search(cleaned):
            rejected.append({"index": idx, "op": op, "reason": "CONTROL_CHARS"})
            continue
        if _UUID_RE.search(cleaned):
            rejected.append({"index": idx, "op": op, "reason": "UUID_LEAK"})
            continue
        if _INTERNAL_META_RE.search(cleaned):
            rejected.append({"index": idx, "op": op, "reason": "INTERNAL_METADATA_LEAK"})
            continue

        norm_horizon: str | None = None
        if raw.get("horizon") is not None:
            if op != "remember":
                rejected.append({"index": idx, "op": op, "reason": "HORIZON_NOT_SUPPORTED"})
                continue
            raw_horizon = raw.get("horizon")
            if not isinstance(raw_horizon, str) or raw_horizon.strip() not in VALID_MEMORY_HORIZONS:
                rejected.append({"index": idx, "op": op, "reason": "INVALID_HORIZON"})
                continue
            norm_horizon = raw_horizon.strip()

        target_id = ""
        if op == "update":
            target_id = str(
                raw.get("target_id") or raw.get("target") or raw.get("memory_id") or ""
            ).strip()
            if not target_id:
                rejected.append({"index": idx, "op": op, "reason": "MISSING_TARGET_ID"})
                continue
            existing = existing_by_id.get(target_id)
            if existing is not None:
                if (
                    existing.scope_type == "shared"
                    or existing.memory_kind == "shared_fact"
                    or existing.track == "shared_fact"
                ):
                    rejected.append(
                        {"index": idx, "op": op, "target_id": target_id, "reason": "SHARED_FACT_PROTECTED"}
                    )
                    continue
                if owner_id is not None and existing.owner_id != owner_id:
                    rejected.append(
                        {
                            "index": idx,
                            "op": op,
                            "target_id": target_id,
                            "reason": "CROSS_USER_PERSONAL_ISOLATION",
                        }
                    )
                    continue
                if (
                    existing.is_companion
                    and active_space_id is not None
                    and existing.space_id != active_space_id
                ):
                    rejected.append(
                        {
                            "index": idx,
                            "op": op,
                            "target_id": target_id,
                            "reason": "COMPANION_READ_ONLY_IN_OTHER_SPACE",
                        }
                    )
                    continue
                if (
                    active_space_id is not None
                    and existing.space_id
                    and not existing.is_companion
                    and existing.space_id != active_space_id
                ):
                    rejected.append(
                        {"index": idx, "op": op, "target_id": target_id, "reason": "SPACE_MISMATCH"}
                    )
                    continue
            if target_id in seen_targets:
                skipped_duplicates.append(
                    {"index": idx, "op": op, "target_id": target_id, "reason": "DUPLICATE_TARGET"}
                )
                continue

        content_key = unicodedata.normalize("NFKC", cleaned).strip().casefold()
        if content_key in seen_contents:
            skipped_duplicates.append(
                {
                    "index": idx,
                    "op": op,
                    **({"target_id": target_id} if target_id else {}),
                    "content": cleaned,
                    "reason": "DUPLICATE_CONTENT",
                }
            )
            continue

        if len(accepted) >= cap:
            rejected.append(
                {
                    "index": idx,
                    "op": op,
                    **({"target_id": target_id} if target_id else {}),
                    "content": cleaned,
                    "reason": "MAX_OPS_EXCEEDED",
                }
            )
            continue

        entry: dict[str, Any] = {"op": op, "content": cleaned}
        if op == "update":
            entry["target_id"] = target_id
            seen_targets.add(target_id)
        else:
            if norm_horizon is not None:
                entry["horizon"] = norm_horizon
            if raw.get("is_companion") is True:
                entry["is_companion"] = True
        seen_contents.add(content_key)
        accepted.append(entry)

    return TurnBatchPlan(
        accepted=accepted,
        rejected=rejected,
        skipped_duplicates=skipped_duplicates,
    )


class DualDomainMemoryGuard:
    """Enforces dual-domain isolation, purpose consent, bi-temporal superseding, and 4-tier decay."""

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
            if rec.superseded:
                _reject("SUPERSEDED")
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
                if rec.space_id and not rec.is_companion and rec.space_id != active_space_id:
                    _reject("SPACE_MISMATCH")
                    continue
            elif rec.scope_type == "shared":
                if not active_space_id or rec.space_id != active_space_id:
                    _reject("SPACE_MISMATCH")
                    continue
            if has_s3_credential(rec.content):
                _reject("CREDENTIAL_BLOCKED")
                continue

            anchor = rec.event_at or rec.created_at
            created = anchor if anchor.tzinfo is not None else anchor.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (ref_now - created).total_seconds() / 86400.0)
            decay_weight = self._decay.compute_weight(
                age_days=age_days,
                confirmed=rec.confirmed,
                memory_kind=rec.memory_kind,
                importance_category=rec.importance_category,
            )
            entry: dict[str, Any] = {
                "memory_id": rec.memory_id,
                "scope_type": rec.scope_type,
                "memory_kind": rec.memory_kind,
                "content": rec.content,
                "decay_weight": round(decay_weight, 4),
                "final_score": round(rec.base_score * decay_weight, 4),
            }
            if rec.is_companion:
                entry["is_companion"] = True
            if rec.importance_category:
                entry["importance_category"] = rec.importance_category
            kept.append(entry)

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
    allowed_texts: Iterable[str] = (),
    window_size: int = 10,
    block_attribution: bool = True,
    block_credentials: bool = True,
    max_length: int = 8000,
) -> PrivacyAuditResult:
    """Audit generated text against private source texts, S3 credentials, and internal identifiers."""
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
    if block_credentials and has_s3_credential(public_text):
        violations.append("CREDENTIAL_LEAK")
    if block_attribution and _ATTRIBUTION_RE.search(public_text):
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    norm_public = normalize_for_leak_check(public_text)
    if norm_public and window_size >= 4:
        norm_allowed = [
            norm
            for raw_allowed in allowed_texts
            if isinstance(raw_allowed, str) and (norm := normalize_for_leak_check(raw_allowed))
        ]
        for raw_source in private_sources:
            if not isinstance(raw_source, str):
                continue
            norm_src = normalize_for_leak_check(raw_source)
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

    return PrivacyAuditResult(
        passed=len(violations) == 0,
        violations=sorted(set(violations)),
        redacted_snippets=redacted,
    )


class PrivacyFirewallRail(AgentRail):
    """Reusable openJiuwen AgentRail enforcing zero-verbatim-disclosure & S3 credential boundaries."""

    priority = 95

    def __init__(
        self,
        *,
        private_sources: list[str] | None = None,
        allowed_texts: list[str] | None = None,
        block_attribution: bool = True,
        block_credentials: bool = True,
        window_size: int = 10,
        fallback_message: str = "为了保护各方隐私边界，我已拦截可能涉及未授权原文、敏感凭证或内部标识的片段，请调整表述后继续。",
        format_fallback_message: str = "这次回复内容过长或格式异常，请稍后重试，或告诉我你想先看哪一部分。",
    ) -> None:
        super().__init__()
        self._private_sources = list(private_sources or [])
        self._allowed_texts = list(allowed_texts or [])
        self._block_attribution = block_attribution
        self._block_credentials = block_credentials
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
            allowed_texts=self._allowed_texts,
            window_size=self._window_size,
            block_attribution=self._block_attribution,
            block_credentials=self._block_credentials,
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
