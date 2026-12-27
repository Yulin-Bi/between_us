"""Zero-PII retrieval funnel trajectory primitives for 知间（Between Us）.

Aligned with openJiuwen/agent-memory @ 69f6442:
- jiuwen_memory/common/trace/trace.py
- jiuwen_memory/retrieval/trace_projection.py

Privacy invariant:
- `RecallStep.detail` enforces a strict key whitelist AND safe-scalar value validation.
- Raw `query`, `content`, `aliases`, free-form text, credentials, and UUIDs are NEVER
  accepted into any trajectory field.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.rails.credential_guard import has_credentials

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
# Only compact ASCII enum/identifier/error-type tokens are allowed as string values.
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,64}$")

RECALL_STAGES: frozenset[str] = frozenset({
    "parse",
    "lexical_recall",
    "vector_recall",
    "older_expand",
    "fuse",
    "rerank",
    "threshold",
    "pack",
})

ALLOWED_DETAIL_KEYS: frozenset[str] = frozenset({
    "backend",
    "scope",
    "scope_count",
    "solo",
    "has_lease",
    "alias_count",
    "term_count",
    "threshold",
    "top_k",
    "prefs_count",
    "candidates_count",
    "vector_hits",
    "lexical_hits",
    "bm25_hits",
    "older_fetched",
    "older_verified",
    "deduped_count",
    "dedup_dropped",
    "relevant_count",
    "error_type",
    "reason",
    "skipped",
    "triggered",
    "calibrated",
    "fusion_mode",
    "rerank_dialect",
    "rerank_excluded_chat",
    "time_window_applied",
    "time_boost_hits",
    "attribute_query",
    "pack_enabled",
    "budget_tokens",
    "packed_tokens",
    "secondary_reordered",
})


def _safe_token(raw: Any, *, default: str = "") -> str:
    if not isinstance(raw, str):
        return default
    cleaned = raw.strip()
    if not cleaned:
        return default
    if _UUID_RE.search(cleaned) or not _SAFE_TOKEN_RE.fullmatch(cleaned):
        return default
    if has_credentials(cleaned):
        return default
    return cleaned


def _safe_scalar(value: Any) -> Any:
    """Return a safe scalar or `_DROP` sentinel if the value is unsafe/non-scalar."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 4) if math.isfinite(value) else None
    if isinstance(value, str):
        token = _safe_token(value)
        return token if token else _DROP
    return _DROP


class _DropSentinel:
    pass


_DROP = _DropSentinel()


def sanitize_detail(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Filter `detail` to strictly whitelisted keys and zero-PII scalar/enum values."""
    if not isinstance(raw, Mapping):
        return {}
    clean: dict[str, Any] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or key not in ALLOWED_DETAIL_KEYS:
            continue
        safe_val = _safe_scalar(val)
        if safe_val is _DROP:
            continue
        clean[key] = safe_val
    return clean


@dataclass(frozen=True, slots=True)
class RecallStep:
    """Single zero-PII funnel step inside `recall_for_chat`."""

    stage: str
    channel: str = ""
    in_count: int = 0
    out_count: int = 0
    cost_ms: float = 0.0
    degraded: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        safe_stage = _safe_token(self.stage, default="unknown")
        safe_channel = _safe_token(self.channel, default="")
        safe_degraded = _safe_token(self.degraded, default="")
        safe_in = max(0, int(self.in_count)) if not isinstance(self.in_count, bool) else 0
        safe_out = max(0, int(self.out_count)) if not isinstance(self.out_count, bool) else 0
        raw_cost = float(self.cost_ms) if isinstance(self.cost_ms, (int, float)) and not isinstance(self.cost_ms, bool) else 0.0
        safe_cost = round(max(0.0, raw_cost), 3) if math.isfinite(raw_cost) else 0.0
        object.__setattr__(self, "stage", safe_stage)
        object.__setattr__(self, "channel", safe_channel)
        object.__setattr__(self, "in_count", safe_in)
        object.__setattr__(self, "out_count", safe_out)
        object.__setattr__(self, "cost_ms", safe_cost)
        object.__setattr__(self, "degraded", safe_degraded)
        object.__setattr__(self, "detail", sanitize_detail(self.detail))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "stage": self.stage,
            "channel": self.channel,
            "in_count": self.in_count,
            "out_count": self.out_count,
            "cost_ms": self.cost_ms,
        }
        if self.degraded:
            out["degraded"] = self.degraded
        if self.detail:
            out["detail"] = dict(self.detail)
        return out


def format_funnel(steps: Sequence[RecallStep | Mapping[str, Any]]) -> str:
    """Render a compact single-line funnel string for diagnostics and eval failure logs."""
    if not steps:
        return "(empty trajectory)"
    parts: list[str] = []
    for step in steps:
        if isinstance(step, RecallStep):
            stage = step.stage
            channel = step.channel
            in_count = step.in_count
            out_count = step.out_count
            cost_ms = step.cost_ms
            degraded = step.degraded
            detail = step.detail
        elif isinstance(step, Mapping):
            stage = _safe_token(step.get("stage"), default="unknown")
            channel = _safe_token(step.get("channel"), default="")
            in_count = int(step.get("in_count", 0) or 0)
            out_count = int(step.get("out_count", 0) or 0)
            cost_ms = float(step.get("cost_ms", 0.0) or 0.0)
            degraded = _safe_token(step.get("degraded"), default="")
            detail = sanitize_detail(step.get("detail") if isinstance(step.get("detail"), Mapping) else None)
        else:
            continue

        label = f"{stage}[{channel}]" if channel else stage
        meta = [f"{in_count}->{out_count}", f"{cost_ms:.1f}ms"]
        if degraded:
            meta.append(f"degraded={degraded}")
        elif detail.get("skipped") is True:
            meta.append("skipped")
        parts.append(f"{label}({', '.join(meta)})")
    return " -> ".join(parts) if parts else "(empty trajectory)"
