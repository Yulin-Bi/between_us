"""Tests for Phase 4 ACE Bayesian utility engine, Mango personal style self-evolution,
and zero-plaintext advice_engine regression."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openjiuwen.extensions.context_evolver import ACEMemory

from app.agents.advice_engine import ACEPlaybookStore, SelfEvolvingAdviceEngine
from app.config import Settings
from app.memory.ace_utility import (
    EVIDENCE_WEIGHTS,
    PERSONAL_STYLE_DIMENSIONS,
    PersonalStylePlaybook,
    bayesian_validity,
    compute_category_baseline,
    freshness_decay,
    is_in_isolation,
    quality_score,
    select_with_exploration,
    should_count_attribution,
)


# ============================================================================
# 1. Core Bayesian utility mathematical primitives
# ============================================================================


def test_evidence_weights_and_bayesian_prior_smoothing() -> None:
    assert EVIDENCE_WEIGHTS == {
        "user_feedback": 1.0,
        "implicit_accept": 0.7,
        "implicit_ignore": 0.5,
        "model_only": 0.4,
    }
    # Zero observations degenerate to category baseline
    assert bayesian_validity(0, 0, baseline=0.5, k=2.0) == pytest.approx(0.5)
    assert bayesian_validity(0, 0, baseline=0.68, k=2.0) == pytest.approx(0.68)

    # Single positive vote is smoothed (not inflated to 1.0) and trails 10 positive votes
    v_one = bayesian_validity(1.0, 0.0, baseline=0.5, k=2.0)
    v_ten = bayesian_validity(10.0, 0.0, baseline=0.5, k=2.0)
    assert v_one == pytest.approx(2.0 / 3.0)
    assert v_ten == pytest.approx(11.0 / 12.0)
    assert v_one < v_ten < 1.0

    # Category baseline uses median, falling back to 0.5 when empty
    assert compute_category_baseline([]) == pytest.approx(0.5)
    assert compute_category_baseline([0.2, 0.9, 0.6]) == pytest.approx(0.6)
    assert compute_category_baseline([0.4, 0.8]) == pytest.approx(0.6)


def test_freshness_30d_exponential_decay_and_quality_score() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    assert freshness_decay(None, now=now) == pytest.approx(1.0)
    assert freshness_decay(now, now=now, half_life_days=30.0) == pytest.approx(1.0)
    assert freshness_decay(now - timedelta(days=30), now=now, half_life_days=30.0) == pytest.approx(0.5)
    assert freshness_decay(now - timedelta(days=60), now=now, half_life_days=30.0) == pytest.approx(0.25)

    q = quality_score(0.8, 0.5)
    assert math.isclose(q, 0.7 * 0.8 + 0.3 * 0.5, rel_tol=1e-9)


def test_7day_attribution_debounce_window() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    assert should_count_attribution(None, now, window_days=7.0) is True
    assert should_count_attribution("", now, window_days=7.0) is True
    # Rapid repeat clicks inside 7 days are debounced
    assert should_count_attribution(now - timedelta(minutes=5), now, window_days=7.0) is False
    assert should_count_attribution(now - timedelta(days=6, hours=23), now, window_days=7.0) is False
    # At or beyond 7 days counts normally
    assert should_count_attribution(now - timedelta(days=7), now, window_days=7.0) is True
    assert should_count_attribution(now - timedelta(days=10), now, window_days=7.0) is True
    # Corrupted timestamp fails conservative
    assert should_count_attribution("not-a-date", now, window_days=7.0) is False


def test_7day_isolation_and_exploration_quota_selection() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    assert is_in_isolation(now - timedelta(days=2), now=now, isolation_days=7.0) is True
    assert is_in_isolation(now - timedelta(days=7), now=now, isolation_days=7.0) is False
    assert is_in_isolation(None, now=now, isolation_days=7.0) is False

    # 3 newly created isolated rules ranked at the top + 3 graduated proven rules below them
    ranked = [
        {"id": "new_1", "created_at": now - timedelta(days=1), "covered": 1},
        {"id": "new_2", "created_at": now - timedelta(days=2), "covered": 0},
        {"id": "new_3", "created_at": now - timedelta(days=3), "covered": 2},
        {"id": "old_1", "created_at": now - timedelta(days=30), "covered": 10},
        {"id": "old_2", "created_at": now - timedelta(days=20), "covered": 8},
        {"id": "old_3", "created_at": now - timedelta(days=15), "covered": 6},
    ]
    picked = select_with_exploration(ranked, limit=4, now=now, exploration_quota=1)
    picked_ids = [r["id"] for r in picked]
    # Strictly AT MOST 1 isolated rule enters via exploration quota; remaining 3 are graduated proven rules!
    assert picked_ids == ["new_1", "old_1", "old_2", "old_3"]


# ============================================================================
# 2. Mango PersonalStylePlaybook: owner_id isolation, debounce & erasure
# ============================================================================


def test_personal_style_playbook_hard_owner_isolation_and_4_dimensions() -> None:
    pb = PersonalStylePlaybook()
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)

    assert set(PERSONAL_STYLE_DIMENSIONS) == {
        "verbosity",
        "empathy_ratio",
        "recap_tone",
        "proactive_timing",
    }

    # Invalid dimensions / options / evidence rejected
    with pytest.raises(ValueError, match="INVALID_STYLE_DIMENSION"):
        pb.record_signal("alice", "unknown_dim", "concise", outcome="helpful")
    with pytest.raises(ValueError, match="INVALID_STYLE_OPTION"):
        pb.record_signal("alice", "verbosity", "free_form_text", outcome="helpful")
    with pytest.raises(ValueError, match="INVALID_EVIDENCE_LEVEL"):
        pb.record_signal("alice", "verbosity", "concise", outcome="helpful", evidence="rumor")

    # Alice strongly prefers concise replies & structured_brief recaps
    assert pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now - timedelta(days=21)) is True
    assert pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now - timedelta(days=10)) is True
    # Rapid repeat within 7 days is debounced!
    assert pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now - timedelta(days=9)) is False
    # 10 days later counts again
    assert pb.record_signal("alice", "verbosity", "concise", outcome="helpful", now=now) is True
    assert pb.record_signal("alice", "recap_tone", "structured_brief", outcome="helpful", evidence="implicit_accept", now=now) is True

    # Bob prefers detailed replies -> completely isolated from Alice
    assert pb.record_signal("bob", "verbosity", "detailed", outcome="helpful", now=now) is True

    alice_profile = pb.preferred_profile("alice", now=now)
    bob_profile = pb.preferred_profile("bob", now=now)
    cold_profile = pb.preferred_profile("charlie", now=now)

    assert alice_profile["verbosity"] == "concise"
    assert alice_profile["recap_tone"] == "structured_brief"
    assert bob_profile["verbosity"] == "detailed"
    assert cold_profile["verbosity"] == "balanced"

    # Serialization round-trip preserves closed-enum state with zero plaintext
    exported = pb.export_owner_rows("alice")
    assert all(set(row.keys()) == {"dimension", "option_key", "utility_meta", "updated_at"} for row in exported)
    pb2 = PersonalStylePlaybook()
    pb2.load_owner_rows("alice", exported)
    assert pb2.preferred_profile("alice", now=now) == alice_profile

    # Erasure callback removes ONLY Alice, never touches Bob
    erasure_cb = pb.make_erasure_callback()
    erased_count = erasure_cb("alice")
    assert erased_count > 0
    assert pb.export_owner_rows("alice") == []
    assert pb.preferred_profile("alice", now=now)["verbosity"] == "balanced"
    assert pb.preferred_profile("bob", now=now)["verbosity"] == "detailed"


# ============================================================================
# 3. ACEPlaybookStore + SelfEvolvingAdviceEngine Bayesian upgrade & zero-plaintext
# ============================================================================


def test_ace_playbook_store_ranks_with_bayesian_freshness_and_isolation() -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    ws = "recipient_test"
    rules = [
        # Stale rule from 90 days ago with modest feedback
        ACEMemory(
            workspace_id=ws,
            id="old_stale",
            section="action_strategy",
            content="旧规则：偶尔可以发个问候。",
            helpful=3,
            harmful=0,
            neutral=0,
            created_at=now - timedelta(days=120),
            updated_at=now - timedelta(days=90),
        ),
        # Fresh proven rule with strong validity -> should rank #1
        ACEMemory(
            workspace_id=ws,
            id="proven_fresh",
            section="action_strategy",
            content="成熟规则：提出五分钟内无压力小行动。",
            helpful=8,
            harmful=0,
            neutral=0,
            created_at=now - timedelta(days=40),
            updated_at=now - timedelta(days=1),
        ),
        # Two experimental rules created yesterday (< 7d isolation) -> at most 1 via exploration_quota=1
        ACEMemory(
            workspace_id=ws,
            id="exp_1",
            section="action_strategy",
            content="实验策略甲：顺手分享一首轻音乐。",
            helpful=2,
            harmful=0,
            neutral=0,
            created_at=now - timedelta(days=1),
            updated_at=now - timedelta(days=1),
        ),
        ACEMemory(
            workspace_id=ws,
            id="exp_2",
            section="action_strategy",
            content="实验策略乙：约定周末散步十分钟。",
            helpful=1,
            harmful=0,
            neutral=0,
            created_at=now - timedelta(days=1),
            updated_at=now - timedelta(days=1),
        ),
        # Heavily harmful rule -> demoted completely
        ACEMemory(
            workspace_id=ws,
            id="harmful_rule",
            section="action_strategy",
            content="连续追问对方原因。",
            helpful=0,
            harmful=4,
            neutral=0,
            created_at=now - timedelta(days=30),
            updated_at=now - timedelta(days=2),
        ),
    ]

    ranked = ACEPlaybookStore.rank_rules(rules, limit=4, now=now, exploration_quota=1)
    ranked_ids = [r.id for r in ranked]
    assert "harmful_rule" not in ranked_ids
    assert ranked_ids[0] == "proven_fresh"
    # At most 1 of exp_1 / exp_2 admitted via exploration quota during 7-day isolation
    exp_admitted = [rid for rid in ranked_ids if rid.startswith("exp_")]
    assert len(exp_admitted) == 1
    assert "old_stale" in ranked_ids


@pytest.mark.asyncio
async def test_advice_engine_debounces_repeated_feedback_and_keeps_zero_plaintext_egress(
    tmp_path: Path,
) -> None:
    prompts: list[str] = []

    class FakeLLM:
        async def invoke(self, messages, **kwargs):
            prompts.append(messages[-1].content)
            return SimpleNamespace(
                parser_content={"should_suggest": True, "category": "offer_company", "tone": "gentle"},
                content="",
            )

    engine = SelfEvolvingAdviceEngine(Settings(_env_file=None), playbook_dir=tmp_path, llm_override=FakeLLM())
    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    # First helpful click on seed_1 -> counted
    fb1 = await engine.record_feedback(
        relationship_id="rel-1",
        recipient_id="bob",
        vote="helpful",
        applied_rule_ids=["seed_1"],
        now=t0,
    )
    assert fb1["updated_rule_ids"] == ["seed_1"]
    assert fb1["debounced_rule_ids"] == []

    # Second identical click 1 hour later -> debounced (prevents spam boosting)
    fb2 = await engine.record_feedback(
        relationship_id="rel-1",
        recipient_id="bob",
        vote="helpful",
        applied_rule_ids=["seed_1"],
        now=t0 + timedelta(hours=1),
    )
    assert fb2["updated_rule_ids"] == []
    assert fb2["debounced_rule_ids"] == ["seed_1"]
    pb_after_debounce = engine.get_playbook("rel-1", recipient_id="bob")
    assert next(r for r in pb_after_debounce if r["id"] == "seed_1")["helpful"] == 2

    # Third click 8 days later -> outside 7d window, counted normally
    fb3 = await engine.record_feedback(
        relationship_id="rel-1",
        recipient_id="bob",
        vote="helpful",
        applied_rule_ids=["seed_1"],
        now=t0 + timedelta(days=8),
    )
    assert fb3["updated_rule_ids"] == ["seed_1"]
    pb_after_8d = engine.get_playbook("rel-1", recipient_id="bob")
    assert next(r for r in pb_after_8d if r["id"] == "seed_1")["helpful"] == 3

    # Generate advice -> verify Scheme 2 contract: zero internal IDs/rule_ids/utility_meta
    # sent upstream, and zero raw private terms leaked into recipient B's visible copy!
    gen = await engine.generate_advice(
        relationship_id="rel-1",
        recipient_id="bob",
        sender_private_signals=["疲倦: 今天跟老板吵了一架心里特别委屈"],
        private_note_texts=["今天跟老板吵了一架心里特别委屈"],
        before_dispatch=AsyncMock(return_value=True),
    )
    assert gen.privacy_audit["passed"] is True
    assert gen.advice["should_suggest"] is True
    assert len(prompts) == 1
    sent = json.loads(prompts[0])
    assert {"relationship_type", "allowed_actions", "brief", "signal_hint", "sender_recent_notes"} <= set(sent.keys())
    assert sent["sender_recent_notes"] == ["<sender_private_note>疲倦: 今天跟老板吵了一架心里特别委屈</sender_private_note>"]
    for forbidden_upstream in ("rel-1", "bob", "utility_meta", "weighted_pos", "seed_1", "seed_2", "seed_3"):
        assert forbidden_upstream not in prompts[0]
    user_visible_copy = f"{gen.advice['title']}\n{gen.advice['suggestion']}"
    for secret in ("老板", "吵了一架", "委屈", "utility_meta", "weighted_pos", "seed_1"):
        assert secret not in user_visible_copy
