"""Bounded, process-local 1-hour sliding-window timings and health rates for memory recall.

Mirrors `app.chat_metrics` with strictly zero-PII aggregate statistics:
- Per-stage P50 / P95 latency (ms)
- Vector degradation rate
- Older-memory expansion trigger rate
- Empty recall rate
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil
from time import monotonic
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.memory.recall_trace import RecallStep

_WINDOW_SECONDS = 3600
_MAX_SAMPLES = 10_000
_STAGES = (
    "parse",
    "lexical_recall",
    "vector_recall",
    "older_expand",
    "fuse",
    "rerank",
    "threshold",
    "pack",
    "total",
)
_STAGE_INDEX = {stage: idx for idx, stage in enumerate(_STAGES)}


@dataclass(frozen=True, slots=True)
class _RecallSample:
    ended: float
    milliseconds: tuple[float | None, ...]
    vector_attempted: bool
    vector_degraded: bool
    older_triggered: bool
    empty_recall: bool


_samples: deque[_RecallSample] = deque(maxlen=_MAX_SAMPLES)


def _trim(now: float) -> None:
    cutoff = now - _WINDOW_SECONDS
    while _samples and _samples[0].ended <= cutoff:
        _samples.popleft()


def reset_recall_metrics() -> None:
    """Clear process-local recall samples (primarily for deterministic unit tests)."""
    _samples.clear()


def record_recall(
    steps: Sequence[RecallStep],
    *,
    total_ms: float,
    relevant_count: int,
) -> None:
    """Record one `recall_for_chat` invocation into the 1-hour sliding window."""
    now = monotonic()
    _trim(now)
    durations: list[float | None] = [None] * len(_STAGES)
    vector_attempted = False
    vector_degraded = False
    older_triggered = False

    for step in steps:
        idx = _STAGE_INDEX.get(step.stage)
        if idx is not None:
            durations[idx] = round(max(0.0, float(step.cost_ms)), 3)
        if step.stage == "vector_recall":
            if step.detail.get("skipped") is not True:
                vector_attempted = True
            if step.degraded:
                vector_degraded = True
        elif step.stage == "older_expand":
            if step.detail.get("triggered") is True:
                older_triggered = True

    durations[_STAGE_INDEX["total"]] = round(max(0.0, float(total_ms)), 3)
    _samples.append(
        _RecallSample(
            ended=now,
            milliseconds=tuple(durations),
            vector_attempted=vector_attempted,
            vector_degraded=vector_degraded,
            older_triggered=older_triggered,
            empty_recall=relevant_count <= 0,
        )
    )


def _distribution(values: list[float]) -> dict[str, int | float | None]:
    values.sort()
    n = len(values)
    return {
        "samples": n,
        "p50Ms": round(values[ceil(0.50 * n) - 1], 2) if n else None,
        "p95Ms": round(values[ceil(0.95 * n) - 1], 2) if n else None,
    }


def recall_metrics() -> dict[str, Any]:
    """Return zero-PII aggregate recall timings and rates over the last 60 minutes."""
    _trim(monotonic())
    total = len(_samples)
    vector_attempted = sum(1 for s in _samples if s.vector_attempted)
    vector_degraded = sum(1 for s in _samples if s.vector_degraded)
    older_expanded = sum(1 for s in _samples if s.older_triggered)
    empty_recalls = sum(1 for s in _samples if s.empty_recall)

    return {
        "windowMinutes": _WINDOW_SECONDS // 60,
        "maxSamples": _MAX_SAMPLES,
        "totalRecalls": total,
        "emptyRecalls": empty_recalls,
        "emptyRecallRate": round(empty_recalls / total, 4) if total else 0.0,
        "vectorAttempted": vector_attempted,
        "vectorDegraded": vector_degraded,
        "vectorDegradedRate": round(vector_degraded / vector_attempted, 4) if vector_attempted else 0.0,
        "olderExpanded": older_expanded,
        "olderExpandRate": round(older_expanded / total, 4) if total else 0.0,
        "stages": {
            stage: _distribution(
                [val for s in _samples if (val := s.milliseconds[idx]) is not None]
            )
            for idx, stage in enumerate(_STAGES)
        },
    }
