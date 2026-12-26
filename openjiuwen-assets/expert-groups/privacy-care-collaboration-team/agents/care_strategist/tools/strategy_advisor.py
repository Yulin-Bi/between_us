"""Bayesian-utility ACE playbook priority merger and low-pressure tone guard for care_strategist (v1.1.0)."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from statistics import median
import time
from typing import Any, Literal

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


@dataclass(frozen=True)
class ToneAuditResult:
    passed: bool
    violations: tuple[str, ...] = field(default_factory=tuple)


def merge_playbook_with_priority(
    rules: list[PlaybookRule],
    *,
    limit: int = 8,
    demotion_gap: float = 3.0,
    now_ts: float | None = None,
    exploration_quota: int = 1,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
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
    return StrategyContext(
        active_rules=selected,
        avoidance_rules=avoidance,
        suppressed_rule_ids=tuple(suppressed),
        precedence_note=(
            "Evolved ACE avoidance/timing rules strictly override older shared memories."
            if avoidance
            else "Apply active playbook rules in Bayesian utility order."
        ),
    )


def audit_care_tone(text: str, *, avoidance_keywords: list[str] | None = None) -> ToneAuditResult:
    """Verify care outreach stays low-pressure, non-preachy, and respects avoidance tags."""
    violations: list[str] = []
    body = (text or "").strip()
    if len(body) < 8:
        violations.append("TOO_SHORT")
    for match in _PREACHING_RE.finditer(body):
        violations.append(f"PREACHING_OR_ATTRIBUTION:{match.group(0)}")
    for kw in avoidance_keywords or []:
        term = kw.strip()
        if term and term in body:
            violations.append(f"AVOIDANCE_RULE_VIOLATED:{term}")
    return ToneAuditResult(passed=not violations, violations=tuple(violations))


def serialize_strategy_context(ctx: StrategyContext) -> dict[str, Any]:
    return {
        "precedence_note": ctx.precedence_note,
        "suppressed_rule_ids": list(ctx.suppressed_rule_ids),
        "active_rules": [
            {"id": r.id, "section": r.section, "content": r.content, "score": r.score}
            for r in ctx.active_rules
        ],
    }
