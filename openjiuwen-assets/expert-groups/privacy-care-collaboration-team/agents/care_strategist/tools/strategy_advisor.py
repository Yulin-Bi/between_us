"""ACE playbook priority merger and low-pressure tone guard for care_strategist."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

RuleSection = Literal["tone", "timing", "action_strategy", "avoidance", "privacy"]

_PREACHING_PATTERNS = (
    r"你应该",
    r"你必须",
    r"务必立即",
    r"根据你的情绪日志",
    r"检测到你近期",
    r"(一方|对方|另一方|TA)\s*(抱怨|私下说|吐槽|觉得你)",
)
_PREACHING_RE = re.compile("|".join(_PREACHING_PATTERNS))


@dataclass(frozen=True)
class PlaybookRule:
    id: str
    section: RuleSection
    content: str
    helpful: int = 1
    harmful: int = 0
    neutral: int = 0
    updated_ts: float = 0.0

    @property
    def score(self) -> float:
        return self.helpful - 1.5 * self.harmful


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
    demotion_gap: int = 3,
) -> StrategyContext:
    """Rank ACE rules and surface evolved avoidance/timing rules above older defaults."""
    kept: list[PlaybookRule] = []
    suppressed: list[str] = []
    for rule in rules:
        if (rule.harmful - rule.helpful) >= demotion_gap:
            suppressed.append(rule.id)
        else:
            kept.append(rule)

    # Evolved avoidance & timing constraints get priority visibility so they override stale habits.
    section_boost = {"privacy": 4.0, "avoidance": 3.0, "timing": 2.0, "action_strategy": 1.0, "tone": 0.5}
    kept.sort(
        key=lambda r: (
            r.id.startswith("ace_"),
            section_boost.get(r.section, 0.0) + r.score,
            r.updated_ts,
        ),
        reverse=True,
    )
    selected = tuple(kept[:limit])
    avoidance = tuple(r for r in selected if r.section == "avoidance")
    return StrategyContext(
        active_rules=selected,
        avoidance_rules=avoidance,
        suppressed_rule_ids=tuple(suppressed),
        precedence_note=(
            "Evolved ACE avoidance/timing rules strictly override older shared memories."
            if avoidance
            else "Apply active playbook rules in score order."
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
