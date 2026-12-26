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
    assert init["result"]["serverInfo"]["version"] == "1.1.0"

    tools = router.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools and {t["name"] for t in tools["result"]["tools"]} == {
        "load_ace_playbook",
        "record_playbook_feedback",
        "prune_harmful_rules",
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
