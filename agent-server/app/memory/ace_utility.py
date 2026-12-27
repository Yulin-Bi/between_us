"""Bayesian utility engine for ACE advice playbooks and Mango personal interaction styles.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/experience.py (EVIDENCE_WEIGHTS, validity, freshness, quality_score,
  compute_baseline, ATTRIBUTION_WINDOW_DAYS, EXPLORATION_THRESHOLD, EXPLORATION_QUOTA,
  ISOLATION_PERIOD_DAYS)
- jiuwen_memory/construction/experience.py (owner-scoped erasure callback discipline)
- jiuwen_memory/retrieval/selector_impl/experience_selector.py (isolation period & exploration quota)

知间 privacy & architecture invariants:
- Strictly zero plaintext storage or outbound disclosure: only closed-enum dimensions,
  option keys, numeric counters, and ISO timestamps are kept in utility state.
- `PersonalStylePlaybook` enforces hard `owner_id` isolation (zero cross-user sharing)
  and provides `make_erasure_callback()` for immediate deletion on account erasure.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from statistics import median
from typing import Any, Literal, TypeVar

from app.rails.credential_guard import has_credentials

T = TypeVar("T")

# ============================================================================
# Bayesian utility parameters (aligned with openJiuwen/agent-memory @ 69f6442)
# ============================================================================

EVIDENCE_USER_FEEDBACK = "user_feedback"
EVIDENCE_IMPLICIT_ACCEPT = "implicit_accept"
EVIDENCE_IMPLICIT_IGNORE = "implicit_ignore"
EVIDENCE_MODEL_ONLY = "model_only"

EVIDENCE_WEIGHTS: dict[str, float] = {
    EVIDENCE_USER_FEEDBACK: 1.0,
    EVIDENCE_IMPLICIT_ACCEPT: 0.7,
    EVIDENCE_IMPLICIT_IGNORE: 0.5,
    EVIDENCE_MODEL_ONLY: 0.4,
}

SMOOTHING_K = 2.0
DEFAULT_BASELINE = 0.5
FRESHNESS_HALF_LIFE_DAYS = 30.0
QUALITY_VALIDITY_WEIGHT = 0.7
QUALITY_FRESHNESS_WEIGHT = 0.3
ATTRIBUTION_WINDOW_DAYS = 7.0
ISOLATION_PERIOD_DAYS = 7.0
EXPLORATION_THRESHOLD = 5
EXPLORATION_QUOTA = 1

StyleDimension = Literal["verbosity", "empathy_ratio", "recap_tone", "proactive_timing"]
StyleOutcome = Literal["helpful", "harmful", "neutral"]

# Closed-enum interaction style dimensions for personal assistant Mango.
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

_STYLE_OPTION_GUIDANCE: dict[str, dict[str, str]] = {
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
_MAX_STYLE_GUIDANCE_CHARS = 80
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_INTERNAL_STYLE_META_RE = re.compile(
    r"authorization_snapshot|memory_snapshot|source_revisions|service_role|p_token|"
    r"utility_meta|owner_id|workspace_id|personal_style_playbooks",
    re.IGNORECASE,
)


def _extract_style_utility(
    row: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[float, float, bool]:
    """Return `(rank_score, validity_score, eligible)` for a personal style playbook row."""
    raw_score = row.get("utility_score")
    meta = row.get("utility_meta") if isinstance(row.get("utility_meta"), Mapping) else {}
    fresh_ref = meta.get("last_positive_at") or row.get("last_positive_at") or row.get("updated_at")
    fresh = freshness_decay(fresh_ref, now=now, half_life_days=FRESHNESS_HALF_LIFE_DAYS)

    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        val = float(raw_score)
        if not math.isfinite(val) or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, 0.0, False
        rank = quality_score(min(1.0, max(0.0, val)), fresh)
        return rank, val, True

    if "weighted_pos" in meta or "weighted_neg" in meta:
        pos_raw = meta.get("weighted_pos", 0.0)
        neg_raw = meta.get("weighted_neg", 0.0)
        pos = max(0.0, float(pos_raw or 0.0)) if isinstance(pos_raw, (int, float)) and not isinstance(pos_raw, bool) else 0.0
        neg = max(0.0, float(neg_raw or 0.0)) if isinstance(neg_raw, (int, float)) and not isinstance(neg_raw, bool) else 0.0
        val = bayesian_validity(pos, neg, baseline=DEFAULT_BASELINE)
        if neg > pos or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, val, False
        return quality_score(val, fresh), val, True

    if "helpful" in row or "harmful" in row:
        pos_raw = row.get("helpful", 0)
        neg_raw = row.get("harmful", 0)
        pos = max(0.0, float(pos_raw or 0)) if isinstance(pos_raw, (int, float)) and not isinstance(pos_raw, bool) else 0.0
        neg = max(0.0, float(neg_raw or 0)) if isinstance(neg_raw, (int, float)) and not isinstance(neg_raw, bool) else 0.0
        val = bayesian_validity(pos, neg, baseline=DEFAULT_BASELINE)
        if neg > pos or val < _MIN_STYLE_GUIDANCE_UTILITY:
            return 0.0, val, False
        return quality_score(val, fresh), val, True

    val = DEFAULT_BASELINE
    return quality_score(val, fresh), val, True


def format_personal_style_guidance(
    rules: Sequence[Mapping[str, Any]] | None,
    *,
    max_rules: int = 4,
    now: datetime | None = None,
) -> list[str]:
    """Format owner-isolated style playbook rows into safe, concise Chinese guidance strings.

    Supports both:
    - Closed-enum rows from `private.personal_style_playbooks` / `get_personal_style_playbook`
      (`dimension`, `option_key`, `utility_meta`, `updated_at`), and
    - Rule dicts with explicit `content` plus `utility_score` or `helpful`/`harmful`.

    Filters out low-utility, blank, credential-bearing, UUID-bearing, and internal-metadata
    items, ranks by utility descending, and returns at most `max_rules` strings (`<= 80` chars
    each, zero IDs) safe for solo Mango chat, recap, and Mango proactive care.
    """
    limit = max(0, int(max_rules))
    if not rules or limit == 0:
        return []

    # `(rank_score, raw_utility, negative_index, enum_dimension_or_none, guidance_text)`
    candidates: list[tuple[float, float, int, str | None, str]] = []
    for idx, row in enumerate(rules):
        if not isinstance(row, Mapping):
            continue
        rank_score, raw_utility, eligible = _extract_style_utility(row, now=now)
        if not eligible:
            continue

        dim = str(row.get("dimension") or "").strip()
        raw_content = row.get("content")
        enum_dim: str | None = None

        if isinstance(raw_content, str) and raw_content.strip():
            text = re.sub(r"\s+", " ", _CONTROL_CHAR_RE.sub("", raw_content)).strip()
            if not text:
                continue
            if _UUID_RE.search(text) or _INTERNAL_STYLE_META_RE.search(text) or has_credentials(text):
                continue
            if len(text) > _MAX_STYLE_GUIDANCE_CHARS:
                text = text[: _MAX_STYLE_GUIDANCE_CHARS - 1].rstrip() + "…"
        else:
            opt = str(row.get("option_key") or "").strip()
            mapped = _STYLE_OPTION_GUIDANCE.get(dim, {}).get(opt)
            if not mapped:
                continue
            text = mapped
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
        except ValueError:
            return None
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return None


def evidence_weight(evidence_level: str) -> float:
    """Return the reliability weight for an evidence tier (0.0 for unknown tiers)."""
    return float(EVIDENCE_WEIGHTS.get(str(evidence_level or "").strip(), 0.0))


def bayesian_validity(
    pos: float,
    neg: float,
    baseline: float = DEFAULT_BASELINE,
    k: float = SMOOTHING_K,
) -> float:
    """Bayesian prior-smoothed rule validity in `[0.0, 1.0]`.

    Formula: `(pos + k * baseline) / (pos + neg + k)`
    - Under zero observations (`pos = neg = 0`), degenerates cleanly to `baseline`.
    - Prevents 1-2 noisy votes from swinging a new rule to 0.0 or 1.0.
    """
    safe_pos = max(0.0, float(pos)) if math.isfinite(float(pos)) else 0.0
    safe_neg = max(0.0, float(neg)) if math.isfinite(float(neg)) else 0.0
    safe_base = min(1.0, max(0.0, float(baseline)))
    safe_k = max(1e-6, float(k))
    val = (safe_pos + safe_k * safe_base) / (safe_pos + safe_neg + safe_k)
    return min(1.0, max(0.0, val))


def compute_category_baseline(
    validities: Sequence[float],
    *,
    default: float = DEFAULT_BASELINE,
) -> float:
    """Return the median validity for a rule category, or `default` on cold start."""
    finite = [min(1.0, max(0.0, float(v))) for v in validities if isinstance(v, (int, float)) and math.isfinite(v)]
    if not finite:
        return float(default)
    return float(median(finite))


def compute_category_baselines(
    validities_by_category: Mapping[str, Sequence[float]],
    *,
    default: float = DEFAULT_BASELINE,
) -> dict[str, float]:
    """Compute per-category median validity baselines."""
    return {
        str(cat): compute_category_baseline(vals, default=default)
        for cat, vals in validities_by_category.items()
        if str(cat).strip()
    }


def freshness_decay(
    updated_at: datetime | str | None,
    *,
    now: datetime | None = None,
    half_life_days: float = FRESHNESS_HALF_LIFE_DAYS,
) -> float:
    """Exponential freshness decay `2^(-days / half_life_days)` in `(0.0, 1.0]`.

    Missing or unparseable timestamps return `1.0` (aligned with `common/experience.py:freshness`).
    """
    dt = _parse_utc(updated_at)
    if dt is None:
        return 1.0
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
    hl = max(1e-3, float(half_life_days))
    return float(2.0 ** (-days / hl))


def quality_score(validity: float, freshness: float) -> float:
    """Combined quality score `0.7 * validity + 0.3 * freshness`."""
    safe_val = min(1.0, max(0.0, float(validity)))
    safe_fresh = min(1.0, max(0.0, float(freshness)))
    return QUALITY_VALIDITY_WEIGHT * safe_val + QUALITY_FRESHNESS_WEIGHT * safe_fresh


def should_count_attribution(
    last_attributed_at: datetime | str | None,
    now: datetime | None = None,
    window_days: float = ATTRIBUTION_WINDOW_DAYS,
) -> bool:
    """7-day same-author debounce gate preventing rapid repeated clicks from skewing weights.

    - Returns `True` when `last_attributed_at` is absent/empty or `gap_days >= window_days`.
    - Returns `False` when an attribution already occurred inside the debounce window
      (or when `last_attributed_at` is unparseable, failing conservative).
    """
    if last_attributed_at is None or (isinstance(last_attributed_at, str) and not last_attributed_at.strip()):
        return True
    prev = _parse_utc(last_attributed_at)
    if prev is None:
        return False
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    gap_days = (ref_now - prev).total_seconds() / 86400.0
    return gap_days >= float(window_days)


def is_in_isolation(
    created_at: datetime | str | None,
    *,
    now: datetime | None = None,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
) -> bool:
    """True when a rule is younger than `isolation_days` (default 7 days).

    Missing `created_at` is treated as graduated (not permanently locked out).
    """
    created = _parse_utc(created_at)
    if created is None:
        return False
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    age_days = max(0.0, (ref_now - created).total_seconds() / 86400.0)
    return age_days < float(isolation_days)


def _default_get_created_at(item: Any) -> datetime | str | None:
    if isinstance(item, Mapping):
        return item.get("created_at")
    return getattr(item, "created_at", None)


def _default_get_covered(item: Any) -> int:
    if isinstance(item, Mapping):
        if "covered" in item and isinstance(item["covered"], (int, float)):
            return int(item["covered"])
        meta = item.get("utility_meta")
        if isinstance(meta, Mapping) and isinstance(meta.get("covered"), (int, float)):
            return int(meta["covered"])
        return int(item.get("helpful", 0) or 0) + int(item.get("harmful", 0) or 0)
    if hasattr(item, "covered"):
        return int(getattr(item, "covered", 0) or 0)
    return int(getattr(item, "helpful", 0) or 0) + int(getattr(item, "harmful", 0) or 0)


def select_with_exploration(
    ranked_rules: Sequence[T],
    *,
    limit: int = 8,
    now: datetime | None = None,
    exploration_quota: int = EXPLORATION_QUOTA,
    isolation_days: float = ISOLATION_PERIOD_DAYS,
    exploration_threshold: int = EXPLORATION_THRESHOLD,
    get_created_at: Callable[[T], datetime | str | None] | None = None,
    get_covered: Callable[[T], int] | None = None,
    is_exempt_from_isolation: Callable[[T], bool] | None = None,
) -> list[T]:
    """Select up to `limit` rules combining 7-day isolation protection with an exploration quota.

    Input `ranked_rules` must already be ordered from highest to lowest quality score.
    - Rules inside the 7-day isolation period (unless exempted by `is_exempt_from_isolation`)
      can ONLY be admitted via `exploration_quota` slots.
    - Unproven rules (`covered < exploration_threshold` or isolated) compete for up to
      `exploration_quota` reserved slot(s), ensuring new strategies get fair trial exposure
      without flooding the playbook.
    - Remaining slots up to `limit` are filled with proven / non-isolated rules in rank order.
    """
    safe_limit = max(0, int(limit))
    if not ranked_rules or safe_limit == 0:
        return []

    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    created_fn = get_created_at or _default_get_created_at
    covered_fn = get_covered or _default_get_covered
    exempt_fn = is_exempt_from_isolation or (lambda _item: False)

    safe_quota = min(max(0, int(exploration_quota)), safe_limit)

    isolated_flags: list[bool] = []
    unproven_flags: list[bool] = []
    for item in ranked_rules:
        isolated = (not exempt_fn(item)) and is_in_isolation(
            created_fn(item), now=ref_now, isolation_days=isolation_days
        )
        unproven = isolated or (covered_fn(item) < int(exploration_threshold))
        isolated_flags.append(isolated)
        unproven_flags.append(unproven)

    selected_indices: list[int] = []
    chosen_set: set[int] = set()

    # Step 1: Admit up to `exploration_quota` highest-ranked unproven candidates.
    # Prioritize genuinely isolated candidates first so exempt/graduated items (which
    # already enter via Step 2) never starve an isolated candidate out of its trial slot.
    if safe_quota > 0:
        for idx in range(len(ranked_rules)):
            if len(selected_indices) >= safe_quota:
                break
            if isolated_flags[idx]:
                selected_indices.append(idx)
                chosen_set.add(idx)
        for idx in range(len(ranked_rules)):
            if len(selected_indices) >= safe_quota:
                break
            if idx not in chosen_set and unproven_flags[idx]:
                selected_indices.append(idx)
                chosen_set.add(idx)

    # Step 2: Fill remaining slots from non-isolated candidates in descending rank order.
    for idx in range(len(ranked_rules)):
        if len(selected_indices) >= safe_limit:
            break
        if idx in chosen_set or isolated_flags[idx]:
            continue
        selected_indices.append(idx)
        chosen_set.add(idx)

    # Preserve primary rank ordering among selected items while keeping exploration slots included.
    selected_indices.sort()
    return [ranked_rules[idx] for idx in selected_indices]


# ============================================================================
# Utility metadata helper for ACE advice rules
# ============================================================================


def apply_weighted_feedback(
    meta: Mapping[str, Any] | None,
    *,
    outcome: StyleOutcome,
    evidence: str = EVIDENCE_USER_FEEDBACK,
    now: datetime | None = None,
    window_days: float = ATTRIBUTION_WINDOW_DAYS,
    base_pos: float = 0.0,
    base_neg: float = 0.0,
) -> tuple[dict[str, Any], bool]:
    """Apply a debounced, evidence-weighted feedback signal to a rule's `utility_meta`.

    Returns `(updated_meta, counted)`. When debounced inside `window_days`, returns
    `(copy_of_meta, False)` so weights are not inflated by repeated rapid clicks.
    """
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    now_iso = ref_now.isoformat()
    state = dict(meta) if isinstance(meta, Mapping) else {}

    last_by_outcome = dict(state.get("last_attributed_by_outcome") or {})
    if outcome in ("helpful", "harmful"):
        last_at = last_by_outcome.get(outcome)
        if not should_count_attribution(last_at, ref_now, window_days=window_days):
            return state, False

    weight = evidence_weight(evidence)
    if weight <= 0.0:
        return state, False

    weighted_pos = float(state.get("weighted_pos", base_pos))
    weighted_neg = float(state.get("weighted_neg", base_neg))
    covered = int(state.get("covered", 0))
    neutral = int(state.get("neutral", 0))

    if outcome == "helpful":
        weighted_pos = round(weighted_pos + weight, 4)
        covered += 1
        last_by_outcome[outcome] = now_iso
        state["last_positive_at"] = now_iso
    elif outcome == "harmful":
        weighted_neg = round(weighted_neg + weight, 4)
        covered += 1
        last_by_outcome[outcome] = now_iso
    else:
        neutral += 1

    state["weighted_pos"] = weighted_pos
    state["weighted_neg"] = weighted_neg
    state["covered"] = covered
    state["neutral"] = neutral
    state["last_attributed_at"] = now_iso
    state["last_attributed_by_outcome"] = last_by_outcome
    state["last_evidence"] = evidence
    return state, True


# ============================================================================
# Mango personal interaction style playbook (strictly owner_id isolated)
# ============================================================================


@dataclass
class StyleOptionStats:
    """Closed-enum utility statistics for one Mango style option of one owner."""

    dimension: str
    option_key: str
    weighted_pos: float = 0.0
    weighted_neg: float = 0.0
    covered: int = 0
    neutral: int = 0
    created_at: str = ""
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


@dataclass(frozen=True, slots=True)
class StyleOptionRank:
    """Ranked output for one Mango style option (zero plaintext)."""

    dimension: str
    option_key: str
    validity: float
    freshness: float
    quality: float
    covered: int


class PersonalStylePlaybook:
    """Owner-isolated Bayesian utility playbook for Mango personal interaction styles.

    Strictly maintains 4 closed-enum dimensions (`verbosity`, `empathy_ratio`,
    `recap_tone`, `proactive_timing`) partitioned by `owner_id`:
    - Zero cross-user sharing or leakage.
    - Zero plaintext storage or outbound disclosure.
    - Supports `make_erasure_callback()` aligned with `construction/experience.py`.
    """

    def __init__(self) -> None:
        # owner_id -> dimension -> option_key -> StyleOptionStats
        self._owners: dict[str, dict[str, dict[str, StyleOptionStats]]] = {}

    @staticmethod
    def _validate_owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("INVALID_OWNER_ID")
        return owner_id.strip()

    @staticmethod
    def _validate_dim_option(dimension: str, option_key: str) -> tuple[str, str]:
        dim = str(dimension or "").strip()
        opt = str(option_key or "").strip()
        allowed = PERSONAL_STYLE_DIMENSIONS.get(dim)
        if allowed is None:
            raise ValueError(f"INVALID_STYLE_DIMENSION:{dim}")
        if opt not in allowed:
            raise ValueError(f"INVALID_STYLE_OPTION:{dim}:{opt}")
        return dim, opt

    def _ensure_owner_dim(
        self, owner_id: str, dimension: str, *, now_iso: str = ""
    ) -> dict[str, StyleOptionStats]:
        owner_map = self._owners.setdefault(owner_id, {})
        dim_map = owner_map.get(dimension)
        if dim_map is None:
            dim_map = {
                opt: StyleOptionStats(
                    dimension=dimension,
                    option_key=opt,
                    created_at="",  # Built-in closed enum options start graduated (not locked in isolation).
                    updated_at=now_iso,
                )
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
        evidence: str = EVIDENCE_USER_FEEDBACK,
        now: datetime | None = None,
        window_days: float = ATTRIBUTION_WINDOW_DAYS,
    ) -> bool:
        """Record a debounced, evidence-weighted interaction style signal for `owner_id` only."""
        uid = self._validate_owner(owner_id)
        dim, opt = self._validate_dim_option(dimension, option_key)
        if outcome not in ("helpful", "harmful", "neutral"):
            raise ValueError("INVALID_STYLE_OUTCOME")
        if evidence not in EVIDENCE_WEIGHTS:
            raise ValueError("INVALID_EVIDENCE_LEVEL")

        ref_now = _parse_utc(now) or datetime.now(timezone.utc)
        now_iso = ref_now.isoformat()
        dim_map = self._ensure_owner_dim(uid, dim, now_iso=now_iso)
        stats = dim_map[opt]

        updated, counted = apply_weighted_feedback(
            stats.to_meta(),
            outcome=outcome,
            evidence=evidence,
            now=ref_now,
            window_days=window_days,
            base_pos=stats.weighted_pos,
            base_neg=stats.weighted_neg,
        )
        if not counted:
            return False

        stats.weighted_pos = float(updated["weighted_pos"])
        stats.weighted_neg = float(updated["weighted_neg"])
        stats.covered = int(updated["covered"])
        stats.neutral = int(updated["neutral"])
        stats.last_positive_at = str(updated.get("last_positive_at") or stats.last_positive_at)
        stats.last_attributed_by_outcome = dict(updated.get("last_attributed_by_outcome") or {})
        stats.updated_at = now_iso
        return True

    def rank_dimension(
        self,
        owner_id: str,
        dimension: str,
        *,
        now: datetime | None = None,
        limit: int | None = None,
        exploration_quota: int = EXPLORATION_QUOTA,
    ) -> list[StyleOptionRank]:
        """Rank closed-enum options for `owner_id` on `dimension` using Bayesian quality score."""
        uid = self._validate_owner(owner_id)
        dim = str(dimension or "").strip()
        if dim not in PERSONAL_STYLE_DIMENSIONS:
            raise ValueError(f"INVALID_STYLE_DIMENSION:{dim}")

        ref_now = _parse_utc(now) or datetime.now(timezone.utc)
        owner_dims = self._owners.get(uid, {})
        dim_map = owner_dims.get(dim)

        options = PERSONAL_STYLE_DIMENSIONS[dim]
        if not dim_map:
            # Cold start: deterministic default option first, neutral baseline validity.
            default_opt = _DEFAULT_STYLE_OPTION[dim]
            ordered_opts = sorted(options, key=lambda o: (0 if o == default_opt else 1, o))
            cold = [
                StyleOptionRank(
                    dimension=dim,
                    option_key=o,
                    validity=DEFAULT_BASELINE,
                    freshness=1.0,
                    quality=quality_score(DEFAULT_BASELINE, 1.0),
                    covered=0,
                )
                for o in ordered_opts
            ]
            return cold[:limit] if limit is not None else cold

        # First pass: compute raw validities under neutral prior to derive dimension median baseline.
        raw_validities = [
            bayesian_validity(stats.weighted_pos, stats.weighted_neg, baseline=DEFAULT_BASELINE)
            for stats in dim_map.values()
            if stats.covered > 0
        ]
        baseline = compute_category_baseline(raw_validities, default=DEFAULT_BASELINE)

        default_opt = _DEFAULT_STYLE_OPTION[dim]
        scored: list[tuple[StyleOptionRank, StyleOptionStats]] = []
        for opt in options:
            stats = dim_map.get(opt) or StyleOptionStats(dimension=dim, option_key=opt)
            val = bayesian_validity(stats.weighted_pos, stats.weighted_neg, baseline=baseline)
            fresh_ref = stats.last_positive_at or stats.updated_at or None
            fresh = freshness_decay(fresh_ref, now=ref_now, half_life_days=FRESHNESS_HALF_LIFE_DAYS)
            q = quality_score(val, fresh)
            scored.append(
                (
                    StyleOptionRank(
                        dimension=dim,
                        option_key=opt,
                        validity=round(val, 6),
                        freshness=round(fresh, 6),
                        quality=round(q, 6),
                        covered=stats.covered,
                    ),
                    stats,
                )
            )

        scored.sort(
            key=lambda pair: (
                pair[0].quality,
                pair[0].validity,
                1 if pair[0].option_key == default_opt else 0,
                pair[0].option_key,
            ),
            reverse=True,
        )
        ranked_only = [pair[0] for pair in scored]
        stats_by_opt = {pair[0].option_key: pair[1] for pair in scored}
        eff_limit = len(ranked_only) if limit is None else max(0, int(limit))
        return select_with_exploration(
            ranked_only,
            limit=eff_limit,
            now=ref_now,
            exploration_quota=exploration_quota,
            get_created_at=lambda r: stats_by_opt[r.option_key].created_at,
            get_covered=lambda r: r.covered,
            is_exempt_from_isolation=lambda r: not bool(stats_by_opt[r.option_key].created_at),
        )

    def preferred_profile(
        self,
        owner_id: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Return the top closed-enum option for each of the 4 dimensions for `owner_id`."""
        uid = self._validate_owner(owner_id)
        return {
            dim: self.rank_dimension(uid, dim, now=now, limit=1)[0].option_key
            for dim in PERSONAL_STYLE_DIMENSIONS
        }

    def export_owner_rows(self, owner_id: str) -> list[dict[str, Any]]:
        """Serialize `owner_id`'s closed-enum utility rows for `private.personal_style_playbooks`."""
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

    def load_owner_rows(self, owner_id: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """Hydrate `owner_id`'s closed-enum utility rows from DB (`get_personal_style_playbook`)."""
        uid = self._validate_owner(owner_id)
        for row in rows or []:
            if not isinstance(row, Mapping):
                continue
            dim = str(row.get("dimension") or "").strip()
            opt = str(row.get("option_key") or "").strip()
            if dim not in PERSONAL_STYLE_DIMENSIONS or opt not in PERSONAL_STYLE_DIMENSIONS[dim]:
                continue
            meta = row.get("utility_meta") if isinstance(row.get("utility_meta"), Mapping) else {}
            dim_map = self._ensure_owner_dim(uid, dim)
            stats = dim_map[opt]
            stats.weighted_pos = max(0.0, float(meta.get("weighted_pos", 0.0) or 0.0))
            stats.weighted_neg = max(0.0, float(meta.get("weighted_neg", 0.0) or 0.0))
            stats.covered = max(0, int(meta.get("covered", 0) or 0))
            stats.neutral = max(0, int(meta.get("neutral", 0) or 0))
            stats.last_positive_at = str(meta.get("last_positive_at") or "")
            raw_last = meta.get("last_attributed_by_outcome")
            stats.last_attributed_by_outcome = (
                {str(k): str(v) for k, v in raw_last.items()} if isinstance(raw_last, Mapping) else {}
            )
            stats.updated_at = str(row.get("updated_at") or "")

    def erase_owner(self, owner_id: str) -> int:
        """Immediately erase all style utility state for `owner_id`. Returns erased option count."""
        uid = self._validate_owner(owner_id)
        removed = self._owners.pop(uid, None)
        if not removed:
            return 0
        return sum(len(opts) for opts in removed.values())

    def make_erasure_callback(self) -> Callable[[str], int]:
        """Return an owner-erasure callback for account deletion / space exit hooks."""

        def _erase(owner_id: str) -> int:
            return self.erase_owner(owner_id)

        return _erase
