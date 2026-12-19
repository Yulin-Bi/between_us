from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SWARM_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "proactive_care_swarm", SWARM_ROOT / "scripts" / "proactive_care_swarm.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["proactive_care_swarm"] = mod
    spec.loader.exec_module(mod)
    return mod


care = _load()
CST = timezone(timedelta(hours=8))


def _sig(idx: int, dt: datetime, mood: str = "疲惫", deleted: bool = False):
    return care.ActivitySignal(signal_id=f"s{idx}", created_at=dt, mood=mood, deleted=deleted)


def test_blocks_when_fewer_than_3_signals_or_single_day_or_outside_window() -> None:
    swarm = care.ProactiveCareSwarm()
    in_window = datetime(2026, 12, 18, 20, 15, tzinfo=CST)

    # Only 2 signals across 2 days -> waiting_gate
    res_two = swarm.run(
        signals=[
            _sig(1, in_window - timedelta(days=2)),
            _sig(2, in_window - timedelta(days=1)),
        ],
        now=in_window,
    )
    assert res_two.should_send is False
    assert res_two.gate_decision.status == "waiting_gate"
    assert "INSUFFICIENT_EVENTS" in res_two.gate_decision.blocking_reasons

    # 3 signals on the exact same day -> waiting_gate
    res_same_day = swarm.run(
        signals=[
            _sig(1, in_window - timedelta(hours=4)),
            _sig(2, in_window - timedelta(hours=3)),
            _sig(3, in_window - timedelta(hours=2)),
        ],
        now=in_window,
    )
    assert res_same_day.should_send is False
    assert "INSUFFICIENT_DISTINCT_DAYS" in res_same_day.gate_decision.blocking_reasons

    # 3 multi-day signals but at 14:00 CST (outside 20:00-21:00 window)
    afternoon = datetime(2026, 12, 18, 14, 0, tzinfo=CST)
    res_early = swarm.run(
        signals=[
            _sig(1, afternoon - timedelta(days=2)),
            _sig(2, afternoon - timedelta(days=1)),
            _sig(3, afternoon - timedelta(hours=1)),
        ],
        now=afternoon,
    )
    assert res_early.should_send is False
    assert "OUTSIDE_SEND_WINDOW" in res_early.gate_decision.blocking_reasons
    assert res_early.gate_decision.next_eligible_at is not None


def test_respects_cooldown_pause_consent_and_emits_low_pressure_invitation_when_ready() -> None:
    swarm = care.ProactiveCareSwarm()
    in_window = datetime(2026, 12, 18, 20, 30, tzinfo=CST)
    signals = [
        _sig(1, in_window - timedelta(days=3), mood="疲惫"),
        _sig(2, in_window - timedelta(days=2), mood="平静"),
        _sig(3, in_window - timedelta(days=1), mood="焦虑"),
        _sig(4, in_window - timedelta(days=1), mood="焦虑", deleted=True),
    ]

    # Cooldown active
    cooling = swarm.run(signals=signals, now=in_window, last_sent_at=in_window - timedelta(hours=12))
    assert cooling.should_send is False
    assert "COOLDOWN_ACTIVE" in cooling.gate_decision.blocking_reasons

    # Recipient pause active
    paused = swarm.run(
        signals=signals, now=in_window, recipient_pause_until=in_window + timedelta(days=3)
    )
    assert paused.should_send is False
    assert "RECIPIENT_PAUSED" in paused.gate_decision.blocking_reasons

    # Consent disabled
    blocked = swarm.run(signals=signals, now=in_window, consent_enabled=False)
    assert blocked.gate_decision.status == "blocked"

    # Ready & stressed -> emits low-pressure invitation
    ready = swarm.run(signals=signals, now=in_window, open_todo_count=5)
    assert ready.should_send is True
    assert ready.kind == "invitation"
    assert ready.observed.active_count == 3
    assert ready.audit_violations == ()


def test_blocks_preachy_or_robotic_generated_copy_and_stays_silent_when_calm() -> None:
    swarm = care.ProactiveCareSwarm()
    in_window = datetime(2026, 12, 18, 20, 20, tzinfo=CST)

    # All calm signals -> never sends noise
    calm_signals = [
        _sig(1, in_window - timedelta(days=3), mood="平静"),
        _sig(2, in_window - timedelta(days=2), mood="开心"),
        _sig(3, in_window - timedelta(days=1), mood="平静"),
    ]
    calm = swarm.run(signals=calm_signals, now=in_window, open_todo_count=1)
    assert calm.should_send is False
    assert calm.gate_decision.status == "ready"

    # Preachy copy rejected by Role 3 audit
    stressed_signals = [
        _sig(1, in_window - timedelta(days=3), mood="疲惫"),
        _sig(2, in_window - timedelta(days=2), mood="疲惫"),
        _sig(3, in_window - timedelta(days=1), mood="疲惫"),
    ]
    rejected = swarm.run(
        signals=stressed_signals,
        now=in_window,
        generator=lambda _: ("message", "根据你的情绪日志，你应该立刻休息。"),
    )
    assert rejected.should_send is False
    assert any("BANNED_TONE" in v for v in rejected.audit_violations)
