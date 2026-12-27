"""Discrete importance category mapping, memory tier derivation, and tiered recency decay.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/construction/common.py (discrete importance categories -> config table lookup)
- jiuwen_memory/common/type_def/memory.py (MemoryTier, ImportanceCategory)

Design for 知间:
- LLMs classify memories into discrete categories (`identity`, `rule`, `preference`, `relation`,
  `knowledge`, `default`, `transient`) instead of noisy floating-point self-scores; numeric priors
  and half-life decay schedules are deterministically looked up from tables.
- Durable identity/rule memories decay slowly with a high retention floor (365d, floor 0.85),
  preferences/relations use medium half-life (120d, floor 0.60), general knowledge/default uses
  the baseline (45d, floor 0.25), and transient states decay quickly (14d, floor 0.15).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

# Discrete importance category -> [0, 1] prior weight.
IMPORTANCE_CATEGORY_SCORES: dict[str, float] = {
    "identity": 0.95,
    "rule": 0.90,
    "preference": 0.80,
    "relation": 0.75,
    "knowledge": 0.65,
    "default": 0.50,
    "transient": 0.30,
}

VALID_IMPORTANCE_CATEGORIES: frozenset[str] = frozenset(IMPORTANCE_CATEGORY_SCORES)
VALID_MEMORY_TIERS: frozenset[str] = frozenset({"core", "episodic", "semantic", "procedural"})


@dataclass(frozen=True, slots=True)
class DecayProfile:
    """Exponential half-life (days) and minimum salience retention floor."""

    half_life_days: float
    floor: float


IMPORTANCE_DECAY_PROFILES: dict[str, DecayProfile] = {
    "identity": DecayProfile(half_life_days=365.0, floor=0.85),
    "rule": DecayProfile(half_life_days=365.0, floor=0.85),
    "preference": DecayProfile(half_life_days=120.0, floor=0.60),
    "relation": DecayProfile(half_life_days=120.0, floor=0.60),
    "knowledge": DecayProfile(half_life_days=45.0, floor=0.25),
    "default": DecayProfile(half_life_days=45.0, floor=0.25),
    "transient": DecayProfile(half_life_days=14.0, floor=0.15),
}

_DEFAULT_PROFILE = IMPORTANCE_DECAY_PROFILES["default"]


def normalize_importance_category(raw: Any) -> str | None:
    """Return a canonical lowercase importance category or `None` if unrecognized."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return cleaned if cleaned in VALID_IMPORTANCE_CATEGORIES else None


def normalize_memory_tier(raw: Any) -> str | None:
    """Return a canonical lowercase memory tier or `None` if unrecognized."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return cleaned if cleaned in VALID_MEMORY_TIERS else None


def importance_score_for_category(category: str | None) -> float:
    """Look up deterministic `[0, 1]` importance weight for a discrete category."""
    norm = normalize_importance_category(category)
    if norm is None:
        return IMPORTANCE_CATEGORY_SCORES["default"]
    return IMPORTANCE_CATEGORY_SCORES[norm]


def derive_importance_category(
    *,
    memory_type: str | None = None,
    domain: str | None = None,
    explicit: Any = None,
    field_name: str | None = None,
    context_tag: str | None = None,
) -> str:
    """Deterministically resolve a valid `importance_category` from explicit or ledger metadata."""
    valid_explicit = normalize_importance_category(explicit)
    if valid_explicit is not None:
        return valid_explicit

    field = (field_name or "").strip().lower()
    dom = (domain or "").strip().lower()
    mtype = (memory_type or "").strip().lower()
    tag = (context_tag or "").strip().lower()

    if field == "avoid":
        return "rule"
    if dom == "personal_preference" or field in ("care", "conflict", "tone", "focus"):
        return "preference"
    if mtype in ("preference", "profile", "user_preference", "habit_pattern"):
        return "preference"
    if dom in ("shared_fact", "shared_ltm") or mtype in ("shared_fact", "relationship_style") or tag == "communication":
        return "relation"
    if mtype in ("life_goal", "goal") or tag == "goal":
        return "knowledge"
    if tag == "care":
        return "preference"
    return "default"


def derive_memory_tier(
    *,
    memory_type: str | None = None,
    domain: str | None = None,
    explicit: Any = None,
    field_name: str | None = None,
    context_tag: str | None = None,
) -> str:
    """Deterministically resolve a valid `memory_tier` (`core|episodic|semantic|procedural`)."""
    valid_explicit = normalize_memory_tier(explicit)
    if valid_explicit is not None:
        return valid_explicit

    field = (field_name or "").strip().lower()
    dom = (domain or "").strip().lower()
    mtype = (memory_type or "").strip().lower()
    tag = (context_tag or "").strip().lower()

    if dom == "personal_preference" or field in ("care", "conflict", "tone", "avoid", "focus"):
        return "core"
    if mtype in ("preference", "profile", "user_preference"):
        return "core"
    if mtype == "habit_pattern":
        return "procedural"
    if mtype in ("episode", "emotional_trigger") or field == "chat" or tag in ("chat", "emotion_pattern"):
        return "episodic"
    return "semantic"


def decay_profile_for_category(category: str | None) -> DecayProfile:
    """Return `(half_life_days, floor)` for the resolved importance category."""
    norm = normalize_importance_category(category)
    return IMPORTANCE_DECAY_PROFILES.get(norm or "default", _DEFAULT_PROFILE)


def _parse_utc(value: str | datetime | None) -> datetime | None:
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def tiered_recency_decay(
    updated_at: str | datetime | None,
    *,
    importance_category: str | None = None,
    memory_type: str | None = None,
    domain: str | None = None,
    field_name: str | None = None,
    context_tag: str | None = None,
    now: datetime | None = None,
) -> float:
    """Category-aware exponential Ebbinghaus decay bounded by `[profile.floor, 1.0]`."""
    category = derive_importance_category(
        memory_type=memory_type,
        domain=domain,
        explicit=importance_category,
        field_name=field_name,
        context_tag=context_tag,
    )
    profile = decay_profile_for_category(category)
    dt = _parse_utc(updated_at)
    if dt is None:
        return max(profile.floor, 0.85)
    ref_now = _parse_utc(now) or datetime.now(timezone.utc)
    age_days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
    decayed = math.exp(-math.log(2.0) * age_days / profile.half_life_days)
    return max(profile.floor, min(1.0, decayed))
