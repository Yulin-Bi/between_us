"""Process-local outcome counts. Model inputs, outputs and error text are discarded."""

import time
from collections import OrderedDict

from openjiuwen.core.foundation.llm.call_scope import get_current_llm_call_id
from openjiuwen.core.runner import Runner
from openjiuwen.core.runner.callback.events import LLMCallEvents

_WINDOW_SECONDS = 3600
_MAX_CALLS = 10_000
_outcomes: OrderedDict[str, tuple[float, bool]] = OrderedDict()
_framework = None


def _trim(now: float) -> None:
    while _outcomes and (len(_outcomes) > _MAX_CALLS or next(iter(_outcomes.values()))[0] <= now - _WINDOW_SECONDS):
        _outcomes.popitem(last=False)


def _record(failed: bool) -> None:
    call_id = get_current_llm_call_id()
    if not call_id:
        return
    now = time.monotonic()
    # A provider can emit failure and then succeed after an internal retry.
    _outcomes[call_id] = (now, failed)
    _outcomes.move_to_end(call_id)
    _trim(now)


async def _success(**_kwargs) -> None:
    _record(False)


async def _failure(**_kwargs) -> None:
    _record(True)


def start_model_metrics() -> None:
    global _framework
    framework = Runner.callback_framework
    if framework is _framework:
        return
    framework.register_sync(LLMCallEvents.LLM_INVOKE_OUTPUT, _success, namespace="zhijian_model_metrics")
    framework.register_sync(LLMCallEvents.LLM_STREAM_COMPLETED, _success, namespace="zhijian_model_metrics")
    framework.register_sync(LLMCallEvents.LLM_CALL_ERROR, _failure, namespace="zhijian_model_metrics")
    _framework = framework


def model_metrics() -> dict[str, int | float | None]:
    _trim(time.monotonic())
    calls = len(_outcomes)
    failed = sum(failed for _, failed in _outcomes.values())
    return {
        "calls": calls,
        "failed": failed,
        "failureRate": round(failed / calls, 4) if calls else None,
        "windowMinutes": _WINDOW_SECONDS // 60,
        "maxSamples": _MAX_CALLS,
    }
