"""Bayesian-utility ACE playbook priority merger, rule lifecycle & privacy firewall for care_strategist (v1.2.0).

Features:
- Bayesian prior-smoothed utility (`k=2.0`), 30-day freshness decay, and 7-day exploration quota.
- Workspace-isolated single-rule removal (`delete_rule(workspace_id, rule_id)`).
- Optional owner-scoped `personal_style_guidance` sanitized pass-through.
- Output privacy firewall (`audit_care_output` / `audit_care_tone`) blocking verbatim private
  quotes, direct cross-party attribution, internal metadata, and raw UUID leakage.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
import math
import re
from statistics import median
import time
from typing import Any, Literal
import unicodedata

TOOL_VERSION = "1.2.0"

RuleSection = Literal["tone", "timing", "action_strategy", "avoidance", "privacy"]

SMOOTHING_K = 2.0
DEFAULT_BASELINE = 0.5
FRESHNESS_HALF_LIFE_DAYS = 30.0
ISOLATION_PERIOD_DAYS = 7.0
EXPLORATION_THRESHOLD = 5

_PREACHING_PATTERNS = (
    r"你应该",
    r"你必须",
    r"务必立即",
    r"根据你的情绪日志",
    r"检测到你近期",
    r"(一方|对方|另一方|TA)\s*(抱怨|私下说|吐槽|觉得你)",
)
_PREACHING_RE = re.compile("|".join(_PREACHING_PATTERNS))
_PREACHING_ONLY_RE = re.compile(r"你应该|你必须|务必立即")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token|"
    r"target_id|targetId|owner_id|workspace_id|utility_meta|personal_style_playbooks",
    re.IGNORECASE,
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")
_NORM_STRIP_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_DIRECT_ATTRIBUTION_RE = re.compile(
    r"(?:一方|对方|另一方|TA|他|她|甲方|乙方)\s*(?:原话|私下说|抱怨|悄悄说|吐槽|写道|觉得你|说你)"
    r"|根据你的情绪日志|检测到你近期"
    r"|视角\s*[12一二]|第\s*[12一二]\s*份|甲方|乙方"
    r"|另一方\s*(?:提到|表示|认为|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
)
_ONE_SIDE_VERB_RE = re.compile(
    r"一方\s*(?:提到|表示|认为|希望|想|坚持|拒绝|期待|担心|在意|需要|要求|不愿|不想)"
)
_SYMMETRIC_PREFIX_RE = re.compile(r"(?:(?:若|如果|当|任何|哪)\s?(?:有\s?)?|另)\Z")


def _normalize_for_leak_check(text: str) -> str:
    return _NORM_STRIP_RE.sub("", unicodedata.normalize("NFKC", text or "")).casefold()


def _detect_private_attribution(text: str) -> str | None:
    """Detect direct third-party private attribution while allowing symmetric conditional rules."""
    direct = _DIRECT_ATTRIBUTION_RE.search(text)
    if direct:
        return direct.group(0)
    for match in _ONE_SIDE_VERB_RE.finditer(text):
        prefix = text[max(0, match.start() - 6) : match.start()]
        if _SYMMETRIC_PREFIX_RE.search(prefix):
            continue
        return match.group(0)
    return None


def _detect_verbatim_quote(
    public_text: str,
    private_sources: Sequence[str],
    *,
    allowed_texts: Sequence[str] = (),
    window_size: int = 10,
) -> list[str]:
    """Return leaked verbatim snippets from `private_sources` minus `allowed_texts`."""
    norm_public = _normalize_for_leak_check(public_text)
    if not norm_public or not private_sources or window_size < 4:
        return []
    norm_allowed = [
        norm
        for raw in allowed_texts
        if isinstance(raw, str) and (norm := _normalize_for_leak_check(raw))
    ]
    leaked: list[str] = []
    for raw_source in private_sources:
        if not isinstance(raw_source, str):
            continue
        norm_src = _normalize_for_leak_check(raw_source)
        if len(norm_src) < window_size:
            if (
                len(norm_src) >= 6
                and norm_src in norm_public
                and not any(norm_src in allowed for allowed in norm_allowed)
            ):
                leaked.append(norm_src)
                break
            continue
        found = False
        for idx in range(len(norm_src) - window_size + 1):
            gram = norm_src[idx : idx + window_size]
            if gram in norm_public and not any(gram in allowed for allowed in norm_allowed):
                leaked.append(gram)
                found = True
                break
        if found:
            break
    return leaked


def sanitize_personal_style_guidance(
    guidance: Sequence[str] | None,
    *,
    max_rules: int = 4,
    max_chars: int = 80,
) -> tuple[str, ...]:
    """Sanitize optional owner-scoped personal style guidance strings before pass-through."""
    limit = max(0, int(max_rules))
    if not guidance or limit == 0:
        return ()
    selected: list[str] = []
    seen: set[str] = set()
    for raw in guidance:
        if not isinstance(raw, str):
            continue
        line = _WS_RE.sub(" ", _CONTROL_CHAR_RE.sub("", raw)).strip()
        if not line:
            continue
        if _UUID_RE.search(line) or _INTERNAL_META_RE.search(line) or _detect_private_attribution(line):
            continue
        if len(line) > max_chars:
            line = line[: max(1, max_chars - 1)].rstrip() + "…"
        if line not in seen:
            seen.add(line)
            selected.append(line)
            if len(selected) >= limit:
                break
    return tuple(selected)


def bayesian_validity(
    pos: float,
    neg: float,
    *,
    baseline: float = DEFAULT_BASELINE,
    k: float = SMOOTHING_K,
) -> float:
    """Bayesian prior-smoothed validity `(pos + k * baseline) / (pos + neg + k)`."""
    safe_pos = max(0.0, float(pos))
    safe_neg = max(0.0, float(neg))
    safe_base = min(1.0, max(0.0, float(baseline)))
    return min(1.0, max(0.0, (safe_pos + k * safe_base) / (safe_pos + safe_neg + k)))


def freshness_decay_ts(
    updated_ts: float,
    *,
    now_ts: float | None = None,
    half_life_days: float = FRESHNESS_HALF_LIFE_DAYS,
) -> float:
    """30-day exponential freshness decay `2^(-days / half_life_days)`."""
    if updated_ts <= 0.0:
        return 1.0
    ref = time.time() if now_ts is None else float(now_ts)
    days = max(0.0, (ref - float(updated_ts)) / 86400.0)
    return float(math.pow(0.5, days / max(1e-3, float(half_life_days))))


@dataclass(frozen=True)
class PlaybookRule:
    id: str
    section: RuleSection
    content: str
    helpful: float = 1.0
    harmful: float = 0.0
    neutral: int = 0
    covered: int = 0
    created_ts: float = 0.0
    updated_ts: float = 0.0

    def utility_score(self, *, baseline: float = DEFAULT_BASELINE, now_ts: float | None = None) -> float:
        validity = bayesian_validity(self.helpful, self.harmful, baseline=baseline, k=SMOOTHING_K)
        freshness = freshness_decay_ts(self.updated_ts, now_ts=now_ts, half_life_days=FRESHNESS_HALF_LIFE_DAYS)
        return 0.7 * validity + 0.3 * freshness

    @property
    def score(self) -> float:
        return round(self.utility_score(), 4)


@dataclass(frozen=True)
class StrategyContext:
    active_rules: tuple[PlaybookRule, ...]
    avoidance_rules: tuple[PlaybookRule, ...]
    suppressed_rule_ids: tuple[str, ...]
    precedence_note: str
    personal_style_guidance: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class ToneAuditResult:
    passed: bool
    violations: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class PrivacyFirewallResult:
    passed: bool
    violations: tuple[str, ...] = field(default_factory=tuple)
    redacted_snippets: tuple[str, ...] = field(default_factory=tuple)


class StrategyPlaybookStore:
    """Workspace-isolated ACE playbook registry with single-rule deletion."""

    def __init__(self) -> None:
        self._workspaces: dict[str, dict[str, PlaybookRule]] = {}

    @staticmethod
    def _validate_identifier(value: str, label: str) -> str:
        if not isinstance(value, str):
            raise ValueError(f"INVALID_{label.upper()}")
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64 or _CONTROL_CHAR_RE.search(cleaned):
            raise ValueError(f"INVALID_{label.upper()}")
        return cleaned

    def upsert_rule(self, workspace_id: str, rule: PlaybookRule) -> PlaybookRule:
        ws = self._validate_identifier(workspace_id, "workspace_id")
        rid = self._validate_identifier(rule.id, "rule_id")
        bucket = self._workspaces.setdefault(ws, {})
        bucket[rid] = rule
        return rule

    def list_rules(self, workspace_id: str) -> list[PlaybookRule]:
        ws = self._validate_identifier(workspace_id, "workspace_id")
        return list(self._workspaces.get(ws, {}).values())

    def delete_rule(self, workspace_id: str, rule_id: str) -> bool:
        """Delete one rule strictly inside `workspace_id`. Returns True if removed."""
        ws = self._validate_identifier(workspace_id, "workspace_id")
        rid = self._validate_identifier(rule_id, "rule_id")
        bucket = self._workspaces.get(ws)
        if not bucket or rid not in bucket:
            return False
        del bucket[rid]
        return True

    def build_strategy_context(
        self,
        workspace_id: str,
        *,
        limit: int = 8,
        demotion_gap: float = 3.0,
        now_ts: float | None = None,
        exploration_quota: int = 1,
        isolation_days: float = ISOLATION_PERIOD_DAYS,
        personal_style_guidance: Sequence[str] | None = None,
    ) -> StrategyContext:
        return merge_playbook_with_priority(
            self.list_rules(workspace_id),
            limit=limit,
            demotion_gap=demotion_gap,
            now_ts=now_ts,
            exploration_quota=exploration_quota,
            isolation_days=isolation_days,
            personal_style_guidance=personal_style_guidance,
        )

    def clear(self) -> None:
        self._workspaces.clear()


_DEFAULT_PLAYBOOK_STORE = StrategyPlaybookStore()


def upsert_rule(
    workspace_id: str,
    rule: PlaybookRule,
    *,
    store: StrategyPlaybookStore | None = None,
) -> PlaybookRule:
    """Register or update one rule inside `workspace_id`."""
    return (store or _DEFAULT_PLAYBOOK_STORE).upsert_rule(workspace_id, rule)


def list_rules(
    workspace_id: str,
    *,
    store: StrategyPlaybookStore | None = None,
) -> list[PlaybookRule]:
    """List all active playbook rules scoped strictly to `workspace_id`."""
    return (store or _DEFAULT_PLAYBOOK_STORE).list_rules(workspace_id)


def delete_rule(
    workspace_id: str,
    rule_id: str,
    *,
    store: StrategyPlaybookStore | None = None,
) -> bool:
    """Remove a single ACE playbook rule scoped strictly to `workspace_id`."""
    return (store or _DEFAULT_PLAYBOOK_STORE).delete_rule(workspace_id, rule_id)


def reset_default_store() -> None:
    """Reset the module-level default playbook store (primarily for isolated tests)."""
    _DEFAULT_PLAYBOOK_STORE.clear()


def merge_playbook_with_priority(
    rules: list[PlaybookRule],
    *,
    limit: int = 8,
    demotion_gap: float = 3.0,
    now_ts: float | None = None,
    exploration_quota: int = 1,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
    personal_style_guidance: Sequence[str] | None = None,
) -> StrategyContext:
    """Rank ACE rules by Bayesian utility + freshness decay, surfacing evolved avoidance/timing rules."""
    kept: list[PlaybookRule] = []
    suppressed: list[str] = []
    for rule in rules:
        if (rule.harmful - rule.helpful) >= demotion_gap:
            suppressed.append(rule.id)
        else:
            kept.append(rule)

    by_sec: dict[str, list[float]] = {}
    for r in kept:
        by_sec.setdefault(r.section, []).append(bayesian_validity(r.helpful, r.harmful))
    baselines = {sec: float(median(vals)) for sec, vals in by_sec.items() if vals}

    section_boost = {"privacy": 4.0, "avoidance": 3.0, "timing": 2.0, "action_strategy": 1.0, "tone": 0.5}
    kept.sort(
        key=lambda r: (
            r.id.startswith("ace_"),
            section_boost.get(r.section, 0.0)
            + r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now_ts=now_ts),
            r.updated_ts,
        ),
        reverse=True,
    )

    # Apply 7-day isolation protection with bounded exploration quota when timestamps are provided
    ref = now_ts
    if ref is not None and exploration_quota >= 0:
        isolated = [
            (not r.id.startswith("seed_"))
            and r.created_ts > 0.0
            and max(0.0, (ref - r.created_ts) / 86400.0) < isolation_days
            for r in kept
        ]
        chosen_idx: list[int] = []
        chosen_set: set[int] = set()
        for idx, is_iso in enumerate(isolated):
            if len(chosen_idx) >= min(exploration_quota, limit):
                break
            if is_iso:
                chosen_idx.append(idx)
                chosen_set.add(idx)
        for idx, is_iso in enumerate(isolated):
            if len(chosen_idx) >= limit:
                break
            if idx in chosen_set or is_iso:
                continue
            chosen_idx.append(idx)
            chosen_set.add(idx)
        chosen_idx.sort()
        selected = tuple(kept[idx] for idx in chosen_idx)
    else:
        selected = tuple(kept[:limit])

    avoidance = tuple(r for r in selected if r.section == "avoidance")
    sanitized_style = sanitize_personal_style_guidance(personal_style_guidance)
    return StrategyContext(
        active_rules=selected,
        avoidance_rules=avoidance,
        suppressed_rule_ids=tuple(suppressed),
        precedence_note=(
            "Evolved ACE avoidance/timing rules strictly override older shared memories."
            if avoidance
            else "Apply active playbook rules in Bayesian utility order."
        ),
        personal_style_guidance=sanitized_style,
    )


def audit_care_output(
    text: str,
    *,
    private_sources: Sequence[str] = (),
    allowed_texts: Sequence[str] = (),
    avoidance_keywords: Sequence[str] | None = None,
    window_size: int = 10,
    block_attribution: bool = True,
    max_length: int = 4000,
) -> PrivacyFirewallResult:
    """Output privacy firewall guarding against verbatim quotes, attribution, UUIDs, and preaching."""
    violations: list[str] = []
    redacted: list[str] = []
    raw = text or ""
    body = raw.strip()
    if not body:
        return PrivacyFirewallResult(passed=False, violations=("EMPTY_OUTPUT",))
    if len(body) < 8:
        violations.append("TOO_SHORT")
    if len(raw) > max_length:
        violations.append("OUTPUT_TOO_LONG")
    if _CONTROL_CHAR_RE.search(raw):
        violations.append("CONTROL_CHARS")
    if _UUID_RE.search(raw):
        violations.append("UUID_LEAK")
    if _INTERNAL_META_RE.search(raw):
        violations.append("INTERNAL_METADATA_LEAK")

    for match in _PREACHING_ONLY_RE.finditer(body):
        violations.append(f"PREACHING_TONE:{match.group(0)}")
    if block_attribution and _detect_private_attribution(body) is not None:
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    leaked_quotes = _detect_verbatim_quote(
        body,
        private_sources,
        allowed_texts=allowed_texts,
        window_size=window_size,
    )
    if leaked_quotes:
        violations.append("VERBATIM_QUOTE_LEAK")
        redacted.extend(leaked_quotes)

    for kw in avoidance_keywords or ():
        term = str(kw or "").strip()
        if term and term in body:
            violations.append(f"AVOIDANCE_RULE_VIOLATED:{term}")

    dedup_violations = tuple(dict.fromkeys(violations))
    return PrivacyFirewallResult(
        passed=not dedup_violations,
        violations=dedup_violations,
        redacted_snippets=tuple(redacted),
    )


def audit_care_tone(
    text: str,
    *,
    avoidance_keywords: list[str] | None = None,
    private_sources: Sequence[str] | None = None,
    allowed_texts: Sequence[str] | None = None,
    window_size: int = 10,
) -> ToneAuditResult:
    """Verify care outreach stays low-pressure, non-preachy, avoidance-compliant, and privacy-safe."""
    violations: list[str] = []
    raw = text or ""
    body = raw.strip()
    if len(body) < 8:
        violations.append("TOO_SHORT")
    if _CONTROL_CHAR_RE.search(raw):
        violations.append("CONTROL_CHARS")
    if _UUID_RE.search(raw):
        violations.append("UUID_LEAK")
    if _INTERNAL_META_RE.search(raw):
        violations.append("INTERNAL_METADATA_LEAK")

    preaching_hits = list(_PREACHING_RE.finditer(body))
    for match in preaching_hits:
        violations.append(f"PREACHING_OR_ATTRIBUTION:{match.group(0)}")
    if not preaching_hits and _detect_private_attribution(body) is not None:
        violations.append("PRIVATE_ATTRIBUTION_LEAK")

    if private_sources:
        leaked = _detect_verbatim_quote(
            body,
            private_sources,
            allowed_texts=allowed_texts or (),
            window_size=window_size,
        )
        if leaked:
            violations.append("VERBATIM_QUOTE_LEAK")

    for kw in avoidance_keywords or []:
        term = kw.strip()
        if term and term in body:
            violations.append(f"AVOIDANCE_RULE_VIOLATED:{term}")
    return ToneAuditResult(passed=not violations, violations=tuple(dict.fromkeys(violations)))


def serialize_strategy_context(ctx: StrategyContext) -> dict[str, Any]:
    return {
        "precedence_note": ctx.precedence_note,
        "suppressed_rule_ids": list(ctx.suppressed_rule_ids),
        "personal_style_guidance": list(ctx.personal_style_guidance),
        "active_rules": [
            {"id": r.id, "section": r.section, "content": r.content, "score": r.score}
            for r in ctx.active_rules
        ],
    }
