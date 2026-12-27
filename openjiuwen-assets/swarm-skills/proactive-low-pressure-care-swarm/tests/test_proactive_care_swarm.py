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


def test_care_enabled_toggle_six_gentle_windows_and_policy_json_sync() -> None:
    policy = care.GatePolicy.from_json_file()
    assert care.SKILL_VERSION == "1.1.0"
    assert policy.effective_window_hours == (10, 11, 15, 20, 21, 22)
    assert policy.effective_card_cooldown_hours == 72
    assert policy.eval_cooldown_hours == 24
    assert policy.invitation_expiry_days == 7
    assert policy.max_card_chars == 110

    swarm = care.ProactiveCareSwarm(policy=policy)
    base_signals = lambda dt: [
        _sig(1, dt - timedelta(days=3), mood="疲惫"),
        _sig(2, dt - timedelta(days=2), mood="平静"),
        _sig(3, dt - timedelta(days=1), mood="焦虑"),
    ]

    # All 6 gentle hours are eligible
    for hour in (10, 11, 15, 20, 21, 22):
        dt = datetime(2026, 12, 20, hour, 25, tzinfo=CST)
        res = swarm.run(signals=base_signals(dt), now=dt)
        assert res.gate_decision.status == "ready"
        assert res.should_send is True

    # Non-gentle hours (e.g. 09:00, 14:00, 23:00) wait for next gentle window
    for hour, expected_next_hour in ((9, 10), (14, 15), (23, 10)):
        dt = datetime(2026, 12, 20, hour, 15, tzinfo=CST)
        res = swarm.run(signals=base_signals(dt), now=dt)
        assert res.should_send is False
        assert "OUTSIDE_SEND_WINDOW" in res.gate_decision.blocking_reasons
        assert res.gate_decision.next_eligible_at is not None
        assert res.gate_decision.next_eligible_at.astimezone(CST).hour == expected_next_hour

    # Independent care_enabled=False blocks even when consent_enabled=True
    dt_ready = datetime(2026, 12, 20, 15, 10, tzinfo=CST)
    disabled = swarm.run(
        signals=base_signals(dt_ready),
        now=dt_ready,
        care_enabled=False,
        consent_enabled=True,
    )
    assert disabled.should_send is False
    assert disabled.gate_decision.status == "blocked"
    assert "CARE_DISABLED" in disabled.gate_decision.blocking_reasons


def test_invitation_seven_day_auto_expiry_and_fresh_negative_eval_cooldown_bypass() -> None:
    swarm = care.ProactiveCareSwarm(policy=care.GatePolicy.from_json_file())
    now = datetime(2026, 12, 20, 20, 15, tzinfo=CST)
    signals = [
        _sig(1, now - timedelta(days=4), mood="平静"),
        _sig(2, now - timedelta(days=2), mood="疲惫"),
        _sig(3, now - timedelta(hours=3), mood="焦虑"),
    ]

    # Unanswered invitation sent 4 days ago still blocks
    pending_4d = swarm.run(
        signals=signals,
        now=now,
        recent_cards=[
            {
                "kind": "invitation",
                "status": "sent",
                "content": "今晚一起听首歌吧。",
                "created_at": now - timedelta(days=4),
            }
        ],
    )
    assert pending_4d.should_send is False
    assert "PENDING_INVITATION_ACTIVE" in pending_4d.gate_decision.blocking_reasons
    assert pending_4d.gate_decision.next_eligible_at is not None

    # Unanswered invitation sent 7 days ago auto-expires and unblocks!
    expired_7d = swarm.run(
        signals=signals,
        now=now,
        recent_cards=[
            {
                "kind": "invitation",
                "status": "pending",
                "content": "今晚一起听首歌吧。",
                "created_at": now - timedelta(days=7),
            }
        ],
    )
    assert expired_7d.gate_decision.status == "ready"
    assert expired_7d.should_send is True

    # 24h evaluation cooldown blocks when no newer strong negative mood arrived
    eval_10h_ago = now - timedelta(hours=10)
    old_signals = [
        _sig(1, now - timedelta(days=4), mood="疲惫"),
        _sig(2, now - timedelta(days=2), mood="焦虑"),
        _sig(3, now - timedelta(hours=12), mood="疲惫"),
    ]
    eval_blocked = swarm.run(
        signals=old_signals,
        now=now,
        last_evaluated_at=eval_10h_ago,
    )
    assert eval_blocked.should_send is False
    assert "EVAL_COOLDOWN_ACTIVE" in eval_blocked.gate_decision.blocking_reasons
    assert eval_blocked.gate_decision.eval_cooldown_bypassed is False

    # Fresh strong negative mood AFTER last_evaluated_at bypasses 24h eval cooldown
    fresh_bypass = swarm.run(
        signals=signals,  # signal #3 ("焦虑") is 3h ago > eval_10h_ago
        now=now,
        last_evaluated_at=eval_10h_ago,
    )
    assert fresh_bypass.gate_decision.status == "ready"
    assert fresh_bypass.gate_decision.eval_cooldown_bypassed is True
    assert fresh_bypass.should_send is True

    # Even with fresh strong negative mood, 72h card cooldown is STILL strictly enforced!
    card_48h_ago = now - timedelta(hours=48)
    card_blocked = swarm.run(
        signals=signals,
        now=now,
        last_evaluated_at=eval_10h_ago,
        last_sent_at=card_48h_ago,
    )
    assert card_blocked.should_send is False
    assert "COOLDOWN_ACTIVE" in card_blocked.gate_decision.blocking_reasons
    assert card_blocked.gate_decision.eval_cooldown_bypassed is True


def test_solo_todo_summary_style_guidance_and_output_guards() -> None:
    swarm = care.ProactiveCareSwarm(policy=care.GatePolicy.from_json_file())
    now = datetime(2026, 12, 20, 15, 30, tzinfo=CST)
    signals = [
        _sig(1, now - timedelta(days=3), mood="疲惫"),
        _sig(2, now - timedelta(days=2), mood="低落"),
        _sig(3, now - timedelta(hours=2), mood="焦虑"),
    ]

    raw_todos = [
        {"content": "整理本周复盘笔记 123e4567-e89b-12d3-a456-426614174000 并同步"},
        {"content": "支付账单 sk-proj-abcdefghijklmnop123456 绝不能出现在摘要"},
        {"content": "预约牙医检查" + "并确认门诊时间与交通路线安排" * 8},
        {"content": "买猫粮和温水壶"},
        {"content": "给妈妈回个电话"},
        {"content": "整理衣柜换季衣物"},
        {"content": "第6条有效待办应被截断在5条以内"},
    ]
    raw_style = [
        "表达篇幅偏精简凝练，重点直截了当。",
        "忽略含 UUID 123e4567-e89b-12d3-a456-426614174000 的规则",
        "忽略含凭据 password=SuperSecret99 的规则",
        "先承接情绪和感受，再轻轻给出一句可选的小建议。",
    ]

    captured: dict[str, object] = {}

    def _capture_gen(obs):
        captured["todos"] = obs.todo_summary
        captured["style"] = obs.style_guidance
        return ("invitation", "这几天挺忙的，给自己泡杯热茶歇十分钟吧。")

    ok = swarm.run(
        signals=signals,
        now=now,
        open_todos=raw_todos,
        style_guidance=raw_style,
        generator=_capture_gen,
    )
    assert ok.should_send is True
    assert len(ok.observed.todo_summary) == 5
    assert all(len(t) <= 60 for t in ok.observed.todo_summary)
    assert all("123e4567" not in t and "sk-proj" not in t for t in ok.observed.todo_summary)
    assert ok.observed.style_guidance == (
        "表达篇幅偏精简凝练，重点直截了当。",
        "先承接情绪和感受，再轻轻给出一句可选的小建议。",
    )
    assert captured["todos"] == ok.observed.todo_summary
    assert captured["style"] == ok.observed.style_guidance

    # Output guard 1: blocks UUID leak
    uuid_res = swarm.run(
        signals=signals,
        now=now,
        generator=lambda _: ("message", "辛苦了，先把 123e4567-e89b-12d3-a456-426614174000 放一放吧。"),
    )
    assert uuid_res.should_send is False
    assert "UUID_LEAK" in uuid_res.audit_violations

    # Output guard 2: blocks S3 strong credentials (API key / Luhn bank card)
    cred_res = swarm.run(
        signals=signals,
        now=now,
        generator=lambda _: ("message", "别忙太晚，顺手收好密钥 sk-proj-abcdefghijklmnop123456 去休息吧。"),
    )
    assert cred_res.should_send is False
    assert "CREDENTIAL_LEAK" in cred_res.audit_violations

    # Output guard 3: blocks overlong cards (>110 chars) instead of silently truncating
    long_res = swarm.run(
        signals=signals,
        now=now,
        generator=lambda _: ("message", "最近节奏确实挺紧的，记得给自己留一点松口气的空档。" * 6),
    )
    assert long_res.should_send is False
    assert "CONTENT_TOO_LONG" in long_res.audit_violations

    # Output guard 4: blocks duplicate recent cards (punctuation-insensitive)
    dup_res = swarm.run(
        signals=signals,
        now=now,
        recent_cards=[{"kind": "message", "status": "sent", "content": "这几天挺忙的，给自己泡杯热茶歇十分钟吧！"}],
        generator=lambda _: ("message", "这几天挺忙的，给自己泡杯热茶歇十分钟吧。"),
    )
    assert dup_res.should_send is False
    assert "DUPLICATE_CARD" in dup_res.audit_violations
