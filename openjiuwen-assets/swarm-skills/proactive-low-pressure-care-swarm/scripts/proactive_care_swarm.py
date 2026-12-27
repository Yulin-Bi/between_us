"""Three-role SwarmSkill engine for low-pressure, anti-fatigue proactive care (v1.1.0).

Roles:
1. SignalObserver: aggregates recent mood/todo signals into privacy-safe load metrics,
   sanitizes solo-companion unfinished todo summaries (<=5 items, <=60 chars, zero UUID/creds)
   and personal style playbook guidance (`style_guidance`), and tracks fresh strong negative
   mood timestamps for 24h evaluation cooldown bypass.
2. AntiFatigueGateGovernor: enforces independent `care_enabled` toggle, consent toggle,
   multi-event/multi-day gates, 6 gentle evaluation windows ([10, 11, 15, 20, 21, 22] CST),
   strict 72h card cooldown, 24h evaluation cooldown (bypassable ONLY by fresh strong
   negative mood while preserving 72h card cooldown), 7-day auto-expiry unblock for
   unanswered invitations, recipient pause, and current-window dedup.
3. LowPressureCareComposer: produces zero-pressure invitations/messages (or stays silent
   when signals are calm) adapted to `style_guidance`, and enforces 100% output audit
   blocking UUIDs, S3 strong credentials, internal metadata, control chars, preachy tone,
   overlong cards (>110 chars), and duplicate recent cards.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
from typing import Any, Callable, Literal
import unicodedata

SKILL_VERSION = "1.1.0"
DEFAULT_WINDOW_HOURS: tuple[int, ...] = (10, 11, 15, 20, 21, 22)

CareKind = Literal["invitation", "message"]
GateStatus = Literal["ready", "waiting_gate", "blocked"]

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_META_RE = re.compile(
    r"\b(?:seed_\d+|ace_[0-9a-f]{4,}|recipient_[0-9a-f]{8,})\b"
    r"|authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token"
    r"|utility_meta|owner_id|workspace_id|personal_style_playbooks",
    re.IGNORECASE,
)
_NORMALIZE_DEDUP_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")

_STRESS_MOODS = frozenset({
    "疲倦",
    "疲惫",
    "哭泣",
    "纠结",
    "生气",
    "愤怒",
    "cpu烧了",
    "做错事",
    "焦虑",
    "低落",
    "委屈",
    "压力",
    "崩溃",
    "难过",
    "累",
    "stressed",
    "tired",
    "anxious",
    "exhausted",
    "overwhelmed",
    "sad",
})
_STRONG_DISTRESS_RE = re.compile(
    r"好累|太累|心累|有点累|很累|崩溃|焦虑|压力大|睡不着|失眠|加班|熬夜|透支|委屈|难过|撑不住"
    r"|疲惫|烦躁|孤单|孤独|丧|emo|沮丧|失落|迷茫|无力|不开心|郁闷|难受|憋屈|心烦|头大|想哭",
    re.IGNORECASE,
)
_DEFAULT_BANNED = (
    "你应该",
    "你必须",
    "根据你的情绪日志",
    "检测到你近期",
    "系统发现你",
    "对方抱怨",
    "对方提到",
)

# Self-contained S3 strong credential guard (zero external dependencies)
_EXPLANATORY_CN_PREFIX_RE = re.compile(
    r"^(?:敏感|隐私|私密|机密|不能|不会|不可|不得|不应|不要|无需|不用|不许|不准|不允许|不建议|不支持|不保存|不存储"
    r"|用来|用于|一次性|必填|选填|加密|属于|允许|请在|请到|请前往|请先|见设置|在设置|由系统|会自动|仅限|仅供|只用于|绝不|严禁)"
)
_LENGTH_SPEC_CN_RE = re.compile(r"^\d+位(?:数|数字|字符|密码|验证码|口令|以上|以下|以内)$")
_ASCII_CRED_CHAR_RE = re.compile(r"[A-Za-z0-9]")

_DIRECT_CRED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"-----BEGIN (?P<kind>(?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY)-----"
        r"[\s\S]*?-----END (?P=kind)-----"
    ),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED |DSA )?PRIVATE KEY-----"),
    re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])LTAI[0-9A-Za-z]{12,26}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AKID[0-9A-Za-z]{16,40}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{16,}(?![A-Za-z0-9_-])"),
    re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[0-9A-Za-z]{36}|github_pat_[0-9A-Za-z_]{22,})(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[0-9A-Za-z-]{10,}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}(?![A-Za-z0-9_-])"),
    re.compile(
        r"(?:mysql|postgres(?:ql)?|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)://[^\s:/]+:[^\s@]+@[^\s]+",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}=*", re.IGNORECASE),
    re.compile(
        r"\b(?:password|passwd|passcode|pin(?:\s+code)?|otp|cvv|cvc)\s+is\s+[\"']?[^\s\"',;，；。！？!?]{3,64}[\"']?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:验证码|动态码|安全码|口令|密码|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
        r"[\s,，:=]+(?=[A-Za-z0-9!@#$%^&*._-]*\d)[A-Za-z0-9!@#$%^&*._-]{4,32}(?![A-Za-z0-9])",
        re.IGNORECASE,
    ),
)
_KV_CRED_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token"
    r"|token|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|secret"
    r"|private[_ -]?key|pin|otp|cvv|cvc)[\"']?\s*[:=]\s*"
    r"(?:\"([^\"]+)\"|'([^']+)'|([^\s\"',;，；。！？!?}]+))",
    re.IGNORECASE,
)
_CN_SPOKEN_CRED_RE = re.compile(
    r"(?:密码|密钥|口令|验证码|动态码|安全码|私钥|(?<![A-Za-z])(?:pin\s*码?|otp|cvv|cvc)(?![A-Za-z]))"
    r"\s*(?:是|为|[:=])\s*(?!啥|什么|多少|哪[个些里]?)(?P<value>[^\s，,。！？!?;；\"'】）)]+)",
    re.IGNORECASE,
)
_BANK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)")
_CN_ID_CARD_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![A-Za-z0-9_])"
)


def _luhn_ok(raw: str) -> bool:
    digits = raw.replace(" ", "").replace("-", "")
    if not 16 <= len(digits) <= 19 or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch) * (2 if idx % 2 else 1)
        total += val - 9 if val > 9 else val
    return total % 10 == 0


def _id_card_ok(raw: str) -> bool:
    if len(raw) != 18 or not raw[:17].isdigit() or raw[-1] not in "0123456789Xx":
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


def _credential_value_ok(raw: str) -> bool:
    cleaned = raw.strip().lstrip("「『【《“”‘’*(").rstrip("」』】》“”‘’*)")
    if not cleaned:
        return False
    if _EXPLANATORY_CN_PREFIX_RE.match(cleaned) or _LENGTH_SPEC_CN_RE.match(cleaned):
        return False
    return bool(_ASCII_CRED_CHAR_RE.search(cleaned))


def has_strong_credentials(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    norm = unicodedata.normalize("NFKC", text)
    if any(pat.search(norm) for pat in _DIRECT_CRED_PATTERNS):
        return True
    for m in _KV_CRED_RE.finditer(norm):
        if m.group(1) is not None or m.group(2) is not None:
            return True
        if m.group(3) is not None and _credential_value_ok(m.group(3)):
            return True
    for m in _CN_SPOKEN_CRED_RE.finditer(norm):
        if _credential_value_ok(m.group("value")):
            return True
    if any(_luhn_ok(m.group(0)) for m in _BANK_CARD_RE.finditer(norm)):
        return True
    if any(_id_card_ok(m.group(0)) for m in _CN_ID_CARD_RE.finditer(norm)):
        return True
    return False


def _normalize_for_dedup(text: str) -> str:
    return _NORMALIZE_DEDUP_RE.sub("", unicodedata.normalize("NFKC", text or "")).casefold()


def _parse_datetime(value: datetime | str | None, *, default_tz: timezone) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=default_tz) if value.tzinfo is None else value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt.replace(tzinfo=default_tz) if dt.tzinfo is None else dt
    return None


def _sanitize_solo_text(raw: Any, max_chars: int) -> str:
    """Clean a solo-space text snippet, strip UUIDs, and drop credential-bearing items."""
    text = re.sub(r"\s+", " ", _CONTROL_CHAR_RE.sub("", str(raw or ""))).strip()
    if not text:
        return ""
    text = re.sub(r"\s+", " ", _UUID_RE.sub("", text)).strip()
    if not text or has_strong_credentials(text):
        return ""
    return text[:max_chars].strip()


def sanitize_todo_summary(
    open_todos: Sequence[str | Mapping[str, Any]] | None,
    *,
    max_items: int = 5,
    max_chars: int = 60,
) -> tuple[str, ...]:
    """Sanitize unfinished todos for solo companion care (<=5 items, <=60 chars, zero UUID/creds)."""
    cap = max(0, int(max_items))
    char_cap = max(1, int(max_chars))
    if not open_todos or cap == 0:
        return ()
    summary: list[str] = []
    seen: set[str] = set()
    for item in open_todos:
        raw = item if isinstance(item, str) else (
            item.get("content") or item.get("title") or "" if isinstance(item, Mapping) else ""
        )
        cleaned = _sanitize_solo_text(raw, char_cap)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        summary.append(cleaned)
        if len(summary) >= cap:
            break
    return tuple(summary)


def sanitize_style_guidance(
    style_guidance: Sequence[str] | None,
    *,
    max_items: int = 4,
    max_chars: int = 80,
) -> tuple[str, ...]:
    """Sanitize personal style playbook guidance strings (zero UUID, internal IDs, or credentials)."""
    cap = max(0, int(max_items))
    char_cap = max(1, int(max_chars))
    if not style_guidance or cap == 0:
        return ()
    clean_list: list[str] = []
    seen: set[str] = set()
    for item in style_guidance:
        if not isinstance(item, str):
            continue
        text = re.sub(r"\s+", " ", _CONTROL_CHAR_RE.sub("", item)).strip()
        if not text:
            continue
        if _UUID_RE.search(text) or _INTERNAL_META_RE.search(text) or has_strong_credentials(text):
            continue
        if len(text) > char_cap:
            text = text[: char_cap - 1].rstrip() + "…" if char_cap > 1 else text[:char_cap]
        if text in seen:
            continue
        seen.add(text)
        clean_list.append(text)
        if len(clean_list) >= cap:
            break
    return tuple(clean_list)


@dataclass(frozen=True)
class GatePolicy:
    timezone_offset_hours: int = 8
    lookback_days: int = 14
    min_events: int = 3
    min_distinct_days: int = 2
    window_hour: int | None = None
    window_hours: tuple[int, ...] = DEFAULT_WINDOW_HOURS
    window_minutes: int = 60
    min_interval_hours: int = 72
    card_cooldown_hours: int | None = None
    eval_cooldown_hours: int = 24
    invitation_expiry_days: int = 7
    max_card_chars: int = 110
    max_todo_summary_items: int = 5
    max_todo_summary_chars: int = 60
    max_style_guidance_items: int = 4
    banned_phrases: tuple[str, ...] = _DEFAULT_BANNED

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.timezone_offset_hours))

    @property
    def effective_window_hours(self) -> tuple[int, ...]:
        if self.window_hour is not None and self.window_hours == DEFAULT_WINDOW_HOURS:
            if 0 <= int(self.window_hour) <= 23:
                return (int(self.window_hour),)
        hours = sorted({int(h) for h in self.window_hours if 0 <= int(h) <= 23})
        return tuple(hours) if hours else DEFAULT_WINDOW_HOURS

    @property
    def effective_card_cooldown_hours(self) -> int:
        val = self.card_cooldown_hours if self.card_cooldown_hours is not None else self.min_interval_hours
        return max(1, int(val))

    @classmethod
    def from_json_file(cls, path: Path | str | None = None) -> "GatePolicy":
        target = (
            Path(path)
            if path is not None
            else Path(__file__).resolve().parents[1] / "references" / "gate_policy.json"
        )
        data = json.loads(target.read_text(encoding="utf-8"))
        raw_hours = data.get("window_hours")
        window_hours = (
            tuple(int(h) for h in raw_hours)
            if isinstance(raw_hours, list) and raw_hours
            else DEFAULT_WINDOW_HOURS
        )
        raw_banned = data.get("banned_phrases")
        banned = tuple(str(p) for p in raw_banned) if isinstance(raw_banned, list) else _DEFAULT_BANNED
        card_cd = data.get("card_cooldown_hours", data.get("min_interval_hours", 72))
        return cls(
            timezone_offset_hours=int(data.get("timezone_offset_hours", 8)),
            lookback_days=int(data.get("lookback_days", 14)),
            min_events=int(data.get("min_events", 3)),
            min_distinct_days=int(data.get("min_distinct_days", 2)),
            window_hour=None if raw_hours else data.get("window_hour"),
            window_hours=window_hours,
            window_minutes=int(data.get("window_minutes", 60)),
            min_interval_hours=int(data.get("min_interval_hours", card_cd)),
            card_cooldown_hours=int(card_cd),
            eval_cooldown_hours=int(data.get("eval_cooldown_hours", 24)),
            invitation_expiry_days=int(data.get("invitation_expiry_days", 7)),
            max_card_chars=int(data.get("max_card_chars", 110)),
            max_todo_summary_items=int(data.get("max_todo_summary_items", 5)),
            max_todo_summary_chars=int(data.get("max_todo_summary_chars", 60)),
            max_style_guidance_items=int(data.get("max_style_guidance_items", 4)),
            banned_phrases=banned,
        )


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
    latest_strong_negative_at: datetime | None = None
    has_fresh_strong_negative: bool = False
    todo_summary: tuple[str, ...] = field(default_factory=tuple)
    style_guidance: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class GateDecision:
    status: GateStatus
    blocking_reasons: tuple[str, ...] = field(default_factory=tuple)
    next_eligible_at: datetime | None = None
    eval_cooldown_bypassed: bool = False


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

    @staticmethod
    def _is_strong_negative(signal: ActivitySignal) -> bool:
        if signal.mood.strip().lower() in _STRESS_MOODS:
            return True
        if signal.summary_tag and _STRONG_DISTRESS_RE.search(signal.summary_tag):
            return True
        return False

    def observe(
        self,
        signals: list[ActivitySignal],
        *,
        now: datetime,
        policy: GatePolicy,
        open_todo_count: int = 0,
        open_todos: Sequence[str | Mapping[str, Any]] | None = None,
        style_guidance: Sequence[str] | None = None,
        last_evaluated_at: datetime | None = None,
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
        latest_strong_negative_at: datetime | None = None
        for item in valid:
            local_day = item.created_at.astimezone(policy.tz).date().isoformat()
            if local_day not in day_first:
                day_first[local_day] = item.created_at
            if self._is_strong_negative(item):
                stress_hits += 1
                if latest_strong_negative_at is None or item.created_at > latest_strong_negative_at:
                    latest_strong_negative_at = item.created_at

        day_arrivals = sorted(day_first.values())
        third_at = valid[policy.min_events - 1].created_at if len(valid) >= policy.min_events else None
        second_day_at = (
            day_arrivals[policy.min_distinct_days - 1]
            if len(day_arrivals) >= policy.min_distinct_days
            else None
        )
        sanitized_todos = sanitize_todo_summary(
            open_todos,
            max_items=policy.max_todo_summary_items,
            max_chars=policy.max_todo_summary_chars,
        )
        effective_todo_count = max(int(open_todo_count), len(sanitized_todos))
        sanitized_guidance = sanitize_style_guidance(
            style_guidance,
            max_items=policy.max_style_guidance_items,
        )
        stress_ratio = (stress_hits / len(valid)) if valid else 0.0
        needs_care = bool(valid) and (stress_hits >= 1 or effective_todo_count >= 4)
        has_fresh_strong_negative = (
            last_evaluated_at is not None
            and latest_strong_negative_at is not None
            and latest_strong_negative_at > last_evaluated_at
        )
        return ObservedSignals(
            active_count=len(valid),
            distinct_local_days=len(day_first),
            stress_ratio=round(stress_ratio, 3),
            open_todo_count=effective_todo_count,
            third_event_at=third_at,
            second_day_event_at=second_day_at,
            needs_care=needs_care,
            latest_strong_negative_at=latest_strong_negative_at,
            has_fresh_strong_negative=has_fresh_strong_negative,
            todo_summary=sanitized_todos,
            style_guidance=sanitized_guidance,
        )


def _next_gentle_window(
    base_utc: datetime,
    *,
    policy: GatePolicy,
    skip_window_starting_at: datetime | None = None,
) -> datetime:
    """Find the earliest timestamp >= base_utc that falls inside an allowed gentle window."""
    base_local = base_utc.astimezone(policy.tz)
    hours = policy.effective_window_hours
    win_delta = timedelta(minutes=policy.window_minutes)
    skip_local = skip_window_starting_at.astimezone(policy.tz) if skip_window_starting_at else None

    for day_offset in (0, 1):
        day_base = (base_local + timedelta(days=day_offset)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        for hour in hours:
            win_start = day_base.replace(hour=hour)
            win_end = win_start + win_delta
            if skip_local is not None and win_start == skip_local:
                continue
            if base_local < win_start:
                return win_start.astimezone(timezone.utc)
            if win_start <= base_local < win_end:
                return base_local.astimezone(timezone.utc)
    tomorrow_first = (base_local + timedelta(days=1)).replace(
        hour=hours[0], minute=0, second=0, microsecond=0
    )
    return tomorrow_first.astimezone(timezone.utc)


def _extract_active_pending_invitation_expiry(
    *,
    now: datetime,
    policy: GatePolicy,
    pending_invitation_sent_at: datetime | None,
    recent_cards: Sequence[str | Mapping[str, Any]] | None,
) -> datetime | None:
    """Return latest expiry timestamp of any unanswered invitation still within `invitation_expiry_days`."""
    expiry_delta = timedelta(days=max(1, int(policy.invitation_expiry_days)))
    latest_expiry: datetime | None = None

    candidates: list[datetime] = []
    if pending_invitation_sent_at is not None:
        candidates.append(pending_invitation_sent_at)
    for card in recent_cards or ():
        if not isinstance(card, Mapping):
            continue
        if card.get("kind") == "invitation" and card.get("status") in ("sent", "pending"):
            created = _parse_datetime(card.get("created_at"), default_tz=policy.tz)
            if created is not None:
                candidates.append(created)

    for sent_at in candidates:
        expiry = sent_at + expiry_delta
        if now < expiry:
            if latest_expiry is None or expiry > latest_expiry:
                latest_expiry = expiry
    return latest_expiry


class AntiFatigueGateGovernor:
    """Role 2: Enforces deterministic anti-fatigue gates before any outreach is composed."""

    def evaluate(
        self,
        observed: ObservedSignals,
        *,
        now: datetime,
        policy: GatePolicy,
        care_enabled: bool = True,
        consent_enabled: bool = True,
        last_sent_at: datetime | None = None,
        last_evaluated_at: datetime | None = None,
        pending_invitation_sent_at: datetime | None = None,
        recent_cards: Sequence[str | Mapping[str, Any]] | None = None,
        recipient_pause_until: datetime | None = None,
        already_sent_in_current_window: bool = False,
    ) -> GateDecision:
        hard_blocks: list[str] = []
        if not care_enabled:
            hard_blocks.append("CARE_DISABLED")
        if not consent_enabled:
            hard_blocks.append("CONSENT_DISABLED")
        if hard_blocks:
            return GateDecision(status="blocked", blocking_reasons=tuple(hard_blocks))

        reasons: list[str] = []
        next_candidates: list[datetime] = []
        if observed.active_count < policy.min_events:
            reasons.append("INSUFFICIENT_EVENTS")
        if observed.distinct_local_days < policy.min_distinct_days:
            reasons.append("INSUFFICIENT_DISTINCT_DAYS")

        # Strict 72h card cooldown (NEVER bypassed by fresh strong negative mood)
        card_cooldown_until = (
            last_sent_at + timedelta(hours=policy.effective_card_cooldown_hours)
            if last_sent_at is not None
            else None
        )
        if card_cooldown_until is not None and now < card_cooldown_until:
            reasons.append("COOLDOWN_ACTIVE")
            next_candidates.append(card_cooldown_until)

        # Unanswered invitation blocks until 7-day auto-expiry
        invitation_expiry = _extract_active_pending_invitation_expiry(
            now=now,
            policy=policy,
            pending_invitation_sent_at=pending_invitation_sent_at,
            recent_cards=recent_cards,
        )
        if invitation_expiry is not None:
            reasons.append("PENDING_INVITATION_ACTIVE")
            next_candidates.append(invitation_expiry)

        # 24h evaluation cooldown — fresh strong negative mood after last_evaluated_at bypasses
        # ONLY the evaluation cooldown, never the 72h card cooldown above.
        eval_cooldown_bypassed = False
        eval_cooldown_until = (
            last_evaluated_at + timedelta(hours=policy.eval_cooldown_hours)
            if last_evaluated_at is not None
            else None
        )
        if eval_cooldown_until is not None and now < eval_cooldown_until:
            fresh_strong = observed.has_fresh_strong_negative or (
                observed.latest_strong_negative_at is not None
                and observed.latest_strong_negative_at > last_evaluated_at
            )
            if fresh_strong:
                eval_cooldown_bypassed = True
            else:
                reasons.append("EVAL_COOLDOWN_ACTIVE")
                next_candidates.append(eval_cooldown_until)

        if recipient_pause_until is not None and now < recipient_pause_until:
            reasons.append("RECIPIENT_PAUSED")
            next_candidates.append(recipient_pause_until)

        if already_sent_in_current_window:
            reasons.append("WINDOW_ALREADY_USED")

        local_now = now.astimezone(policy.tz)
        win_delta = timedelta(minutes=policy.window_minutes)
        current_win_start: datetime | None = None
        for hour in policy.effective_window_hours:
            ws = local_now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if ws <= local_now < ws + win_delta:
                current_win_start = ws
                break

        if current_win_start is None:
            reasons.append("OUTSIDE_SEND_WINDOW")

        if reasons:
            if "INSUFFICIENT_EVENTS" in reasons or "INSUFFICIENT_DISTINCT_DAYS" in reasons:
                next_at = None
            else:
                base = max(next_candidates, default=now)
                skip_win = (
                    current_win_start
                    if already_sent_in_current_window and base <= now
                    else None
                )
                next_at = _next_gentle_window(base, policy=policy, skip_window_starting_at=skip_win)
            return GateDecision(
                status="waiting_gate",
                blocking_reasons=tuple(reasons),
                next_eligible_at=next_at,
                eval_cooldown_bypassed=eval_cooldown_bypassed,
            )

        return GateDecision(
            status="ready",
            blocking_reasons=(),
            next_eligible_at=now,
            eval_cooldown_bypassed=eval_cooldown_bypassed,
        )


def _extract_recent_card_contents(
    recent_cards: Sequence[str | Mapping[str, Any]] | None,
) -> tuple[str, ...]:
    texts: list[str] = []
    for item in recent_cards or ():
        if isinstance(item, str) and item.strip():
            texts.append(item.strip())
        elif isinstance(item, Mapping):
            raw = item.get("content") or item.get("public_content") or ""
            if isinstance(raw, str) and raw.strip():
                texts.append(raw.strip())
    return tuple(texts)


class LowPressureCareComposer:
    """Role 3: Composes low-pressure, non-preachy outreach only when genuinely helpful."""

    def compose(
        self,
        observed: ObservedSignals,
        gate: GateDecision,
        *,
        policy: GatePolicy,
        recent_cards: Sequence[str | Mapping[str, Any]] | None = None,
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

        prefer_concise = any(
            ("精简" in g or "简短" in g) for g in observed.style_guidance
        )
        if generator is not None:
            kind, draft = generator(observed)
        elif observed.stress_ratio >= 0.34 or observed.open_todo_count >= 5:
            kind = "invitation"
            draft = (
                "这几天挺忙的，给自己倒杯温水歇十分钟吧。"
                if prefer_concise
                else "这几天节奏挺紧的，今晚十点前合上电脑，给自己倒杯温水发呆十分钟吧。"
            )
        else:
            kind = "message"
            draft = (
                "一直在认真往前走，记得留点松口气的空档。"
                if prefer_concise
                else "最近你一直在认真往前走，记得给自己留一点松一口气的空档。"
            )

        content = str(draft or "").strip()
        recent_contents = _extract_recent_card_contents(recent_cards)
        violations = self.audit_copy(content, policy=policy, recent_card_contents=recent_contents)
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
    def audit_copy(
        text: str,
        *,
        policy: GatePolicy,
        recent_card_contents: Sequence[str] = (),
    ) -> tuple[str, ...]:
        issues: list[str] = []
        if len(text) < 10:
            issues.append("CONTENT_TOO_SHORT")
        if len(text) > policy.max_card_chars:
            issues.append("CONTENT_TOO_LONG")
        if _CONTROL_CHAR_RE.search(text):
            issues.append("CONTROL_CHARS")
        if _UUID_RE.search(text):
            issues.append("UUID_LEAK")
        if has_strong_credentials(text):
            issues.append("CREDENTIAL_LEAK")
        if _INTERNAL_META_RE.search(text):
            issues.append("INTERNAL_METADATA_LEAK")
        for phrase in policy.banned_phrases:
            if phrase in text:
                issues.append(f"BANNED_TONE:{phrase}")
        norm = _normalize_for_dedup(text)
        if norm and any(norm == _normalize_for_dedup(prev) for prev in recent_card_contents):
            issues.append("DUPLICATE_CARD")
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
        open_todos: Sequence[str | Mapping[str, Any]] | None = None,
        style_guidance: Sequence[str] | None = None,
        care_enabled: bool = True,
        consent_enabled: bool = True,
        last_sent_at: datetime | None = None,
        last_evaluated_at: datetime | None = None,
        pending_invitation_sent_at: datetime | None = None,
        recent_cards: Sequence[str | Mapping[str, Any]] | None = None,
        recipient_pause_until: datetime | None = None,
        already_sent_in_current_window: bool = False,
        generator: Callable[[ObservedSignals], tuple[CareKind, str]] | None = None,
    ) -> CareOutreach:
        observed = self.observer.observe(
            signals,
            now=now,
            policy=self.policy,
            open_todo_count=open_todo_count,
            open_todos=open_todos,
            style_guidance=style_guidance,
            last_evaluated_at=last_evaluated_at,
        )
        gate = self.governor.evaluate(
            observed,
            now=now,
            policy=self.policy,
            care_enabled=care_enabled,
            consent_enabled=consent_enabled,
            last_sent_at=last_sent_at,
            last_evaluated_at=last_evaluated_at,
            pending_invitation_sent_at=pending_invitation_sent_at,
            recent_cards=recent_cards,
            recipient_pause_until=recipient_pause_until,
            already_sent_in_current_window=already_sent_in_current_window,
        )
        return self.composer.compose(
            observed,
            gate,
            policy=self.policy,
            recent_cards=recent_cards,
            generator=generator,
        )
