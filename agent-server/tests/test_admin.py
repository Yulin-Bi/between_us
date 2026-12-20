"""Tests for zero-PII built-in admin monitoring dashboard endpoints."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.admin import AdminMonitorService, _inspect_backups
from app.config import Settings
from app.main import AppRuntime, create_app


def _make_client(
    *,
    admin_secret: str = "test-admin-secret-123",
    backup_dir: str = "",
) -> TestClient:
    settings = Settings(
        _env_file=None,
        admin_dashboard_secret=admin_secret,
        enable_background_workers=False,
        memory_vector_backend="memory",
        backup_dir=backup_dir or "/nonexistent-backups",
        llm_api_key="",
        database_url="",
    )
    rt = AppRuntime(settings)
    rt.worker_orchestrator.run_tasks = AsyncMock(  # type: ignore[method-assign]
        return_value={"memory": {"ok": True}, "recap": {"ok": True}}
    )
    app = create_app(runtime_override=rt)
    return TestClient(app)


def test_admin_page_returns_html_shell_with_noindex():
    with _make_client() as client:
        resp = client.get("/admin")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]
        assert "noindex" in resp.headers.get("x-robots-tag", "")
        assert "no-store" in resp.headers.get("cache-control", "")
        assert "知间" in resp.text


def test_admin_overview_enforces_secret():
    with _make_client(admin_secret="super-secret-xyz") as client:
        assert client.get("/v1/admin/overview").status_code == 401
        assert (
            client.get("/v1/admin/overview", headers={"X-Admin-Secret": "wrong"}).status_code
            == 401
        )
        ok = client.get(
            "/v1/admin/overview",
            headers={"X-Admin-Secret": "super-secret-xyz"},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["environment"] == "本地环境"
        assert "零原文" in body["privacyNotice"]
        assert body["system"]["uptimeSeconds"] >= 0
        assert body["database"]["connected"] is False
        assert "llm" in body["providers"]
        assert "embedding" in body["providers"]
        assert set(body["modelUsage"]) == {"platform", "personal", "other"}
        for counters in body["modelUsage"].values():
            assert counters["requests"] == counters["usageReported"] + counters["usageMissing"]
            assert all(value is None or type(value) in (int, float) for value in counters.values())
        assert set(body["modelUsageByTask"]) == {
            "platform", "personal", "alignment", "mediation", "memoReview", "emotionReview", "combinedReview",
            "advice", "care", "memory", "other",
        }
        for counters in body["modelUsageByTask"].values():
            assert counters["requests"] == counters["usageReported"] + counters["usageMissing"]
            assert 0 <= counters["truncated"] <= counters["requests"]
            assert all(value is None or type(value) in (int, float) for value in counters.values())
        assert body["scheduler"]["memoryWake"] == {
            "listening": False, "notifications": 0, "earlyPolls": 0, "disconnects": 0,
        }
        calls = body["embeddingCalls"]
        assert set(calls) == {
            "requests", "documents", "queries", "rateLimited", "retries", "cooldownBlocked",
            "failed", "elapsedMs", "requestsLast60s", "rateLimitedLast60s",
        }
        assert all(type(value) is int and value >= 0 for value in calls.values())
        usage = body["embeddingUsage"]
        assert set(usage) == {"requests", "usageReported", "usageMissing", "inputTokens"}
        assert calls["requests"] == usage["requests"] == usage["usageReported"] + usage["usageMissing"]
        assert all(type(value) is int and value >= 0 for value in usage.values())
        assert body["agentTraffic"]["active"] == 0
        assert body["foregroundAI"]["limit"] == 8
        assert body["foregroundAI"]["queue_limit"] == 40
        assert body["foregroundAI"]["platform_chat_burst_limit"] == 8
        assert body["foregroundAI"]["burst_queued"] == 0
        assert body["foregroundAI"]["lane_limit"] == 16
        assert body["foregroundAI"]["waiting"] == 0
        assert set(body["requestTimings"]) == {"auth", "aiQueue"}
        for row in body["requestTimings"].values():
            assert set(row) == {"samples", "p95Ms"}
        assert body["chatTimings"]["windowMinutes"] == 60
        assert set(body["chatTimings"]["buffered"]["firstAnswer"]) == {"samples", "p50Ms", "p95Ms"}


def test_admin_overview_returns_503_when_secret_unset():
    with _make_client(admin_secret="") as client:
        resp = client.get("/v1/admin/overview", headers={"X-Admin-Secret": "anything"})
        assert resp.status_code == 503


def test_admin_workers_run_requires_secret_and_dispatches():
    with _make_client(admin_secret="secret-ok") as client:
        assert (
            client.post("/v1/admin/workers/run", json={"tasks": ["memory"], "dryRun": True})
            .status_code
            == 401
        )
        resp = client.post(
            "/v1/admin/workers/run",
            headers={"X-Admin-Secret": "secret-ok"},
            json={"tasks": ["memory"], "dryRun": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["dryRun"] is True
        assert "memory" in data["results"]


def test_admin_drilldown_endpoints_require_secret_and_handle_no_db():
    with _make_client(admin_secret="secret-drill") as client:
        for path in [
            "/v1/admin/users",
            "/v1/admin/spaces",
            "/v1/admin/vectors",
            "/v1/admin/memories",
            "/v1/admin/jobs",
        ]:
            assert client.get(path).status_code == 401
            ok = client.get(path, headers={"X-Admin-Secret": "secret-drill"})
            assert ok.status_code == 200
            assert ok.json()["connected"] is False


def test_admin_job_view_passes_attention_filter(monkeypatch):
    list_jobs = AsyncMock(return_value={"connected": True})
    monkeypatch.setattr(AdminMonitorService, "list_jobs", list_jobs)
    with _make_client() as client:
        headers = {"X-Admin-Secret": "test-admin-secret-123"}
        assert client.get("/v1/admin/jobs?view=attention", headers=headers).status_code == 200
        assert client.get("/v1/admin/jobs?view=recent", headers=headers).status_code == 200
        assert client.get("/v1/admin/jobs?view=other", headers=headers).status_code == 422
    assert [call.kwargs["attention_only"] for call in list_jobs.await_args_list] == [True, False]


def _queue_monitor(monkeypatch, *, visible: bool, sources_visible: bool = True):
    service = AdminMonitorService(Settings(_env_file=None, database_url=""))
    engine = MagicMock()
    monkeypatch.setattr(service, "_get_engine", lambda: engine)
    stamp = datetime(2026, 12, 14, 6, 30, tzinfo=timezone.utc)
    calls = []

    async def execute(statement, params=None):
        sql = str(statement)
        result = MagicMock()
        rows = result.mappings.return_value
        rows.one.return_value = Counter()
        rows.all.return_value = []
        result.scalar_one.return_value = False
        if "row_security_active" in sql:
            rows.one.return_value = {
                "advice": visible, "advice_sources": sources_visible, "memory": visible, "vectors": visible,
            }
        elif "private.vector_changes" in sql:
            assert visible and "available_at <= now()" in sql
            rows.one.return_value = dict(cnt=3, oldest=stamp)
        elif "private.advice_source_events" in sql:
            assert visible and sources_visible and "waiting_threshold" in sql
            rows.one.return_value = dict(
                ready_count=0,
                ready_batches=0,
                ready_oldest=None,
                waiting_threshold_count=2,
                waiting_threshold_oldest=stamp,
            )
        elif "private.portrait_changes" in sql:
            calls.append(params["attention_only"])
            groups = [("portrait", "retry_due", 2), ("shared", "expired", 1), ("purge", "pending", 3)]
            if not params["attention_only"]:
                groups += [("portrait", "queued", 8), ("shared", "backoff", 12)]
            rows.all.return_value = [
                dict(kind=k, status=s, cnt=n, oldest=stamp, newest=stamp, source_id="private")
                for k, s, n in groups
            ]
        elif "private.user_worker_state" in sql:
            assert visible
            rows.one.return_value = dict(
                tracked_users=2, latest_consolidation_at=stamp, latest_mango_eval_at=None,
            )
        elif "private.advice_jobs" in sql:
            assert visible
        return result

    engine.connect.return_value.__aenter__.return_value.execute = execute
    return service, calls


@pytest.mark.asyncio
async def test_advice_source_permissions_do_not_hide_job_metrics_or_report_false_zero(monkeypatch):
    service, _ = _queue_monitor(monkeypatch, visible=True, sources_visible=False)
    queues = (await service.collect_database_metrics())["queues"]
    assert "adviceSources" not in queues["waiting"]
    assert queues["adviceJobs"] is not None


@pytest.mark.asyncio
async def test_admin_memory_queue_is_grouped_and_separate_from_ready_events(monkeypatch):
    service, calls = _queue_monitor(monkeypatch, visible=True)
    queues = (await service.collect_database_metrics())["queues"]
    assert queues["waiting"]["vectors"] == {"count": 3, "oldestCst": "2026-12-14 14:30 CST"}
    assert queues["waiting"]["adviceSources"] == {
        "count": 0,
        "oldestCst": None,
        "readyBatches": 0,
        "waitingThresholdCount": 2,
        "waitingThresholdOldestCst": "2026-12-14 14:30 CST",
    }
    assert queues["waiting"]["memoryEvents"] == {"count": 4, "oldestCst": "2026-12-14 14:30 CST"}
    assert queues["portraitChanges"] == {
        "count": 10, "oldestCst": "2026-12-14 14:30 CST", "byStatus": {"queued": 8, "retry_due": 2},
    }
    assert queues["workerState"]["latestConsolidationCst"] == "2026-12-14 14:30 CST"
    jobs = await service.list_jobs(attention_only=True, limit=1)
    assert jobs["memoryJobs"] == [{
        "kind": "portrait", "status": "retry_due", "count": 2,
        "oldestCst": "2026-12-14 14:30 CST", "newestCst": "2026-12-14 14:30 CST",
    }]
    assert len((await service.list_jobs())["memoryJobs"]) == 5
    assert calls == [False, True, False]


@pytest.mark.asyncio
async def test_admin_does_not_report_rls_filtered_queues_as_empty(monkeypatch):
    service, calls = _queue_monitor(monkeypatch, visible=False)
    queues = (await service.collect_database_metrics())["queues"]
    assert "vectors" not in queues["waiting"]
    assert "adviceSources" not in queues["waiting"]
    assert "memoryEvents" not in queues["waiting"]
    assert queues["portraitChanges"] is queues["workerState"] is queues["adviceJobs"] is None
    jobs = await service.list_jobs()
    assert jobs["connected"]
    assert jobs["adviceJobsAvailable"] is False
    assert jobs["memoryJobs"] is None
    assert calls == []


def test_restore_record_is_independent_of_the_latest_backup(tmp_path: Path):
    (tmp_path / "zhijian-pg-latest.dump").write_bytes(b"latest")
    record = tmp_path / "restore-drill.latest"
    assert _inspect_backups(str(tmp_path))["lastRestore"] is None
    record.write_text("2026-12-10T03:30:00Z\nzhijian-pg-verified.dump\n", encoding="utf-8")
    info = _inspect_backups(str(tmp_path))
    assert info["latest"]["filename"] == "zhijian-pg-latest.dump"
    assert info["lastRestore"] == {
        "checkedAtCst": "2026-12-10 11:30 CST",
        "archive": "zhijian-pg-verified.dump",
    }
    record.write_text("2026-12-10T03:30:00Z\n../outside.dump\n", encoding="utf-8")
    assert _inspect_backups(str(tmp_path))["lastRestore"] is None


def test_inspect_backups_picks_latest_gz_file(tmp_path: Path):
    f1 = tmp_path / "zhijian-pg-20261209T033000Z.sql.gz"
    f2 = tmp_path / "zhijian-pg-20261210T033000Z.sql.gz"
    f1.write_bytes(b"old-backup")
    f2.write_bytes(b"new-backup-payload" * 50)
    # Ensure f2 has a strictly newer mtime
    import os

    os.utime(f1, (1_700_000_000, 1_700_000_000))
    os.utime(f2, (1_800_000_000, 1_800_000_000))

    info = _inspect_backups(str(tmp_path))
    assert info["available"] is True
    assert info["count"] == 2
    assert info["latest"]["filename"] == f2.name
    assert info["latest"]["sizeKb"] > 0

    svc = AdminMonitorService(Settings(_env_file=None, backup_dir=str(tmp_path)))
    sys_info = svc.collect_system()
    assert sys_info["backups"]["latest"]["filename"] == f2.name
