from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from rails.privacy_firewall_rail import (  # noqa: E402
    DecayPolicy,
    DualDomainMemoryGuard,
    PrivacyFirewallRail,
    ScopedMemoryRecord,
    audit_private_disclosure,
    plan_forget_batch,
)
from tools.memory_boundary_tools import build_privacy_memory_tools  # noqa: E402


def test_dual_domain_guard_isolates_personal_and_enforces_consent_and_decay() -> None:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    guard = DualDomainMemoryGuard(DecayPolicy(inferred_half_life_days=30.0))

    records = [
        ScopedMemoryRecord(
            memory_id="pref_old",
            content="喜欢温和商量，不喜欢被说教",
            scope_type="personal",
            owner_id="alice",
            memory_kind="preference",
            confirmed=True,
            allowed_purposes=("personal_chat",),
            created_at=now - timedelta(days=120),
        ),
        ScopedMemoryRecord(
            memory_id="pattern_old",
            content="三个月前曾短暂熬夜赶稿",
            scope_type="personal",
            owner_id="alice",
            memory_kind="pattern",
            confirmed=True,
            allowed_purposes=("personal_chat",),
            created_at=now - timedelta(days=90),
        ),
        ScopedMemoryRecord(
            memory_id="bob_private",
            content="Bob 的私密心事绝对不能给 Alice 看",
            scope_type="personal",
            owner_id="bob",
            confirmed=True,
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="revoked_mem",
            content="已遗忘的旧记忆",
            scope_type="personal",
            owner_id="alice",
            confirmed=True,
            revoked=True,
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="superseded_mem",
            content="已被新习惯替代的旧作息",
            scope_type="personal",
            owner_id="alice",
            confirmed=True,
            superseded=True,
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="shared_other_space",
            content="另一个空间的共同约定",
            scope_type="shared",
            owner_id="alice",
            space_id="space_other",
            confirmed=True,
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="shared_ok",
            content="每周日晚一起散步半小时",
            scope_type="shared",
            owner_id="alice",
            space_id="space_1",
            memory_kind="shared_fact",
            confirmed=True,
            allowed_purposes=("personal_chat",),
            created_at=now - timedelta(days=2),
        ),
    ]

    result = guard.filter_for_context(
        records,
        viewer_id="alice",
        purpose="personal_chat",
        active_space_id="space_1",
        now=now,
    )
    ids = [item["memory_id"] for item in result.allowed]
    assert set(ids) == {"pref_old", "pattern_old", "shared_ok"}
    assert "bob_private" not in ids
    assert "revoked_mem" not in ids
    assert "superseded_mem" not in ids
    assert "shared_other_space" not in ids
    assert result.blocked_reasons["CROSS_USER_PERSONAL_ISOLATION"] == 1
    assert result.blocked_reasons["REVOKED"] == 1
    assert result.blocked_reasons["SUPERSEDED"] == 1
    assert result.blocked_reasons["SPACE_MISMATCH"] == 1

    weights = {item["memory_id"]: item["decay_weight"] for item in result.allowed}
    assert weights["pref_old"] >= 0.85
    assert weights["pattern_old"] < 0.25


def test_four_tier_importance_decay_and_atomic_forget_batch() -> None:
    policy = DecayPolicy()
    w_rule = policy.compute_weight(age_days=180, importance_category="rule")
    w_pref = policy.compute_weight(age_days=180, importance_category="preference")
    w_transient = policy.compute_weight(age_days=45, importance_category="transient")
    assert w_rule >= 0.85
    assert 0.59 <= w_pref <= 0.65
    assert w_transient <= 0.16

    plan = plan_forget_batch(
        [
            ScopedMemoryRecord(memory_id="c1", content="喜欢喝无糖冰美式", scope_type="personal", owner_id="alice", track="chat"),
            ScopedMemoryRecord(memory_id="i1", content="习惯早晨喝冰美式咖啡", scope_type="personal", owner_id="alice", track="inferred"),
            ScopedMemoryRecord(memory_id="s1", content="周末一起去买冰美式", scope_type="shared", owner_id="alice", space_id="sp1", memory_kind="shared_fact", track="shared_fact"),
            ScopedMemoryRecord(memory_id="b1", content="Bob 也喝冰美式", scope_type="personal", owner_id="bob", track="chat"),
        ],
        owner_id="alice",
        query_terms=["冰美式"],
    )
    assert set(plan.delete_ids) == {"c1", "i1"}
    assert plan.delete_by_track == {"chat": ["c1"], "inferred": ["i1"]}
    assert plan.blocked_shared_ids == ["s1"]
    assert plan.blocked_cross_user_ids == ["b1"]


def test_privacy_audit_allows_numbers_and_blocks_verbatim_attribution_and_credentials() -> None:
    private = ["我这周连续加班到凌晨两点快崩溃了，只想周六一个人睡到自然醒"]
    clean = "建议周六上午留出 3 小时各自休息，傍晚 17:30 一起散步 30 分钟再吃晚饭。"
    assert audit_private_disclosure(clean, private).passed is True

    leaked_verbatim = "方案：因为连续加班到凌晨两点快崩溃了，所以周六先补觉。"
    res_v = audit_private_disclosure(leaked_verbatim, private)
    assert res_v.passed is False
    assert "VERBATIM_QUOTE_LEAK" in res_v.violations

    leaked_attr = "一方抱怨工作太忙，建议周六傍晚再见面。"
    res_a = audit_private_disclosure(leaked_attr, private)
    assert res_a.passed is False
    assert "PRIVATE_ATTRIBUTION_LEAK" in res_a.violations

    # S3 credential leak blocked (AWS key), while ordinary ticket code G20261225 passes
    res_cred = audit_private_disclosure("配置 AKIAIOSFODNN7EXAMPLE 即可访问。", [])
    assert res_cred.passed is False
    assert "CREDENTIAL_LEAK" in res_cred.violations
    assert audit_private_disclosure("明天坐高铁 G20261225 去看你。", []).passed is True


@pytest.mark.asyncio
async def test_privacy_tools_execute_via_local_function() -> None:
    tools = {t.card.name: t for t in build_privacy_memory_tools()}
    assert {
        "audit_privacy_disclosure",
        "score_memory_decay",
        "plan_atomic_forget_batch",
    } == set(tools.keys())

    audit_raw = await tools["audit_privacy_disclosure"].invoke(
        {
            "public_text": "我们每周三晚上留出 30 分钟轻松交流。",
            "private_sources": ["我讨厌他每次都不听我说话"],
        }
    )
    assert json.loads(audit_raw)["passed"] is True

    decay_raw = await tools["score_memory_decay"].invoke(
        {"age_days": 45, "confirmed": False, "memory_kind": "pattern", "half_life_days": 45}
    )
    assert json.loads(decay_raw)["decay_weight"] == pytest.approx(0.5, abs=0.01)

    decay_tier = await tools["score_memory_decay"].invoke(
        {"age_days": 14, "importance_category": "transient"}
    )
    assert json.loads(decay_tier)["decay_weight"] == pytest.approx(0.5, abs=0.01)

    forget_raw = await tools["plan_atomic_forget_batch"].invoke(
        {
            "owner_id": "alice",
            "query_terms": ["咖啡"],
            "records": [
                {"id": "c1", "content": "晚上喝咖啡会失眠", "scope_type": "personal", "owner_id": "alice", "track": "chat"},
                {"id": "s1", "content": "周末一起买咖啡豆", "scope_type": "shared", "owner_id": "alice", "memory_kind": "shared_fact", "track": "shared_fact"},
            ],
        }
    )
    parsed_forget = json.loads(forget_raw)
    assert parsed_forget["delete_ids"] == ["c1"]
    assert parsed_forget["blocked_shared_ids"] == ["s1"]


@pytest.mark.asyncio
async def test_privacy_firewall_rail_force_finishes_on_uuid_leak() -> None:
    rail = PrivacyFirewallRail(private_sources=["私密备注内容"])
    forced: list[dict] = []

    from openjiuwen.core.single_agent.rail import ModelCallInputs

    inputs = ModelCallInputs(
        response=SimpleNamespace(
            content="参考记录 550e8400-e29b-41d4-a716-446655440000 建议今晚聊聊。",
            tool_calls=None,
        )
    )
    ctx = SimpleNamespace(
        inputs=inputs,
        extra={},
        request_force_finish=lambda payload: forced.append(payload),
    )
    await rail.after_model_call(ctx)  # type: ignore[arg-type]
    assert len(forced) == 1
    assert forced[0]["privacy_blocked"] is True
    assert "UUID_LEAK" in forced[0]["violations"]


def test_privacy_audit_catches_odd_offset_verbatim_and_allows_neutral_mention() -> None:
    private = ["我打算秘密报班学摄影，这月要省钱。"]
    odd_leaked = "建议先省点钱，因为打算秘密报班学摄影这事开销不小。"
    res_odd = audit_private_disclosure(odd_leaked, private, window_size=10)
    assert res_odd.passed is False
    assert "VERBATIM_QUOTE_LEAK" in res_odd.violations

    neutral = "对方提到周末可以一起去滨江公园散步。"
    assert audit_private_disclosure(neutral, private, block_attribution=True).passed is True


@pytest.mark.asyncio
async def test_privacy_firewall_rail_distinguishes_format_vs_privacy_fallback() -> None:
    rail = PrivacyFirewallRail(private_sources=["私密备注内容"])
    forced: list[dict] = []

    from openjiuwen.core.single_agent.rail import ModelCallInputs

    oversized = ModelCallInputs(
        response=SimpleNamespace(content="平" * 8500, tool_calls=None)
    )
    ctx = SimpleNamespace(
        inputs=oversized,
        extra={},
        request_force_finish=lambda payload: forced.append(payload),
    )
    await rail.after_model_call(ctx)  # type: ignore[arg-type]
    assert len(forced) == 1
    assert forced[0]["privacy_blocked"] is False
    assert "OUTPUT_TOO_LONG" in forced[0]["violations"]
    assert "过长或格式异常" in forced[0]["output"]
