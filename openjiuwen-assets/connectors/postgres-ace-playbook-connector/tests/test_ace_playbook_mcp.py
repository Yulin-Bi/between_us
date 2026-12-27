from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

CONN_ROOT = Path(__file__).resolve().parents[1]


def _load_server():
    spec = importlib.util.spec_from_file_location(
        "ace_playbook_mcp", CONN_ROOT / "server" / "ace_playbook_mcp.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ace_playbook_mcp"] = mod
    spec.loader.exec_module(mod)
    return mod


mcp = _load_server()


def test_sqlite_persistence_feedback_evolution_dedup_and_pruning(tmp_path: Path) -> None:
    db_file = tmp_path / "ace.db"
    backend = mcp.create_backend_from_dsn(f"sqlite:///{db_file}")
    svc = mcp.AcePlaybookService(backend)

    # First load auto-seeds 3 baseline rules
    loaded = svc.load_ace_playbook(workspace_id="rel_demo")
    assert loaded["total_rules"] == 3
    assert len(loaded["active_rules"]) == 3
    assert loaded["scoring_model"] == "bayesian_freshness_v1"

    # Record not_helpful + distilled rule
    res1 = svc.record_playbook_feedback(
        workspace_id="rel_demo",
        vote="not_helpful",
        applied_rule_ids=["seed_3"],
        distilled_rule={
            "section": "avoidance",
            "content": "工作日晚上十点后避免推荐外出夜宵或长距离散步。",
        },
    )
    assert res1["distilled_rule"] is not None
    evolved_id = res1["distilled_rule"]["id"]
    assert res1["total_rules"] == 4

    # Near-duplicate distilled rule is deduplicated
    res2 = svc.record_playbook_feedback(
        workspace_id="rel_demo",
        vote="not_helpful",
        applied_rule_ids=[evolved_id],
        distilled_rule={
            "section": "avoidance",
            "content": "工作日晚上十点后避免推荐外出夜宵或长距离散步",
        },
    )
    assert res2["distilled_rule"] is None
    assert res2["total_rules"] == 4

    # Repeated negative feedback demotes and prunes evolved rule while preserving seed rules
    for _ in range(3):
        svc.record_playbook_feedback(
            workspace_id="rel_demo",
            vote="not_helpful",
            applied_rule_ids=[evolved_id],
        )
    active = svc.load_ace_playbook(workspace_id="rel_demo")["active_rules"]
    assert all(r["id"] != evolved_id for r in active)

    pruned = svc.prune_harmful_rules(workspace_id="rel_demo", threshold=3)
    assert evolved_id in pruned["pruned_rule_ids"]
    assert pruned["remaining_rules"] == 3

    # Re-open from disk to prove real SQLite persistence
    backend.close()
    reopened = mcp.create_backend_from_dsn(f"sqlite:///{db_file}")
    snap = mcp.AcePlaybookService(reopened).export_playbook_snapshot(workspace_id="rel_demo")
    assert snap["total_rules"] == 3
    assert "section_baselines" in snap
    reopened.close()


def test_bayesian_smoothing_freshness_debounce_and_exploration_quota() -> None:
    # Cold-start stability: 1 single vote does not swing validity to 1.0 or 0.0
    v_one_pos = mcp.bayesian_validity(1.0, 0.0, baseline=0.5, k=2.0)
    v_one_neg = mcp.bayesian_validity(0.0, 1.0, baseline=0.5, k=2.0)
    assert v_one_pos == pytest.approx(2.0 / 3.0, abs=1e-4)
    assert v_one_neg == pytest.approx(1.0 / 3.0, abs=1e-4)

    # 30-day freshness decay halves after 30 days
    f30 = mcp.freshness_decay("2026-11-26T00:00:00Z", now="2026-12-26T00:00:00Z", half_life_days=30.0)
    assert f30 == pytest.approx(0.5, abs=0.01)

    svc = mcp.AcePlaybookService(mcp.create_backend_from_dsn("memory://"))
    svc.load_ace_playbook(workspace_id="ws_bayes", now="2026-12-01T00:00:00Z")

    # Add two brand-new evolved rules inside the 7-day isolation window
    r1 = svc.record_playbook_feedback(
        workspace_id="ws_bayes",
        vote="helpful",
        applied_rule_ids=["seed_1"],
        enforce_debounce=True,
        now="2026-12-24T00:00:00Z",
        distilled_rule={"section": "tone", "content": "对方很累时用一句话问候即可，不展开长建议。"},
    )
    assert r1["updated_rule_ids"] == ["seed_1"]
    assert r1["debounced_rule_ids"] == []

    # Same rule voted again 1 day later is debounced by the 7-day window
    r2 = svc.record_playbook_feedback(
        workspace_id="ws_bayes",
        vote="helpful",
        applied_rule_ids=["seed_1"],
        enforce_debounce=True,
        now="2026-12-25T00:00:00Z",
        distilled_rule={"section": "timing", "content": "晚间十一点后推迟到次日上午再温柔提醒。"},
    )
    assert r2["updated_rule_ids"] == []
    assert r2["debounced_rule_ids"] == ["seed_1"]

    # During 7-day isolation, exploration_quota=1 admits at most 1 newly isolated evolved rule
    loaded = svc.load_ace_playbook(
        workspace_id="ws_bayes",
        limit=8,
        exploration_quota=1,
        now="2026-12-26T00:00:00Z",
    )
    evolved_active = [r for r in loaded["active_rules"] if r["id"].startswith("ace_")]
    assert len(evolved_active) == 1


def test_stdio_mcp_jsonrpc_protocol() -> None:
    svc = mcp.AcePlaybookService(mcp.create_backend_from_dsn("memory://"))
    router = mcp.StdioMcpRouter(svc)

    init = router.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init and init["result"]["serverInfo"]["name"] == "postgres-ace-playbook-connector"
    assert init["result"]["serverInfo"]["version"] == "1.2.0"
    assert mcp.VERSION == "1.2.0"

    tools = router.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools and {t["name"] for t in tools["result"]["tools"]} == {
        "load_ace_playbook",
        "record_playbook_feedback",
        "prune_harmful_rules",
        "delete_playbook_rule",
        "export_playbook_snapshot",
    }

    call = router.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "load_ace_playbook", "arguments": {"workspace_id": "ws_1"}},
        }
    )
    assert call and call["result"]["isError"] is False
    parsed = json.loads(call["result"]["content"][0]["text"])
    assert parsed["workspace_id"] == "ws_1"
    assert len(parsed["active_rules"]) == 3


def test_delete_playbook_rule_workspace_isolation_and_mcp_call(tmp_path: Path) -> None:
    db_file = tmp_path / "ace_delete.db"
    backend = mcp.create_backend_from_dsn(f"sqlite:///{db_file}")
    svc = mcp.AcePlaybookService(backend)
    router = mcp.StdioMcpRouter(svc)

    # Seed workspace A and B with distinct distilled rules
    fb_a = svc.record_playbook_feedback(
        workspace_id="ws_alpha",
        vote="helpful",
        distilled_rule={"section": "tone", "content": "周末早上十点前不要发工作相关提醒。"},
    )
    rule_a = fb_a["distilled_rule"]["id"]
    fb_b = svc.record_playbook_feedback(
        workspace_id="ws_beta",
        vote="helpful",
        distilled_rule={"section": "timing", "content": "下午茶时段优先建议轻松散步五分钟。"},
    )
    rule_b = fb_b["distilled_rule"]["id"]

    # Cross-workspace deletion MUST be blocked and return deleted=False
    cross = svc.delete_playbook_rule("ws_beta", rule_a)
    assert cross["deleted"] is False
    assert cross["workspace_id"] == "ws_beta"
    assert any(r["id"] == rule_a for r in svc.load_ace_playbook(workspace_id="ws_alpha")["active_rules"])

    # Uninitialized workspace deletion returns deleted=False without creating phantom rows
    phantom = svc.delete_playbook_rule("ws_never_created", "seed_1")
    assert phantom["deleted"] is False
    assert backend.load_rules("ws_never_created") == []

    # Same-workspace deletion via MCP JSON-RPC succeeds and persists in SQLite
    del_resp = router.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "delete_playbook_rule",
                "arguments": {"workspace_id": "ws_alpha", "rule_id": rule_a},
            },
        }
    )
    assert del_resp and del_resp["result"]["isError"] is False
    del_payload = json.loads(del_resp["result"]["content"][0]["text"])
    assert del_payload["deleted"] is True
    assert del_payload["remaining_rules"] == 3

    # Second deletion of same rule is idempotent (deleted=False)
    again = svc.delete_playbook_rule(workspace_id="ws_alpha", rule_id=rule_a)
    assert again["deleted"] is False

    # Workspace B's rule remains untouched after reopening from disk
    backend.close()
    reopened = mcp.create_backend_from_dsn(f"sqlite:///{db_file}")
    svc2 = mcp.AcePlaybookService(reopened)
    assert all(r["id"] != rule_a for r in svc2.load_ace_playbook(workspace_id="ws_alpha")["active_rules"])
    assert any(r["id"] == rule_b for r in svc2.load_ace_playbook(workspace_id="ws_beta")["active_rules"])
    reopened.close()

    # Invalid arguments return MCP error
    bad_resp = router.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "delete_playbook_rule",
                "arguments": {"workspace_id": "ws_alpha", "rule_id": "   "},
            },
        }
    )
    assert bad_resp and bad_resp["result"]["isError"] is True


def test_format_personal_style_guidance_and_owner_isolation() -> None:
    playbook = mcp.PersonalStylePlaybook()
    t0 = "2026-12-10T10:00:00Z"
    t1 = "2026-12-20T10:00:00Z"
    now = "2026-12-26T10:00:00Z"

    # Owner A prefers concise + solution_first + structured_brief + morning_gentle
    assert playbook.record_signal("owner_a", "verbosity", "concise", outcome="helpful", now=t0)
    assert playbook.record_signal("owner_a", "verbosity", "concise", outcome="helpful", now=t1)
    assert playbook.record_signal("owner_a", "verbosity", "detailed", outcome="harmful", now=t1)
    assert playbook.record_signal("owner_a", "empathy_ratio", "solution_first", outcome="helpful", now=t1)
    assert playbook.record_signal("owner_a", "recap_tone", "structured_brief", outcome="helpful", now=t1)
    assert playbook.record_signal("owner_a", "proactive_timing", "morning_gentle", outcome="helpful", now=t1)

    # Owner B prefers detailed + empathy_first (strictly isolated from Owner A)
    assert playbook.record_signal("owner_b", "verbosity", "detailed", outcome="helpful", now=t1)
    assert playbook.record_signal("owner_b", "empathy_ratio", "empathy_first", outcome="helpful", now=t1)

    guidance_a = playbook.format_guidance("owner_a", max_rules=4, max_chars=80, now=now)
    assert len(guidance_a) == 4
    assert mcp.STYLE_OPTION_GUIDANCE["verbosity"]["concise"] in guidance_a
    assert mcp.STYLE_OPTION_GUIDANCE["verbosity"]["detailed"] not in guidance_a
    assert mcp.STYLE_OPTION_GUIDANCE["empathy_ratio"]["solution_first"] in guidance_a
    assert mcp.STYLE_OPTION_GUIDANCE["recap_tone"]["structured_brief"] in guidance_a
    assert mcp.STYLE_OPTION_GUIDANCE["proactive_timing"]["morning_gentle"] in guidance_a

    # Zero internal IDs or option keys leak into guidance strings
    joined_a = "\n".join(guidance_a)
    for forbidden in ("owner_a", "concise", "solution_first", "structured_brief", "morning_gentle", "utility_meta"):
        assert forbidden not in joined_a

    # Owner B gets only Owner B's style, and erasing Owner A does not touch Owner B
    assert playbook.erase_owner("owner_a") > 0
    assert playbook.format_guidance("owner_a", now=now) == []
    guidance_b = playbook.format_guidance("owner_b", now=now)
    assert mcp.STYLE_OPTION_GUIDANCE["verbosity"]["detailed"] in guidance_b
    assert mcp.STYLE_OPTION_GUIDANCE["empathy_ratio"]["empathy_first"] in guidance_b

    # Direct format_personal_style_guidance: Bayesian best-per-dim, low-utility/ID/credential/max_chars filtering
    rows = [
        # Competing options in verbosity: concise (pos=3, neg=0) beats balanced (pos=1, neg=0)
        {
            "dimension": "verbosity",
            "option_key": "balanced",
            "utility_meta": {"weighted_pos": 1.0, "weighted_neg": 0.0, "last_positive_at": now},
        },
        {
            "dimension": "verbosity",
            "option_key": "concise",
            "utility_meta": {"weighted_pos": 3.0, "weighted_neg": 0.0, "last_positive_at": now},
        },
        # Net negative option is excluded
        {
            "dimension": "recap_tone",
            "option_key": "calm_reflective",
            "utility_meta": {"weighted_pos": 0.0, "weighted_neg": 2.0, "last_positive_at": now},
        },
        # Low utility_score (< 0.45) is excluded
        {
            "dimension": "proactive_timing",
            "option_key": "low_frequency",
            "utility_score": 0.3,
        },
        # Explicit content rows with UUID, internal ID, or credential are dropped
        {"content": "请参考 123e4567-e89b-12d3-a456-426614174000 调整语气", "utility_score": 0.95},
        {"content": "沿用 ace_1a2b3c4d 规则保持简短", "utility_score": 0.95},
        {"content": "使用密钥 sk-proj-abcdefghijklmnop123456 响应", "utility_score": 0.95},
        {"content": "温和简短回应" * 10, "utility_score": 0.8},
    ]
    formatted = mcp.format_personal_style_guidance(rows, max_rules=4, max_chars=24, now=now)
    assert len(formatted) == 2
    assert all(len(line) <= 24 for line in formatted)
    assert all("123e4567" not in line and "ace_1a2b3c4d" not in line and "sk-proj" not in line for line in formatted)
    assert formatted[0].startswith("表达篇幅偏精简凝练")
