"""Bounded, process-local timings for newly leased personal chat turns."""

from collections import deque
from dataclasses import dataclass, field
from math import ceil
from time import monotonic
from typing import Literal

_WINDOW_SECONDS = 3600
_MAX_SAMPLES = 10_000
_STAGES = ("claim", "context", "firstModelText", "generation", "save", "firstAnswer", "total")
_Outcome = Literal["completed", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class _Sample:
    ended: float
    outcome: _Outcome
    buffered: bool
    milliseconds: tuple[int | None, ...]


_samples: deque[_Sample] = deque(maxlen=_MAX_SAMPLES)


def _trim(now: float) -> None:
    while _samples and _samples[0].ended <= now - _WINDOW_SECONDS:
        _samples.popleft()


@dataclass(slots=True)
class ChatTiming:
    """Elapsed times start at the route handler, before auth and claim."""

    started: float = field(default_factory=lambda: monotonic())
    outcome: _Outcome = "cancelled"
    buffered: bool = True
    claim_ms: int | None = None
    context_ms: int | None = None
    first_model_text_ms: int | None = None
    generation_ms: int | None = None
    save_ms: int | None = None
    first_answer_ms: int | None = None

    def elapsed_ms(self, since: float | None = None) -> int:
        return round((monotonic() - (self.started if since is None else since)) * 1000)

    def record(self) -> None:
        now = monotonic()
        _trim(now)
        # Failed and interrupted turns contribute counts only. A delta that
        # was reset during tool selection must not shorten time to first answer.
        durations = (
            self.claim_ms, self.context_ms, self.first_model_text_ms,
            self.generation_ms, self.save_ms, self.first_answer_ms,
            round((now - self.started) * 1000),
        ) if self.outcome == "completed" else ()
        _samples.append(_Sample(now, self.outcome, self.buffered, durations))


def _distribution(values: list[int]) -> dict[str, int | None]:
    values.sort()
    n = len(values)
    return {
        "samples": n,
        "p50Ms": values[ceil(0.50 * n) - 1] if n else None,
        "p95Ms": values[ceil(0.95 * n) - 1] if n else None,
    }


def chat_metrics() -> dict:
    _trim(monotonic())
    report = {
        "windowMinutes": _WINDOW_SECONDS // 60,
        "maxSamples": _MAX_SAMPLES,
        "failed": sum(s.outcome == "failed" for s in _samples),
        "cancelled": sum(s.outcome == "cancelled" for s in _samples),
    }
    for key, buffered in (("stream", False), ("buffered", True)):
        rows = [s.milliseconds for s in _samples if s.outcome == "completed" and s.buffered == buffered]
        report[key] = {
            "completed": len(rows),
            **{
                stage: _distribution([value for row in rows if (value := row[i]) is not None])
                for i, stage in enumerate(_STAGES)
            },
        }
    return report
