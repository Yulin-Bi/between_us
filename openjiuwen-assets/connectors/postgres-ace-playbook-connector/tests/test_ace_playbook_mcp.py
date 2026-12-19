from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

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

    # Record helpful + distilled rule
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
    reopened.close()


def test_stdio_mcp_jsonrpc_protocol() -> None:
    svc = mcp.AcePlaybookService(mcp.create_backend_from_dsn("memory://"))
    router = mcp.StdioMcpRouter(svc)

    init = router.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init and init["result"]["serverInfo"]["name"] == "postgres-ace-playbook-connector"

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
