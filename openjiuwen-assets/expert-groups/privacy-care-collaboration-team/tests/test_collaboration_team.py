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


def test_companion_memo_and_todo_complete_drafts_strip_internal_target_id() -> None:
    ledger = drafts_mod.DraftSessionLedger()
    raw_uuid = "123e4567-e89b-12d3-a456-426614174000"

    # 1. Memo draft allowed in solo_mode with auto-generated preview title
    memo = ledger.propose_memo(
        content="今天下班路上晚霞很温柔，想周末去公园晒晒太阳，带一本轻轻松松的小说。",
        turn_index=1,
        solo_mode=True,
    )
    assert memo.kind == "memo"
    assert memo.title.startswith("今天下班路上晚霞很温柔")
    assert memo.target_id is None
    assert ledger.confirm(memo.draft_id).status == "confirmed"

    # 2. todo_complete (check done=True) keeps target_id internally, strips it from public payload
    check_draft = ledger.propose_todo_complete(
        title="缴这个月电费",
        detail="月底前缴这个月电费",
        turn_index=2,
        done=True,
        target_id=raw_uuid,
        current_done=False,
        solo_mode=True,
    )
    assert check_draft.kind == "todo_complete"
    assert check_draft.done is True
    assert check_draft.target_id == raw_uuid
    assert check_draft.to_internal_dict()["target_id"] == raw_uuid

    public_card = check_draft.to_public_dict()
    assert "target_id" not in public_card
    assert "targetId" not in public_card
    assert raw_uuid not in str(public_card)
    assert public_card["kind"] == "todo_complete"
    assert public_card["done"] is True

    pending_public = ledger.public_pending()
    assert len(pending_public) == 1
    assert "target_id" not in pending_public[0]
    assert raw_uuid not in str(pending_public[0])

    # Standalone stripper handles both snake_case and camelCase internal keys
    stripped_dict = drafts_mod.strip_internal_target_id(
        {"kind": "todo_complete", "title": "买牛奶", "targetId": raw_uuid, "target_id": raw_uuid, "done": False}
    )
    assert stripped_dict == {"kind": "todo_complete", "title": "买牛奶", "done": False}

    # 3. Reopen draft (done=False) works and supersedes previous unconfirmed pending draft
    reopen_draft = ledger.propose(
        kind="todo_complete",
        title="核对发票",
        detail="核对报销发票",
        turn_index=3,
        done=False,
        target_id=raw_uuid,
        current_done=True,
    )
    assert check_draft.status == "superseded"
    assert reopen_draft.done is False
    assert "target_id" not in reopen_draft.to_public_dict()

    # 4. Reject redundant no-op state toggles and raw UUID leakage in user-visible text
    with pytest.raises(ValueError, match="already completed"):
        ledger.propose_todo_complete(title="缴电费", turn_index=4, done=True, current_done=True)
    with pytest.raises(ValueError, match="already open"):
        ledger.propose_todo_complete(title="缴电费", turn_index=4, done=False, current_done=False)
    with pytest.raises(ValueError, match="UUID_LEAK_IN_DRAFT_TEXT"):
        ledger.propose(kind="memo", title=f"记一下 {raw_uuid}", turn_index=4)


def test_care_strategist_delete_rule_is_workspace_isolated() -> None:
    advisor.reset_default_store()
    r1 = advisor.PlaybookRule(id="ace_r1", section="avoidance", content="工作日晚间避免外出夜宵")
    r2 = advisor.PlaybookRule(id="ace_r2", section="tone", content="简短温和不长篇大论")

    advisor.upsert_rule("ws_alpha", r1)
    advisor.upsert_rule("ws_alpha", r2)
    advisor.upsert_rule("ws_beta", r1)

    assert advisor.delete_rule("ws_alpha", "ace_r1") is True
    # Deleting again is idempotent and returns False
    assert advisor.delete_rule("ws_alpha", "ace_r1") is False
    # Remaining rule in ws_alpha untouched, and same rule_id in ws_beta strictly isolated
    assert [r.id for r in advisor.list_rules("ws_alpha")] == ["ace_r2"]
    assert [r.id for r in advisor.list_rules("ws_beta")] == ["ace_r1"]

    with pytest.raises(ValueError, match="INVALID_WORKSPACE_ID"):
        advisor.delete_rule("   ", "ace_r1")
    with pytest.raises(ValueError, match="INVALID_RULE_ID"):
        advisor.delete_rule("ws_alpha", "bad\x00id")
    advisor.reset_default_store()


def test_care_strategist_personal_style_guidance_passthrough_and_sanitization() -> None:
    store = advisor.StrategyPlaybookStore()
    store.upsert_rule(
        "ws_style",
        advisor.PlaybookRule(id="ace_tone_1", section="tone", content="以轻巧问候开头", helpful=3),
    )
    ctx = store.build_strategy_context(
        "ws_style",
        personal_style_guidance=[
            "表达篇幅偏精简凝练，重点直截了当。",
            "先承接情绪和感受，再轻轻给出一句小建议。",
            "不要包含 123e4567-e89b-12d3-a456-426614174000",
            "不要暴露 authorization_snapshot 内部字段",
            "对方私下说你应该改改",
        ],
    )
    assert ctx.personal_style_guidance == (
        "表达篇幅偏精简凝练，重点直截了当。",
        "先承接情绪和感受，再轻轻给出一句小建议。",
    )
    serialized = advisor.serialize_strategy_context(ctx)
    assert serialized["personal_style_guidance"] == list(ctx.personal_style_guidance)

    # Leader handoff permits personal_style_guidance while still stripping raw_private_notes
    care_env = coordinator.route_collaboration_request(
        intent_text="帮我根据 playbook 生成主动关怀建议",
        scope_mode="shared_space",
        has_peer=True,
        incoming_context={
            "raw_private_notes": "私密原文绝不能出站",
            "personal_style_guidance": list(ctx.personal_style_guidance),
            "ace_playbook_rules": serialized["active_rules"],
        },
    )
    payload = coordinator.build_sanitized_handoff_payload(
        care_env,
        {
            "raw_private_notes": "私密原文绝不能出站",
            "personal_style_guidance": list(ctx.personal_style_guidance),
            "ace_playbook_rules": serialized["active_rules"],
        },
    )
    assert "raw_private_notes" not in payload
    assert payload["personal_style_guidance"] == list(ctx.personal_style_guidance)


def test_care_strategist_output_privacy_firewall_blocks_quotes_attribution_and_uuids() -> None:
    private_note = "今天被项目经理当众否定了设计方案，躲在茶水间委屈得差点哭出来。"

    # 1. Verbatim quote leakage blocked (even across punctuation/whitespace differences)
    quote_res = advisor.audit_care_output(
        "今晚早点休息吧，听说今天被项目经理当众否定了设计方案，记得放松一下。",
        private_sources=[private_note],
    )
    assert quote_res.passed is False
    assert "VERBATIM_QUOTE_LEAK" in quote_res.violations
    assert quote_res.redacted_snippets

    # Allowed public text difference is permitted
    whitelisted_res = advisor.audit_care_output(
        "今晚顺手准备一杯热茶，一起聊聊周末想去的公园吧。",
        private_sources=["周末想去的公园早就说好了，但今天被项目经理当众否定了设计方案"],
        allowed_texts=["周末想去的公园"],
    )
    assert whitelisted_res.passed is True

    # 2. Attribution blocked, symmetric conditional phrasing allowed
    attr_res = advisor.audit_care_output("另一方表示最近压力很大，建议今晚早点回家陪陪。")
    assert attr_res.passed is False
    assert "PRIVATE_ATTRIBUTION_LEAK" in attr_res.violations

    sym_res = advisor.audit_care_output("如果一方需要临时加班，可以顺延到周末再一起吃晚饭。")
    assert sym_res.passed is True

    # 3. Raw UUID & internal metadata blocked in both audit_care_output and audit_care_tone
    uuid_res = advisor.audit_care_output(
        "今晚泡杯热茶放松一下（ref: 123e4567-e89b-12d3-a456-426614174000）。"
    )
    assert uuid_res.passed is False
    assert "UUID_LEAK" in uuid_res.violations

    meta_tone = advisor.audit_care_tone(
        "今晚可以早点休息，已参考 authorization_snapshot 准备建议。",
        private_sources=[private_note],
    )
    assert meta_tone.passed is False
    assert "INTERNAL_METADATA_LEAK" in meta_tone.violations


def test_asset_manifests_and_tool_versions_are_1_2_0() -> None:
    import json

    root_manifest = json.loads((GROUP_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert root_manifest["version"] == "1.2.0"
    for agent_name in ("leader", "companion_listener", "care_strategist"):
        sub = json.loads((GROUP_ROOT / "agents" / agent_name / "manifest.json").read_text(encoding="utf-8"))
        assert sub["version"] == "1.2.0"
    assert coordinator.TOOL_VERSION == "1.2.0"
    assert drafts_mod.TOOL_VERSION == "1.2.0"
    assert advisor.TOOL_VERSION == "1.2.0"
