from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

GROUP_ROOT = Path(__file__).resolve().parents[1]


def _load(rel_path: str, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, GROUP_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


coordinator = _load("agents/leader/tools/team_coordinator.py", "team_coordinator")
drafts_mod = _load("agents/companion_listener/tools/draft_action_tools.py", "draft_action_tools")
advisor = _load("agents/care_strategist/tools/strategy_advisor.py", "strategy_advisor")


def test_leader_isolates_solo_domain_and_strips_shared_fields() -> None:
    env = coordinator.route_collaboration_request(
        intent_text="今天好累，帮我记个待办 123e4567-e89b-12d3-a456-426614174000",
        scope_mode="solo_private",
        has_peer=False,
        incoming_context={
            "personal_memos": ["加班"],
            "shared_agreements": ["周末散步"],
            "peer_private_notes": ["对方私密笔记"],
        },
    )
    assert env.target_agent == "companion_listener"
    assert env.allow_shared_context is False
    assert "[redacted-id]" in env.sanitized_goal
    assert "shared_agreements" in env.stripped_fields
    payload = coordinator.build_sanitized_handoff_payload(
        env,
        {"personal_memos": ["加班"], "shared_agreements": ["周末散步"]},
    )
    assert payload == {"personal_memos": ["加班"]}


def test_leader_routes_care_strategy_and_conflict_mediation_with_redaction() -> None:
    care_env = coordinator.route_collaboration_request(
        intent_text="帮我根据 playbook 生成今天的关系建议",
        scope_mode="shared_space",
        has_peer=True,
        incoming_context={
            "raw_private_notes": "私密原话绝不能透传",
            "ace_playbook_rules": [{"id": "ace_1"}],
            "shared_memories": ["喜欢安静散步"],
        },
    )
    assert care_env.target_agent == "care_strategist"
    assert "raw_private_notes" in care_env.stripped_fields
    filtered = coordinator.build_sanitized_handoff_payload(
        care_env,
        {
            "raw_private_notes": "私密原话绝不能透传",
            "ace_playbook_rules": [{"id": "ace_1"}],
            "shared_memories": ["喜欢安静散步"],
        },
    )
    assert "raw_private_notes" not in filtered
    assert "ace_playbook_rules" in filtered

    med_env = coordinator.route_collaboration_request(
        intent_text="我们在这个周末安排上有分歧，请给个中立提案",
        scope_mode="shared_space",
        has_peer=True,
    )
    assert med_env.target_agent == "mediation_handoff"


def test_companion_draft_ledger_auto_supersedes_unconfirmed_drafts() -> None:
    ledger = drafts_mod.DraftSessionLedger()
    first = ledger.propose(kind="todo", title="明早九点\\n买咖啡", detail="顺路带早餐", turn_index=1)
    assert first.title == "明早九点 买咖啡"
    assert len(ledger.active_pending()) == 1

    expired = ledger.advance_user_turn(2)
    assert expired == [first.draft_id]
    assert first.status == "superseded"
    assert ledger.active_pending() == []

    second = ledger.propose(kind="todo", title="改到十点买咖啡", turn_index=2)
    assert ledger.confirm(second.draft_id).status == "confirmed"

    with pytest.raises(PermissionError, match="SOLO_MODE_FORBIDS_WISH_CARD"):
        ledger.propose(kind="wish_card", title="给同伴留言", turn_index=3, solo_mode=True)


def test_care_strategist_prioritizes_evolved_avoidance_and_blocks_preaching() -> None:
    rules = [
        advisor.PlaybookRule(id="seed_1", section="action_strategy", content="可以邀请一起喝咖啡", helpful=2),
        advisor.PlaybookRule(id="ace_avoid", section="avoidance", content="工作日晚间避免推荐外出夜宵", helpful=1, updated_ts=200.0),
        advisor.PlaybookRule(id="ace_bad", section="tone", content="多给长篇建议", helpful=0, harmful=4),
    ]
    ctx = advisor.merge_playbook_with_priority(rules)
    assert ctx.active_rules[0].id == "ace_avoid"
    assert "ace_bad" in ctx.suppressed_rule_ids
    assert len(ctx.avoidance_rules) == 1

    bad = advisor.audit_care_tone("你应该立刻早睡，对方抱怨你最近太晚回家，别去吃夜宵。", avoidance_keywords=["夜宵"])
    assert bad.passed is False
    assert any("PREACHING_OR_ATTRIBUTION" in v for v in bad.violations)
    assert any("AVOIDANCE_RULE_VIOLATED" in v for v in bad.violations)

    good = advisor.audit_care_tone("今晚顺手倒杯温水，留十分钟安静放空一下吧。", avoidance_keywords=["夜宵"])
    assert good.passed is True


def test_care_strategist_bayesian_freshness_and_isolation_quota() -> None:
    now_ts = 1_798_000_000.0
    day = 86400.0
    fresh_rule = advisor.PlaybookRule(
        id="ace_fresh",
        section="tone",
        content="疲惫时优先发一句简短问候",
        helpful=3,
        harmful=0,
        created_ts=now_ts - 20 * day,
        updated_ts=now_ts - 1 * day,
    )
    stale_rule = advisor.PlaybookRule(
        id="ace_stale",
        section="tone",
        content="旧习惯建议长篇复盘",
        helpful=3,
        harmful=0,
        created_ts=now_ts - 90 * day,
        updated_ts=now_ts - 60 * day,
    )
    iso_1 = advisor.PlaybookRule(
        id="ace_iso_1",
        section="timing",
        content="新蒸馏规则一：晚十点后暂缓发送",
        helpful=2,
        harmful=0,
        created_ts=now_ts - 2 * day,
        updated_ts=now_ts - 1 * day,
    )
    iso_2 = advisor.PlaybookRule(
        id="ace_iso_2",
        section="timing",
        content="新蒸馏规则二：周末上午推迟一小时",
        helpful=1,
        harmful=0,
        created_ts=now_ts - 1 * day,
        updated_ts=now_ts - 1 * day,
    )
    assert fresh_rule.utility_score(now_ts=now_ts) > stale_rule.utility_score(now_ts=now_ts)
    ctx = advisor.merge_playbook_with_priority(
        [stale_rule, fresh_rule, iso_1, iso_2],
        limit=8,
        now_ts=now_ts,
        exploration_quota=1,
    )
    ids = [r.id for r in ctx.active_rules]
    assert ids.index("ace_fresh") < ids.index("ace_stale")
    # Only 1 of the 2 rules inside the 7-day isolation period enters via exploration_quota=1
    assert sum(1 for i in ("ace_iso_1", "ace_iso_2") if i in ids) == 1
