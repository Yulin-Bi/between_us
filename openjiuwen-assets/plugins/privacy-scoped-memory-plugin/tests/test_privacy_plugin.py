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
    PLUGIN_VERSION,
    DecayPolicy,
    DualDomainMemoryGuard,
    PrivacyFirewallRail,
    ScopedMemoryRecord,
    audit_private_disclosure,
    plan_forget_batch,
    plan_turn_batch,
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
        "filter_scoped_memories",
        "plan_turn_memory_batch",
    } == set(tools.keys())

    audit_raw = await tools["audit_privacy_disclosure"].invoke(
        {
            "public_text": "我们每周三晚上留出 30 分钟轻松交流。",
            "private_sources": ["我讨厌他每次都不听我说话"],
        }
    )
    assert json.loads(audit_raw)["passed"] is True

    # allowed_texts whitelist via tool
    audit_allowed_raw = await tools["audit_privacy_disclosure"].invoke(
        {
            "public_text": "共同约定：每周日晚八点一起散步半小时，不带工作消息。",
            "private_sources": ["私密吐槽：其实我加班快撑不住了。公开意愿：每周日晚八点一起散步半小时，不带工作消息。"],
            "allowed_texts": ["每周日晚八点一起散步半小时，不带工作消息。"],
        }
    )
    assert json.loads(audit_allowed_raw)["passed"] is True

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

    scoped_raw = await tools["filter_scoped_memories"].invoke(
        {
            "viewer_id": "alice",
            "purpose": "personal_chat",
            "active_space_id": "space_ab",
            "records": [
                {"id": "comp_1", "content": "平时习惯喝无糖乌龙茶", "scope_type": "personal", "owner_id": "alice", "space_id": "companion_alice", "is_companion": True},
                {"id": "pair_other", "content": "另一个双人空间里的对话记忆", "scope_type": "personal", "owner_id": "alice", "space_id": "space_ac", "is_companion": False},
            ],
        }
    )
    parsed_scoped = json.loads(scoped_raw)
    assert [row["memory_id"] for row in parsed_scoped["allowed"]] == ["comp_1"]
    assert parsed_scoped["blocked_reasons"]["SPACE_MISMATCH"] == 1

    batch_raw = await tools["plan_turn_memory_batch"].invoke(
        {
            "max_ops": 3,
            "ops": [
                {"op": "remember", "content": "晚上改喝温水不再喝咖啡"},
                {"op": "remember", "content": "晚上改喝温水不再喝咖啡"},
                {"op": "forget", "target_id": "old_1"},
            ],
        }
    )
    parsed_batch = json.loads(batch_raw)
    assert len(parsed_batch["accepted"]) == 2
    assert len(parsed_batch["skipped_duplicates"]) == 1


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


def test_allowed_texts_whitelist_difference_and_short_private_source() -> None:
    assert PLUGIN_VERSION == "1.3.0"
    private_src = [
        "这周连续加班到凌晨两点快崩溃了，但我想周六傍晚一起去滨江公园散步半小时。"
    ]
    approved = ["周六傍晚一起去滨江公园散步半小时"]

    # Confirmed public draft matches approved phrase -> allowed_texts prevents false positive
    ok_pub = "双方确认方案：周六傍晚一起去滨江公园散步半小时，轻松聊聊天。"
    assert audit_private_disclosure(ok_pub, private_src).passed is False
    assert audit_private_disclosure(ok_pub, private_src, allowed_texts=approved).passed is True

    # Unapproved private portion from the SAME source is still caught!
    leaked_pub = "因为连续加班到凌晨两点快崩溃了，所以周六傍晚一起去滨江公园散步半小时。"
    res_leaked = audit_private_disclosure(leaked_pub, private_src, allowed_texts=approved)
    assert res_leaked.passed is False
    assert "VERBATIM_QUOTE_LEAK" in res_leaked.violations

    # Short private source (< window_size, >= 6 chars) also respects allowed_texts
    short_private = ["周日去公园散步"]
    assert audit_private_disclosure("约定周日去公园散步。", short_private, window_size=10).passed is False
    assert (
        audit_private_disclosure(
            "约定周日去公园散步。",
            short_private,
            allowed_texts=["周日去公园散步"],
            window_size=10,
        ).passed
        is True
    )


@pytest.mark.asyncio
async def test_privacy_firewall_rail_honors_allowed_texts() -> None:
    from openjiuwen.core.single_agent.rail import ModelCallInputs

    rail = PrivacyFirewallRail(
        private_sources=["私密备注：我其实很委屈。公开确认：每周三晚上留出三十分钟复盘沟通。"],
        allowed_texts=["每周三晚上留出三十分钟复盘沟通"],
    )
    forced: list[dict] = []
    ctx = SimpleNamespace(
        inputs=ModelCallInputs(
            response=SimpleNamespace(content="建议每周三晚上留出三十分钟复盘沟通。", tool_calls=None)
        ),
        extra={},
        request_force_finish=lambda payload: forced.append(payload),
    )
    await rail.after_model_call(ctx)  # type: ignore[arg-type]
    assert forced == []
    assert rail.last_audit is not None and rail.last_audit.passed is True


def test_symmetric_conditional_attribution_lookbehind_allows_neutral_rules_and_blocks_leaks() -> None:
    allowed_clauses = [
        "如果一方需要临时加班，可顺延至次日晚上再沟通。",
        "若有一方希望调整见面时间，提前半天告知即可。",
        "若一方需要安静独处半小时，可以先发个简短消息说明。",
        "当一方表示精力不足时，可先把讨论改到周末上午。",
        "任何一方希望修改分工都可以发起友好协商。",
        "哪一方需要临时改期，都可以提前说明再另约。",
        "如果有一方需要休息，先把家务往后顺延一天。",
        "对方提到周末可以一起去滨江公园散步。",
    ]
    for clause in allowed_clauses:
        res = audit_private_disclosure(clause, [], block_attribution=True)
        assert res.passed is True, f"False positive on neutral conditional clause: {clause} -> {res.violations}"

    blocked_clauses = [
        "一方希望你平时少加班多陪陪自己。",
        "在私下沟通中，一方表示对家务分工很不满。",
        "另一方需要更多情绪支持。",
        "如果一方抱怨工作太忙，就先别聊家务。",
        "甲方认为这周应该由乙方做饭。",
        "视角1：觉得沟通总是被忽视。",
        "第1份陈述提到最近压力非常大。",
    ]
    for clause in blocked_clauses:
        res = audit_private_disclosure(clause, [], block_attribution=True)
        assert res.passed is False, f"Missed attribution leak: {clause}"
        assert "PRIVATE_ATTRIBUTION_LEAK" in res.violations


def test_2a_layered_isolation_companion_cross_space_and_pair_space_lock() -> None:
    guard = DualDomainMemoryGuard(DecayPolicy())
    records = [
        ScopedMemoryRecord(
            memory_id="alice_companion",
            content="平时喜欢喝无糖热乌龙茶",
            scope_type="personal",
            owner_id="alice",
            space_id="companion_alice",
            is_companion=True,
            track="chat",
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="alice_pair_ab",
            content="在 AB 双人空间里记录的沟通提醒",
            scope_type="personal",
            owner_id="alice",
            space_id="space_ab",
            is_companion=False,
            track="chat",
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="alice_pair_ac",
            content="在 AC 双人空间里记录的聊天记忆",
            scope_type="personal",
            owner_id="alice",
            space_id="space_ac",
            is_companion=False,
            track="chat",
            allowed_purposes=("personal_chat",),
        ),
        ScopedMemoryRecord(
            memory_id="shared_ac_flagged",
            content="AC 空间的共享约定",
            scope_type="shared",
            owner_id="alice",
            space_id="space_ac",
            is_companion=True,  # shared domain MUST still honor active_space_id
            memory_kind="shared_fact",
            track="shared_fact",
            allowed_purposes=("personal_chat",),
        ),
    ]

    # Alice in space_ab sees companion memory + space_ab chat memory; NEVER space_ac or shared_ac
    res_ab = guard.filter_for_context(
        records, viewer_id="alice", purpose="personal_chat", active_space_id="space_ab"
    )
    assert {row["memory_id"] for row in res_ab.allowed} == {"alice_companion", "alice_pair_ab"}
    assert res_ab.blocked_reasons["SPACE_MISMATCH"] == 2

    # Alice in companion space sees companion memory only; both pair-space chat memories locked out
    res_comp = guard.filter_for_context(
        records, viewer_id="alice", purpose="personal_chat", active_space_id="companion_alice"
    )
    assert [row["memory_id"] for row in res_comp.allowed] == ["alice_companion"]
    assert res_comp.allowed[0]["is_companion"] is True
    assert res_comp.blocked_reasons["SPACE_MISMATCH"] == 3

    # Bob in space_ab is 100% blocked from Alice's companion & personal memories
    res_bob = guard.filter_for_context(
        records, viewer_id="bob", purpose="personal_chat", active_space_id="space_ab"
    )
    assert res_bob.allowed == []
    assert res_bob.blocked_reasons["CROSS_USER_PERSONAL_ISOLATION"] == 3
    assert res_bob.blocked_reasons["SPACE_MISMATCH"] == 1


def test_plan_turn_batch_caps_3_ops_dedups_and_isolates_credentials() -> None:
    existing = [
        ScopedMemoryRecord(
            memory_id="m_pair",
            content="晚上习惯喝咖啡",
            scope_type="personal",
            owner_id="alice",
            space_id="space_ab",
            is_companion=False,
            track="chat",
        ),
        ScopedMemoryRecord(
            memory_id="m_comp",
            content="平时喜欢慢跑",
            scope_type="personal",
            owner_id="alice",
            space_id="companion_alice",
            is_companion=True,
            track="chat",
        ),
        ScopedMemoryRecord(
            memory_id="m_shared",
            content="每周日晚一起散步",
            scope_type="shared",
            owner_id="alice",
            space_id="space_ab",
            memory_kind="shared_fact",
            track="shared_fact",
        ),
    ]
    fake_key = "AKIA" + "IOSFODNN7EXAMPLE"
    plan = plan_turn_batch(
        [
            {"op": "update", "target_id": "m_pair", "content": "晚上改喝无咖啡因大麦茶"},
            {"op": "forget", "target_id": "m_pair"},  # duplicate target_id -> skipped
            {"op": "remember", "content": f"记住我的云密钥 {fake_key}"},  # credential -> rejected alone!
            {"op": "update", "target_id": "m_comp", "content": "在双人空间改写陪伴记忆"},  # companion read-only -> rejected
            {"op": "forget", "target_id": "m_shared"},  # shared_fact -> rejected
            {"op": "remember", "content": "晚上改喝无咖啡因大麦茶"},  # duplicate content -> skipped
            {"op": "remember", "content": "这周正在准备论文答辩", "horizon": "recent"},
            {"op": "forget", "target_id": "m_comp"},  # own companion memory IS forgettable! (3rd op)
            {"op": "remember", "content": "第四条合法记忆超出单轮上限"},  # 4th op -> MAX_OPS_EXCEEDED
        ],
        max_ops=3,
        existing_records=existing,
        owner_id="alice",
        active_space_id="space_ab",
    )

    assert len(plan.accepted) == 3
    assert [a["op"] for a in plan.accepted] == ["update", "remember", "forget"]
    assert plan.accepted[1]["horizon"] == "recent"
    assert plan.accepted[2]["target_id"] == "m_comp"

    dup_reasons = {d["reason"] for d in plan.skipped_duplicates}
    assert dup_reasons == {"DUPLICATE_TARGET", "DUPLICATE_CONTENT"}

    rej_reasons = [r["reason"] for r in plan.rejected]
    assert "CREDENTIAL_BLOCKED" in rej_reasons
    assert "COMPANION_READ_ONLY_IN_OTHER_SPACE" in rej_reasons
    assert "SHARED_FACT_PROTECTED" in rej_reasons
    assert "MAX_OPS_EXCEEDED" in rej_reasons
