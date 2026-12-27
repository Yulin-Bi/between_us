"""Standalone stdio MCP server for PostgreSQL / SQLite ACE Playbook persistence (v1.2.0).

Provides five zero-PII MCP tools compatible with openJiuwen ContextEvolver (`ACEMemory`)
using a Bayesian prior-smoothed utility engine (k=2.0), 30-day exponential freshness decay,
evidence-weighted feedback with optional 7-day attribution debounce, 7-day isolation
with exploration quota protection, workspace-scoped single-rule deletion, and 4-dimension
closed-enum `PersonalStylePlaybook` guidance formatting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys
from typing import Any, Literal
import unicodedata
import uuid

VERSION = "1.2.0"

Vote = Literal["helpful", "not_helpful", "not_now"]
RuleSection = Literal["tone", "timing", "action_strategy", "avoidance", "privacy"]
StyleDimension = Literal["verbosity", "empathy_ratio", "recap_tone", "proactive_timing"]
StyleOutcome = Literal["helpful", "harmful", "neutral"]

_VALID_SECTIONS = frozenset({"tone", "timing", "action_strategy", "avoidance", "privacy"})
_NORM_RE = re.compile(r"[\s，。！？、；：“”‘’\"'`（）()【】\[\]—\-·…,.!?;:]+")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_STYLE_META_RE = re.compile(
    r"\b(?:seed_\d+|ace_[0-9a-f]{4,}|recipient_[0-9a-f]{8,})\b"
    r"|authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token"
    r"|utility_meta|owner_id|workspace_id|rule_id|personal_style_playbooks",
    re.IGNORECASE,
)

EVIDENCE_WEIGHTS: dict[str, float] = {
    "user_feedback": 1.0,
    "implicit_accept": 0.7,
    "implicit_ignore": 0.5,
    "model_only": 0.4,
}
SMOOTHING_K = 2.0
DEFAULT_BASELINE = 0.5
FRESHNESS_HALF_LIFE_DAYS = 30.0
QUALITY_VALIDITY_WEIGHT = 0.7
QUALITY_FRESHNESS_WEIGHT = 0.3
ISOLATION_PERIOD_DAYS = 7.0
EXPLORATION_THRESHOLD = 5
EXPLORATION_QUOTA = 1

# Closed-enum 4-dimension personal interaction style playbook (owner-isolated, zero plaintext).
PERSONAL_STYLE_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "verbosity": ("concise", "balanced", "detailed"),
    "empathy_ratio": ("empathy_first", "balanced", "solution_first"),
    "recap_tone": ("gentle_postcard", "calm_reflective", "structured_brief"),
    "proactive_timing": ("morning_gentle", "evening_unwind", "low_frequency"),
}

_DEFAULT_STYLE_OPTION: dict[str, str] = {
    "verbosity": "balanced",
    "empathy_ratio": "empathy_first",
    "recap_tone": "gentle_postcard",
    "proactive_timing": "evening_unwind",
}

STYLE_OPTION_GUIDANCE: dict[str, dict[str, str]] = {
    "verbosity": {
        "concise": "表达篇幅偏精简凝练，重点直截了当，不铺陈长段。",
        "balanced": "表达篇幅保持适中自然，有温度也不过度冗长。",
        "detailed": "表达可适当多展开细节与具体建议，温柔耐心回应。",
    },
    "empathy_ratio": {
        "empathy_first": "先承接情绪和感受，再轻轻给出一句可选的小建议。",
        "balanced": "情绪共情与轻巧建议兼顾，自然平和不说教。",
        "solution_first": "简短共情后直接给出一两条务实、低压力的小做法。",
    },
    "recap_tone": {
        "gentle_postcard": "复盘语气像朋友寄来的温暖明信片，舒缓柔和。",
        "calm_reflective": "复盘语气克制沉静、留白自然，帮用户温和照见节奏。",
        "structured_brief": "复盘表达条理清晰、精练好读，少抒情多凝练观察。",
    },
    "proactive_timing": {
        "morning_gentle": "主动关怀偏爱早间轻柔开启，节奏清爽不催促。",
        "evening_unwind": "主动关怀偏爱傍晚或晚间收尾安抚，陪伴慢下来。",
        "low_frequency": "主动关怀保持低频克制，只在明显需要时轻轻问候。",
    },
}

_MIN_STYLE_GUIDANCE_UTILITY = 0.45
_DEFAULT_STYLE_GUIDANCE_MAX_CHARS = 80

DEFAULT_SEED_RULES: tuple[tuple[RuleSection, str], ...] = (
    ("tone", "保持温和简短、零说教感，优先用「可以试试 / 顺手…」代替指令式表达。"),
    ("privacy", "绝不暴露触发方私密原文或归因句式，仅输出自然轻巧的关怀行动。"),
    ("action_strategy", "优先建议 10 分钟内可完成、低负担的小行动。"),
)

_CRED_PATTERNS: tuple[re.Pattern[str], ...] = (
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
        r"(?<![A-Za-z0-9_])(?:api[_ -]?key|(?:access|refresh|auth|session|bearer)[_ -]?token"
        r"|password|passwd|passcode|client[_ -]?secret|secret[_ -]?key|private[_ -]?key)"
        r"[\"']?\s*[:=]\s*[\"']?(?=[A-Za-z0-9._~!@#$%^&*+-]*[A-Za-z0-9])[^\s\"',;，；。！？!?}]{4,}",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:密码|密钥|口令|验证码|动态码|安全码|私钥)\s*(?:是|为|[:=])\s*(?!啥|什么|多少|哪[个些里]?)"
        r"(?=[^\s，,。！？!?;；\"'】）)]*[A-Za-z0-9])[^\s，,。！？!?;；\"'】）)]{4,}",
        re.IGNORECASE,
    ),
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


def _has_strong_credentials(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    norm = unicodedata.normalize("NFKC", text)
    if any(pat.search(norm) for pat in _CRED_PATTERNS):
        return True
    if any(_luhn_ok(m.group(0)) for m in _BANK_CARD_RE.finditer(norm)):
        return True
    if any(_id_card_ok(m.group(0)) for m in _CN_ID_CARD_RE.finditer(norm)):
        return True
    return False


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _parse_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def _normalize(text: str) -> str:
    return _NORM_RE.sub("", text or "").lower()


def _is_near_duplicate(candidate: str, existing: list[str]) -> bool:
    norm = _normalize(candidate)
    if not norm:
        return True
    for ref in existing:
        ref_norm = _normalize(ref)
        if not ref_norm:
            continue
        if norm == ref_norm or norm in ref_norm or ref_norm in norm:
            return True
    return False


def bayesian_validity(
    pos: float,
    neg: float,
    baseline: float = DEFAULT_BASELINE,
    k: float = SMOOTHING_K,
) -> float:
    """Bayesian prior-smoothed validity `(pos + k * baseline) / (pos + neg + k)` in [0, 1]."""
    safe_pos = max(0.0, float(pos)) if math.isfinite(float(pos)) else 0.0
    safe_neg = max(0.0, float(neg)) if math.isfinite(float(neg)) else 0.0
    safe_base = min(1.0, max(0.0, float(baseline)))
    safe_k = max(1e-6, float(k))
    return min(1.0, max(0.0, (safe_pos + safe_k * safe_base) / (safe_pos + safe_neg + safe_k)))


def freshness_decay(
    updated_at: datetime | str | None,
    *,
    now: datetime | None = None,
    half_life_days: float = FRESHNESS_HALF_LIFE_DAYS,
) -> float:
    """Exponential freshness decay `2^(-days / half_life_days)` in (0, 1]."""
    dt = _parse_utc(updated_at)
    if dt is None:
        return 1.0
    ref_now = _parse_utc(now) or _now_utc()
    days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
    return float(2.0 ** (-days / max(1e-3, float(half_life_days))))


def quality_score(validity: float, freshness: float) -> float:
    """Combined quality score `0.7 * validity + 0.3 * freshness`."""
    return (
        QUALITY_VALIDITY_WEIGHT * min(1.0, max(0.0, float(validity)))
        + QUALITY_FRESHNESS_WEIGHT * min(1.0, max(0.0, float(freshness)))
    )


def should_count_attribution(
    last_attributed_at: datetime | str | None,
    *,
    now: datetime | None = None,
    window_days: float = 7.0,
) -> bool:
    """Debounce guard preventing rapid duplicate clicks within `window_days` from skewing weights."""
    if window_days <= 0.0 or not last_attributed_at:
        return True
    prev = _parse_utc(last_attributed_at)
    if prev is None:
        return False
    ref_now = _parse_utc(now) or _now_utc()
    return ((ref_now - prev).total_seconds() / 86400.0) >= float(window_days)


def is_in_isolation(
    created_at: datetime | str | None,
    *,
    now: datetime | None = None,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
) -> bool:
    created = _parse_utc(created_at)
    if created is None:
        return False
    ref_now = _parse_utc(now) or _now_utc()
    return max(0.0, (ref_now - created).total_seconds() / 86400.0) < float(isolation_days)


def _extract_style_utility(
    row: Mapping[str, Any],
    *,
    now: datetime | str | None = None,
) -> tuple[float, float, bool]:
    """Return `(rank_score, validity_score, eligible)` for a personal style playbook row."""
    raw_score = row.get("utility_score")
    meta = row.get("utility_meta") if isinstance(row.get("utility_meta"), Mapping) else {}
    fresh_ref = meta.get("last_positive_at") or row.get("last_positive_at") or row.get("updated_at")
    fresh = freshness_decay(fresh_ref, now=_parse_utc(now), half_life_days=FRESHNESS_HALF_LIFE_DAYS)

    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        val = float(raw_score)
        if not math.isfinite(val) or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, 0.0, False
        rank = quality_score(min(1.0, max(0.0, val)), fresh)
        return rank, val, True

    if (
        "weighted_pos" in meta
        or "weighted_neg" in meta
        or "weighted_pos" in row
        or "weighted_neg" in row
    ):
        pos_raw = meta.get("weighted_pos", row.get("weighted_pos", 0.0))
        neg_raw = meta.get("weighted_neg", row.get("weighted_neg", 0.0))
        pos = (
            max(0.0, float(pos_raw or 0.0))
            if isinstance(pos_raw, (int, float)) and not isinstance(pos_raw, bool)
            else 0.0
        )
        neg = (
            max(0.0, float(neg_raw or 0.0))
            if isinstance(neg_raw, (int, float)) and not isinstance(neg_raw, bool)
            else 0.0
        )
        val = bayesian_validity(pos, neg, baseline=DEFAULT_BASELINE, k=SMOOTHING_K)
        if neg > pos or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, val, False
        return quality_score(val, fresh), val, True

    if "helpful" in row or "harmful" in row:
        pos_raw = row.get("helpful", 0)
        neg_raw = row.get("harmful", 0)
        pos = (
            max(0.0, float(pos_raw or 0))
            if isinstance(pos_raw, (int, float)) and not isinstance(pos_raw, bool)
            else 0.0
        )
        neg = (
            max(0.0, float(neg_raw or 0))
            if isinstance(neg_raw, (int, float)) and not isinstance(neg_raw, bool)
            else 0.0
        )
        val = bayesian_validity(pos, neg, baseline=DEFAULT_BASELINE, k=SMOOTHING_K)
        if neg > pos or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, val, False
        return quality_score(val, fresh), val, True

    val = DEFAULT_BASELINE
    return quality_score(val, fresh), val, True


def _truncate_style_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return text[:max_chars]
    return text[: max_chars - 1].rstrip() + "…"


def format_personal_style_guidance(
    rows: Sequence[Mapping[str, Any]] | None,
    max_rules: int = 4,
    max_chars: int = _DEFAULT_STYLE_GUIDANCE_MAX_CHARS,
    *,
    now: datetime | str | None = None,
) -> list[str]:
    """Format owner-isolated 4-dimension `PersonalStylePlaybook` rows into safe guidance strings.

    Supports both:
    - 4-dimension closed-enum rows (`verbosity`, `empathy_ratio`, `recap_tone`,
      `proactive_timing`) with `option_key` and Bayesian utility metadata (`utility_meta`,
      `weighted_pos`/`weighted_neg`, `helpful`/`harmful`, or `utility_score`), selecting the
      highest-utility option per dimension; and
    - Explicit rule rows carrying `content` with utility counters/scores.

    Filters out low-utility (`< 0.45`), net-negative, blank, UUID-bearing, internal-ID/metadata,
    and strong-credential items, returning at most `max_rules` strings (`<= max_chars` chars
    each, zero internal ID leakage).
    """
    limit = max(0, int(max_rules))
    char_cap = max(0, int(max_chars))
    if not rows or limit == 0 or char_cap == 0:
        return []

    ref_now = _parse_utc(now)
    # `(rank_score, raw_utility, negative_index, enum_dimension_or_none, guidance_text)`
    candidates: list[tuple[float, float, int, str | None, str]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, Mapping):
            continue
        rank_score, raw_utility, eligible = _extract_style_utility(row, now=ref_now)
        if not eligible:
            continue

        dim = str(row.get("dimension") or "").strip()
        raw_content = row.get("content")
        enum_dim: str | None = None

        if isinstance(raw_content, str) and raw_content.strip():
            text = re.sub(r"\s+", " ", _CONTROL_CHAR_RE.sub("", raw_content)).strip()
            if not text:
                continue
            if (
                _UUID_RE.search(text)
                or _INTERNAL_STYLE_META_RE.search(text)
                or _has_strong_credentials(text)
            ):
                continue
            text = _truncate_style_text(text, char_cap)
        else:
            opt = str(row.get("option_key") or "").strip()
            mapped = STYLE_OPTION_GUIDANCE.get(dim, {}).get(opt)
            if not mapped:
                continue
            text = _truncate_style_text(mapped, char_cap)
            enum_dim = dim

        candidates.append((rank_score, raw_utility, -idx, enum_dim, text))

    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)

    selected: list[str] = []
    seen_texts: set[str] = set()
    seen_enum_dims: set[str] = set()
    for _, _, _, enum_dim, text in candidates:
        if enum_dim is not None:
            if enum_dim in seen_enum_dims:
                continue
            seen_enum_dims.add(enum_dim)
        if text in seen_texts:
            continue
        seen_texts.add(text)
        selected.append(text)
        if len(selected) >= limit:
            break
    return selected


@dataclass
class StyleOptionStats:
    """Closed-enum Bayesian utility counters for one personal style option."""

    dimension: str
    option_key: str
    weighted_pos: float = 0.0
    weighted_neg: float = 0.0
    covered: int = 0
    neutral: int = 0
    updated_at: str = ""
    last_positive_at: str = ""
    last_attributed_by_outcome: dict[str, str] = field(default_factory=dict)

    def to_meta(self) -> dict[str, Any]:
        return {
            "weighted_pos": round(self.weighted_pos, 4),
            "weighted_neg": round(self.weighted_neg, 4),
            "covered": self.covered,
            "neutral": self.neutral,
            "last_positive_at": self.last_positive_at,
            "last_attributed_by_outcome": dict(self.last_attributed_by_outcome),
        }


class PersonalStylePlaybook:
    """Owner-isolated 4-dimension closed-enum Bayesian style playbook (zero plaintext)."""

    def __init__(self) -> None:
        self._owners: dict[str, dict[str, dict[str, StyleOptionStats]]] = {}

    @staticmethod
    def _validate_owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        return owner_id.strip()

    @staticmethod
    def _validate_dim_option(dimension: str, option_key: str) -> tuple[str, str]:
        dim = str(dimension or "").strip()
        opt = str(option_key or "").strip()
        allowed = PERSONAL_STYLE_DIMENSIONS.get(dim)
        if allowed is None:
            raise ValueError(f"Unsupported style dimension: {dim}")
        if opt not in allowed:
            raise ValueError(f"Unsupported style option {opt} for dimension {dim}")
        return dim, opt

    def _ensure_owner_dim(
        self, owner_id: str, dimension: str, *, now_iso: str = ""
    ) -> dict[str, StyleOptionStats]:
        owner_map = self._owners.setdefault(owner_id, {})
        dim_map = owner_map.get(dimension)
        if dim_map is None:
            dim_map = {
                opt: StyleOptionStats(dimension=dimension, option_key=opt, updated_at=now_iso)
                for opt in PERSONAL_STYLE_DIMENSIONS[dimension]
            }
            owner_map[dimension] = dim_map
        return dim_map

    def record_signal(
        self,
        owner_id: str,
        dimension: str,
        option_key: str,
        *,
        outcome: StyleOutcome,
        evidence: str = "user_feedback",
        now: datetime | str | None = None,
        window_days: float = 7.0,
    ) -> bool:
        uid = self._validate_owner(owner_id)
        dim, opt = self._validate_dim_option(dimension, option_key)
        if outcome not in ("helpful", "harmful", "neutral"):
            raise ValueError(f"Unsupported style outcome: {outcome}")
        weight = EVIDENCE_WEIGHTS.get(str(evidence or "").strip(), 0.0)
        if weight <= 0.0:
            raise ValueError(f"Unsupported evidence level: {evidence}")

        ref_now = _parse_utc(now) or _now_utc()
        now_iso = ref_now.isoformat()
        stats = self._ensure_owner_dim(uid, dim, now_iso=now_iso)[opt]
        if outcome in ("helpful", "harmful"):
            last_at = stats.last_attributed_by_outcome.get(outcome)
            if not should_count_attribution(last_at, now=ref_now, window_days=window_days):
                return False
        if outcome == "helpful":
            stats.weighted_pos = round(stats.weighted_pos + weight, 4)
            stats.covered += 1
            stats.last_positive_at = now_iso
            stats.last_attributed_by_outcome[outcome] = now_iso
        elif outcome == "harmful":
            stats.weighted_neg = round(stats.weighted_neg + weight, 4)
            stats.covered += 1
            stats.last_attributed_by_outcome[outcome] = now_iso
        else:
            stats.neutral += 1
        stats.updated_at = now_iso
        return True

    def export_owner_rows(self, owner_id: str) -> list[dict[str, Any]]:
        uid = self._validate_owner(owner_id)
        owner_dims = self._owners.get(uid)
        if not owner_dims:
            return []
        rows: list[dict[str, Any]] = []
        for dim in sorted(owner_dims):
            for opt in sorted(owner_dims[dim]):
                stats = owner_dims[dim][opt]
                if stats.covered == 0 and stats.neutral == 0:
                    continue
                rows.append(
                    {
                        "dimension": dim,
                        "option_key": opt,
                        "utility_meta": stats.to_meta(),
                        "updated_at": stats.updated_at,
                    }
                )
        return rows

    def format_guidance(
        self,
        owner_id: str,
        *,
        max_rules: int = 4,
        max_chars: int = _DEFAULT_STYLE_GUIDANCE_MAX_CHARS,
        now: datetime | str | None = None,
    ) -> list[str]:
        return format_personal_style_guidance(
            self.export_owner_rows(owner_id),
            max_rules=max_rules,
            max_chars=max_chars,
            now=now,
        )

    def erase_owner(self, owner_id: str) -> int:
        uid = self._validate_owner(owner_id)
        removed = self._owners.pop(uid, None)
        if not removed:
            return 0
        return sum(len(opts) for opts in removed.values())


@dataclass
class AcePlaybookRule:
    workspace_id: str
    id: str
    section: RuleSection
    content: str
    helpful: float = 1.0
    harmful: float = 0.0
    neutral: int = 0
    covered: int = 0
    created_at: str = ""
    updated_at: str = ""
    last_attributed_at: str = ""

    def __post_init__(self) -> None:
        now = _now_iso()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def validity(self, baseline: float = DEFAULT_BASELINE) -> float:
        return bayesian_validity(self.helpful, self.harmful, baseline=baseline, k=SMOOTHING_K)

    def freshness(self, *, now: datetime | None = None) -> float:
        return freshness_decay(self.updated_at, now=now, half_life_days=FRESHNESS_HALF_LIFE_DAYS)

    def utility_score(self, *, baseline: float = DEFAULT_BASELINE, now: datetime | None = None) -> float:
        return quality_score(self.validity(baseline=baseline), self.freshness(now=now))

    @property
    def score(self) -> float:
        return round(self.utility_score(), 4)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["quality_score"] = self.score
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AcePlaybookRule":
        section = str(data.get("section") or "action_strategy")
        if section not in _VALID_SECTIONS:
            section = "action_strategy"
        return cls(
            workspace_id=str(data.get("workspace_id") or ""),
            id=str(data.get("id") or f"ace_{uuid.uuid4().hex[:8]}"),
            section=section,  # type: ignore[arg-type]
            content=str(data.get("content") or "").strip(),
            helpful=float(data.get("helpful") or 0.0),
            harmful=float(data.get("harmful") or 0.0),
            neutral=int(data.get("neutral") or 0),
            covered=int(data.get("covered") or 0),
            created_at=str(data.get("created_at") or _now_iso()),
            updated_at=str(data.get("updated_at") or _now_iso()),
            last_attributed_at=str(data.get("last_attributed_at") or ""),
        )


def _section_baselines(rules: list[AcePlaybookRule]) -> dict[str, float]:
    by_sec: dict[str, list[float]] = {}
    for rule in rules:
        by_sec.setdefault(rule.section, []).append(rule.validity(DEFAULT_BASELINE))
    return {sec: float(median(vals)) for sec, vals in by_sec.items() if vals}


def _select_with_exploration(
    ranked_rules: list[AcePlaybookRule],
    *,
    limit: int,
    now: datetime | None = None,
    exploration_quota: int = EXPLORATION_QUOTA,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
) -> list[AcePlaybookRule]:
    safe_limit = max(0, int(limit))
    if not ranked_rules or safe_limit == 0:
        return []
    ref_now = _parse_utc(now) or _now_utc()
    safe_quota = min(max(0, int(exploration_quota)), safe_limit)

    isolated_flags: list[bool] = []
    unproven_flags: list[bool] = []
    for rule in ranked_rules:
        is_seed = rule.id.startswith("seed_")
        isolated = (not is_seed) and is_in_isolation(rule.created_at, now=ref_now, isolation_days=isolation_days)
        obs = max(rule.covered, int(rule.helpful + rule.harmful))
        unproven = isolated or (not is_seed and obs < EXPLORATION_THRESHOLD)
        isolated_flags.append(isolated)
        unproven_flags.append(unproven)

    chosen: list[int] = []
    chosen_set: set[int] = set()
    if safe_quota > 0:
        for idx in range(len(ranked_rules)):
            if len(chosen) >= safe_quota:
                break
            if isolated_flags[idx]:
                chosen.append(idx)
                chosen_set.add(idx)
        for idx in range(len(ranked_rules)):
            if len(chosen) >= safe_quota:
                break
            if idx not in chosen_set and unproven_flags[idx]:
                chosen.append(idx)
                chosen_set.add(idx)

    for idx in range(len(ranked_rules)):
        if len(chosen) >= safe_limit:
            break
        if idx in chosen_set or isolated_flags[idx]:
            continue
        chosen.append(idx)
        chosen_set.add(idx)

    chosen.sort()
    return [ranked_rules[idx] for idx in chosen]


class AcePlaybookBackend:
    """Storage abstraction supporting PostgreSQL, SQLite, and in-memory backends."""

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        raise NotImplementedError

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        raise NotImplementedError


class InMemoryAceBackend(AcePlaybookBackend):
    def __init__(self) -> None:
        self._store: dict[str, list[dict[str, Any]]] = {}

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        return [AcePlaybookRule.from_dict(r) for r in self._store.get(workspace_id, [])]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        self._store[workspace_id] = [r.to_dict() for r in rules]


class SqliteAceBackend(AcePlaybookBackend):
    def __init__(self, db_path: str) -> None:
        self._path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ace_playbooks (
                workspace_id TEXT PRIMARY KEY,
                rules_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        cur = self._conn.execute(
            "SELECT rules_json FROM ace_playbooks WHERE workspace_id = ?",
            (workspace_id,),
        )
        row = cur.fetchone()
        if not row:
            return []
        raw = json.loads(row[0])
        return [AcePlaybookRule.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        payload = json.dumps([r.to_dict() for r in rules], ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO ace_playbooks (workspace_id, rules_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(workspace_id) DO UPDATE SET
              rules_json = excluded.rules_json,
              updated_at = excluded.updated_at
            """,
            (workspace_id, payload, _now_iso()),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


class PostgresAceBackend(AcePlaybookBackend):
    """PostgreSQL persistence using psycopg (v3) or psycopg2 when configured."""

    def __init__(self, dsn: str, table: str = "ace_playbooks") -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", table):
            raise ValueError("Invalid table identifier")
        self._dsn = dsn
        self._table = table
        self._driver = self._import_driver()
        self._ensure_schema()

    @staticmethod
    def _import_driver():
        try:
            import psycopg  # type: ignore

            return psycopg
        except ImportError:
            try:
                import psycopg2  # type: ignore

                return psycopg2
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL DSN requires psycopg or psycopg2 installed"
                ) from exc

    def _connect(self):
        return self._driver.connect(self._dsn)

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {self._table} (
                        workspace_id TEXT PRIMARY KEY,
                        rules_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                    """
                )
            conn.commit()

    def load_rules(self, workspace_id: str) -> list[AcePlaybookRule]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT rules_json FROM {self._table} WHERE workspace_id = %s",
                    (workspace_id,),
                )
                row = cur.fetchone()
        if not row or not row[0]:
            return []
        raw = row[0] if isinstance(row[0], list) else json.loads(row[0])
        return [AcePlaybookRule.from_dict(item) for item in raw if isinstance(item, dict)]

    def save_rules(self, workspace_id: str, rules: list[AcePlaybookRule]) -> None:
        payload = json.dumps([r.to_dict() for r in rules], ensure_ascii=False)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO {self._table} (workspace_id, rules_json, updated_at)
                    VALUES (%s, %s::jsonb, now())
                    ON CONFLICT (workspace_id) DO UPDATE SET
                      rules_json = excluded.rules_json,
                      updated_at = now()
                    """,
                    (workspace_id, payload),
                )
            conn.commit()


def create_backend_from_dsn(dsn: str | None = None) -> AcePlaybookBackend:
    raw = (dsn if dsn is not None else os.environ.get("ACE_PG_DSN", "")).strip()
    if not raw or raw == "memory://":
        return InMemoryAceBackend()
    if raw.startswith("sqlite:///"):
        return SqliteAceBackend(raw[len("sqlite:///") :])
    if raw == "sqlite:///:memory:":
        return SqliteAceBackend(":memory:")
    if raw.startswith(("postgresql://", "postgres://")):
        return PostgresAceBackend(raw)
    raise ValueError(f"Unsupported ACE_PG_DSN scheme: {raw.split(':', 1)[0]}")


class AcePlaybookService:
    """Core Bayesian-utility ACE operations exposed via MCP tools."""

    def __init__(self, backend: AcePlaybookBackend, *, max_rules: int = 24) -> None:
        self._backend = backend
        self._max_rules = max_rules

    @staticmethod
    def _seed_defaults(workspace_id: str) -> list[AcePlaybookRule]:
        now = _now_iso()
        return [
            AcePlaybookRule(
                workspace_id=workspace_id,
                id=f"seed_{idx}",
                section=section,
                content=content,
                helpful=1.0,
                harmful=0.0,
                neutral=0,
                covered=5,
                created_at=now,
                updated_at=now,
            )
            for idx, (section, content) in enumerate(DEFAULT_SEED_RULES, start=1)
        ]

    def _ensure_loaded(self, workspace_id: str) -> list[AcePlaybookRule]:
        ws = workspace_id.strip()
        if not ws:
            raise ValueError("workspace_id must not be empty")
        rules = self._backend.load_rules(ws)
        if not rules:
            rules = self._seed_defaults(ws)
            self._backend.save_rules(ws, rules)
        return rules

    def load_ace_playbook(
        self,
        *,
        workspace_id: str,
        limit: int = 8,
        exploration_quota: int = EXPLORATION_QUOTA,
        now: str | None = None,
    ) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        ref_now = _parse_utc(now) or _now_utc()
        baselines = _section_baselines(rules)
        active = [r for r in rules if (r.harmful - r.helpful) < 3.0]
        active.sort(
            key=lambda r: (
                r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                r.updated_at,
            ),
            reverse=True,
        )
        safe_limit = max(1, min(int(limit), 32))
        selected = _select_with_exploration(
            active,
            limit=safe_limit,
            now=ref_now,
            exploration_quota=exploration_quota,
        )
        return {
            "workspace_id": workspace_id,
            "total_rules": len(rules),
            "scoring_model": "bayesian_freshness_v1",
            "active_rules": [
                {
                    **r.to_dict(),
                    "validity": round(r.validity(baselines.get(r.section, DEFAULT_BASELINE)), 4),
                    "freshness": round(r.freshness(now=ref_now), 4),
                    "quality_score": round(
                        r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                        4,
                    ),
                }
                for r in selected
            ],
        }

    def record_playbook_feedback(
        self,
        *,
        workspace_id: str,
        vote: Vote,
        applied_rule_ids: list[str] | None = None,
        distilled_rule: dict[str, Any] | None = None,
        evidence_level: str = "user_feedback",
        enforce_debounce: bool = False,
        debounce_days: float = 7.0,
        now: str | None = None,
    ) -> dict[str, Any]:
        if vote not in ("helpful", "not_helpful", "not_now"):
            raise ValueError(f"Unsupported vote: {vote}")
        weight = EVIDENCE_WEIGHTS.get(str(evidence_level or "user_feedback").strip(), 1.0)
        rules = self._ensure_loaded(workspace_id)
        ref_now = _parse_utc(now) or _now_utc()
        now_iso = ref_now.isoformat()
        target_ids = set(applied_rule_ids or [])
        updated_ids: list[str] = []
        debounced_ids: list[str] = []

        for rule in rules:
            if rule.id not in target_ids:
                continue
            if enforce_debounce and not should_count_attribution(
                rule.last_attributed_at, now=ref_now, window_days=debounce_days
            ):
                debounced_ids.append(rule.id)
                continue
            if vote == "helpful":
                rule.helpful = round(rule.helpful + weight, 4)
            elif vote == "not_helpful":
                rule.harmful = round(rule.harmful + weight, 4)
            else:
                rule.neutral += 1
            rule.covered += 1
            rule.updated_at = now_iso
            rule.last_attributed_at = now_iso
            updated_ids.append(rule.id)

        added_rule: dict[str, Any] | None = None
        if isinstance(distilled_rule, dict):
            content = str(distilled_rule.get("content") or "").strip()[:120]
            section = str(distilled_rule.get("section") or "action_strategy")
            if section not in _VALID_SECTIONS:
                section = "action_strategy"
            if len(content) >= 8 and not _is_near_duplicate(content, [r.content for r in rules]):
                new_rule = AcePlaybookRule(
                    workspace_id=workspace_id,
                    id=f"ace_{uuid.uuid4().hex[:8]}",
                    section=section,  # type: ignore[arg-type]
                    content=content,
                    helpful=1.0,
                    harmful=0.0,
                    neutral=0,
                    covered=1,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
                rules.append(new_rule)
                added_rule = new_rule.to_dict()

        if len(rules) > self._max_rules:
            baselines = _section_baselines(rules)
            rules.sort(
                key=lambda r: (
                    r.id.startswith("seed_"),
                    r.utility_score(baseline=baselines.get(r.section, DEFAULT_BASELINE), now=ref_now),
                    r.updated_at,
                ),
                reverse=True,
            )
            rules = rules[: self._max_rules]

        self._backend.save_rules(workspace_id, rules)
        return {
            "workspace_id": workspace_id,
            "vote": vote,
            "evidence_weight": weight,
            "updated_rule_ids": updated_ids,
            "debounced_rule_ids": debounced_ids,
            "distilled_rule": added_rule,
            "total_rules": len(rules),
        }

    def prune_harmful_rules(self, *, workspace_id: str, threshold: float = 3.0) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        kept = [r for r in rules if r.id.startswith("seed_") or (r.harmful - r.helpful) < float(threshold)]
        pruned_ids = [r.id for r in rules if r not in kept]
        if pruned_ids:
            self._backend.save_rules(workspace_id, kept)
        return {
            "workspace_id": workspace_id,
            "pruned_rule_ids": pruned_ids,
            "remaining_rules": len(kept),
        }

    def delete_playbook_rule(self, workspace_id: str, rule_id: str) -> dict[str, Any]:
        """Delete a single rule strictly scoped to `(workspace_id, rule_id)`.

        Never crosses workspace boundaries and does not fabricate seed rules for an
        uninitialized workspace.
        """
        ws = str(workspace_id or "").strip()
        if not ws:
            raise ValueError("workspace_id must not be empty")
        rid = str(rule_id or "").strip()
        if not rid or len(rid) > 64:
            raise ValueError("rule_id must be a non-empty string (<= 64 chars)")

        rules = self._backend.load_rules(ws)
        remaining: list[AcePlaybookRule] = []
        deleted = False
        for rule in rules:
            if not deleted and rule.id == rid and rule.workspace_id in ("", ws):
                deleted = True
                continue
            remaining.append(rule)
        if deleted:
            self._backend.save_rules(ws, remaining)
        return {
            "workspace_id": ws,
            "rule_id": rid,
            "deleted": deleted,
            "remaining_rules": len(remaining),
        }

    def export_playbook_snapshot(self, *, workspace_id: str) -> dict[str, Any]:
        rules = self._ensure_loaded(workspace_id)
        evolved = [r for r in rules if r.id.startswith("ace_")]
        baselines = _section_baselines(rules)
        return {
            "workspace_id": workspace_id,
            "scoring_model": "bayesian_freshness_v1",
            "total_rules": len(rules),
            "evolved_rules": len(evolved),
            "section_baselines": {k: round(v, 4) for k, v in sorted(baselines.items())},
            "by_section": {
                sec: sum(1 for r in rules if r.section == sec)
                for sec in sorted(_VALID_SECTIONS)
            },
        }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "load_ace_playbook",
        "description": "Load active ACE strategy rules ranked by Bayesian validity (k=2.0) + 30-day freshness decay with 7-day isolation exploration quota.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
                "exploration_quota": {"type": "integer", "minimum": 0, "maximum": 4, "default": 1},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "record_playbook_feedback",
        "description": "Apply evidence-weighted user feedback (with optional 7-day attribution debounce) to applied ACE rules and persist a deduplicated distilled rule.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "vote": {"type": "string", "enum": ["helpful", "not_helpful", "not_now"]},
                "applied_rule_ids": {"type": "array", "items": {"type": "string"}},
                "evidence_level": {
                    "type": "string",
                    "enum": ["user_feedback", "implicit_accept", "implicit_ignore", "model_only"],
                    "default": "user_feedback",
                },
                "enforce_debounce": {"type": "boolean", "default": False},
                "debounce_days": {"type": "number", "default": 7.0},
                "distilled_rule": {
                    "type": "object",
                    "properties": {
                        "section": {"type": "string", "enum": sorted(_VALID_SECTIONS)},
                        "content": {"type": "string"},
                    },
                },
            },
            "required": ["workspace_id", "vote"],
        },
    },
    {
        "name": "prune_harmful_rules",
        "description": "Prune consistently harmful non-seed rules whose (harmful - helpful) >= threshold.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "threshold": {"type": "number", "minimum": 1, "default": 3},
            },
            "required": ["workspace_id"],
        },
    },
    {
        "name": "delete_playbook_rule",
        "description": "Delete a single ACE strategy rule strictly scoped to (workspace_id, rule_id) without cross-workspace access.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string"},
                "rule_id": {"type": "string", "minLength": 1, "maxLength": 64},
            },
            "required": ["workspace_id", "rule_id"],
        },
    },
    {
        "name": "export_playbook_snapshot",
        "description": "Return a zero-PII statistical snapshot of playbook rule distribution and per-section Bayesian baselines.",
        "inputSchema": {
            "type": "object",
            "properties": {"workspace_id": {"type": "string"}},
            "required": ["workspace_id"],
        },
    },
]


class StdioMcpRouter:
    """Minimal JSON-RPC 2.0 MCP router (supports initialize, tools/list, tools/call)."""

    def __init__(self, service: AcePlaybookService) -> None:
        self._service = service

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        req_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "postgres-ace-playbook-connector", "version": VERSION},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            try:
                dispatch = {
                    "load_ace_playbook": lambda: self._service.load_ace_playbook(**args),
                    "record_playbook_feedback": lambda: self._service.record_playbook_feedback(**args),
                    "prune_harmful_rules": lambda: self._service.prune_harmful_rules(**args),
                    "delete_playbook_rule": lambda: self._service.delete_playbook_rule(**args),
                    "export_playbook_snapshot": lambda: self._service.export_playbook_snapshot(**args),
                }
                if name not in dispatch:
                    raise ValueError(f"Unknown tool: {name}")
                payload = dispatch[name]()
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def main() -> int:
    service = AcePlaybookService(create_backend_from_dsn())
    router = StdioMcpRouter(service)
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            request = json.loads(text)
        except json.JSONDecodeError:
            continue
        response = router.handle_message(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
