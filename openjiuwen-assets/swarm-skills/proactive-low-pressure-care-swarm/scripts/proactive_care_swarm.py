"""Three-role SwarmSkill engine for low-pressure, anti-fatigue proactive care.

Roles:
1. SignalObserver: aggregates recent mood/todo signals into privacy-safe load metrics.
2. AntiFatigueGateGovernor: enforces multi-event, multi-day, send-window, cooldown,
   and recipient-pause gates (separating `waiting_gate` from `ready`).
3. LowPressureCareComposer: produces zero-pressure invitations/messages (or declines
   to send when signals are calm) and enforces anti-preaching / zero-UUID lint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal

CareKind = Literal["invitation", "message"]
GateStatus = Literal["ready", "waiting_gate", "blocked"]

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
_STRESS_MOODS = frozenset({"疲惫", "焦虑", "低落", "委屈", "压力", "崩溃", "难过", "累", "stressed", "tired", "anxious"})
_DEFAULT_BANNED = (
    "你应该",
    "你必须",
    "根据你的情绪日志",
    "检测到你近期",
    "系统发现你",
    "对方抱怨",
    "对方提到",
)


@dataclass(frozen=True)
class GatePolicy:
    timezone_offset_hours: int = 8
    lookback_days: int = 14
    min_events: int = 3
    min_distinct_days: int = 2
    window_hour: int = 20
    window_minutes: int = 60
    min_interval_hours: int = 48
    banned_phrases: tuple[str, ...] = _DEFAULT_BANNED

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.timezone_offset_hours))


@dataclass(frozen=True)
class ActivitySignal:
    signal_id: str
    created_at: datetime
    mood: str = "平静"
    kind: Literal["mood", "todo", "chat"] = "mood"
    summary_tag: str = ""
    deleted: bool = False


@dataclass(frozen=True)
class ObservedSignals:
    active_count: int
    distinct_local_days: int
    stress_ratio: float
    open_todo_count: int
    third_event_at: datetime | None
    second_day_event_at: datetime | None
    needs_care: bool


@dataclass(frozen=True)
class GateDecision:
    status: GateStatus
    blocking_reasons: tuple[str, ...] = field(default_factory=tuple)
    next_eligible_at: datetime | None = None


@dataclass(frozen=True)
class CareOutreach:
    should_send: bool
    kind: CareKind
    content: str
    gate_decision: GateDecision
    observed: ObservedSignals
    audit_violations: tuple[str, ...] = field(default_factory=tuple)


class SignalObserver:
    """Role 1: Aggregates raw user activity into privacy-safe load/rhythm indicators."""

    def observe(
        self,
        signals: list[ActivitySignal],
        *,
        now: datetime,
        policy: GatePolicy,
        open_todo_count: int = 0,
    ) -> ObservedSignals:
        cutoff = now - timedelta(days=policy.lookback_days)
        valid = [
            s
            for s in signals
            if not s.deleted and s.created_at >= cutoff and s.created_at <= now
        ]
        valid.sort(key=lambda s: (s.created_at, s.signal_id))

        day_first: dict[str, datetime] = {}
        stress_hits = 0
        for item in valid:
            local_day = item.created_at.astimezone(policy.tz).date().isoformat()
            if local_day not in day_first:
                day_first[local_day] = item.created_at
            if item.mood.strip().lower() in _STRESS_MOODS:
                stress_hits += 1

        day_arrivals = sorted(day_first.values())
        third_at = valid[policy.min_events - 1].created_at if len(valid) >= policy.min_events else None
        second_day_at = (
            day_arrivals[policy.min_distinct_days - 1]
            if len(day_arrivals) >= policy.min_distinct_days
            else None
        )
        stress_ratio = (stress_hits / len(valid)) if valid else 0.0
        needs_care = bool(valid) and (stress_hits >= 1 or open_todo_count >= 4)
        return ObservedSignals(
            active_count=len(valid),
            distinct_local_days=len(day_first),
            stress_ratio=round(stress_ratio, 3),
            open_todo_count=open_todo_count,
            third_event_at=third_at,
            second_day_event_at=second_day_at,
            needs_care=needs_care,
        )


class AntiFatigueGateGovernor:
    """Role 2: Enforces deterministic anti-fatigue gates before any outreach is composed."""

    def evaluate(
        self,
        observed: ObservedSignals,
        *,
        now: datetime,
        policy: GatePolicy,
        consent_enabled: bool = True,
        last_sent_at: datetime | None = None,
        recipient_pause_until: datetime | None = None,
        already_sent_in_current_window: bool = False,
    ) -> GateDecision:
        if not consent_enabled:
            return GateDecision(status="blocked", blocking_reasons=("CONSENT_DISABLED",))

        reasons: list[str] = []
        if observed.active_count < policy.min_events:
            reasons.append("INSUFFICIENT_EVENTS")
        if observed.distinct_local_days < policy.min_distinct_days:
            reasons.append("INSUFFICIENT_DISTINCT_DAYS")

        cooldown_until = (
            last_sent_at + timedelta(hours=policy.min_interval_hours)
            if last_sent_at is not None
            else None
        )
        if cooldown_until is not None and now < cooldown_until:
            reasons.append("COOLDOWN_ACTIVE")

        if recipient_pause_until is not None and now < recipient_pause_until:
            reasons.append("RECIPIENT_PAUSED")

        if already_sent_in_current_window:
            reasons.append("WINDOW_ALREADY_USED")

        local_now = now.astimezone(policy.tz)
        window_start = local_now.replace(
            hour=policy.window_hour, minute=0, second=0, microsecond=0
        )
        window_end = window_start + timedelta(minutes=policy.window_minutes)
        in_window = window_start <= local_now < window_end

        if not in_window:
            reasons.append("OUTSIDE_SEND_WINDOW")

        if reasons:
            next_candidates = [t for t in (cooldown_until, recipient_pause_until) if t and t > now]
            base = max(next_candidates, default=now).astimezone(policy.tz)
            cand_win = base.replace(hour=policy.window_hour, minute=0, second=0, microsecond=0)
            if base >= cand_win + timedelta(minutes=policy.window_minutes) or already_sent_in_current_window:
                cand_win = cand_win + timedelta(days=1)
            next_at = cand_win.astimezone(timezone.utc) if "INSUFFICIENT_EVENTS" not in reasons and "INSUFFICIENT_DISTINCT_DAYS" not in reasons else None
            return GateDecision(
                status="waiting_gate",
                blocking_reasons=tuple(reasons),
                next_eligible_at=next_at,
            )

        return GateDecision(status="ready", blocking_reasons=(), next_eligible_at=now)


class LowPressureCareComposer:
    """Role 3: Composes low-pressure, non-preachy outreach only when genuinely helpful."""

    def compose(
        self,
        observed: ObservedSignals,
        gate: GateDecision,
        *,
        policy: GatePolicy,
        generator: Callable[[ObservedSignals], tuple[CareKind, str]] | None = None,
    ) -> CareOutreach:
        if gate.status != "ready" or not observed.needs_care:
            return CareOutreach(
                should_send=False,
                kind="message",
                content="",
                gate_decision=gate,
                observed=observed,
            )

        if generator is not None:
            kind, draft = generator(observed)
        elif observed.stress_ratio >= 0.34 or observed.open_todo_count >= 5:
            kind = "invitation"
            draft = "这几天节奏挺紧的，今晚十点前合上电脑，给自己倒杯温水发呆十分钟吧。"
        else:
            kind = "message"
            draft = "最近你一直在认真往前走，记得给自己留一点松一口气的空档。"

        content = draft.strip()[:140]
        violations = self.audit_copy(content, policy=policy)
        if violations:
            return CareOutreach(
                should_send=False,
                kind=kind,
                content="",
                gate_decision=gate,
                observed=observed,
                audit_violations=violations,
            )
        return CareOutreach(
            should_send=True,
            kind=kind,
            content=content,
            gate_decision=gate,
            observed=observed,
        )

    @staticmethod
    def audit_copy(text: str, *, policy: GatePolicy) -> tuple[str, ...]:
        issues: list[str] = []
        if len(text) < 10:
            issues.append("CONTENT_TOO_SHORT")
        if _UUID_RE.search(text):
            issues.append("UUID_LEAK")
        for phrase in policy.banned_phrases:
            if phrase in text:
                issues.append(f"BANNED_TONE:{phrase}")
        return tuple(issues)


class ProactiveCareSwarm:
    """Orchestrates the 3 SwarmSkill roles end-to-end."""

    def __init__(self, policy: GatePolicy | None = None) -> None:
        self.policy = policy or GatePolicy()
        self.observer = SignalObserver()
        self.governor = AntiFatigueGateGovernor()
        self.composer = LowPressureCareComposer()

    def run(
        self,
        *,
        signals: list[ActivitySignal],
        now: datetime,
        open_todo_count: int = 0,
        consent_enabled: bool = True,
        last_sent_at: datetime | None = None,
        recipient_pause_until: datetime | None = None,
        already_sent_in_current_window: bool = False,
        generator: Callable[[ObservedSignals], tuple[CareKind, str]] | None = None,
    ) -> CareOutreach:
        observed = self.observer.observe(
            signals, now=now, policy=self.policy, open_todo_count=open_todo_count
        )
        gate = self.governor.evaluate(
            observed,
            now=now,
            policy=self.policy,
            consent_enabled=consent_enabled,
            last_sent_at=last_sent_at,
            recipient_pause_until=recipient_pause_until,
            already_sent_in_current_window=already_sent_in_current_window,
        )
        return self.composer.compose(observed, gate, policy=self.policy, generator=generator)
