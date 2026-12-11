"""Tests for zero-PII built-in admin monitoring dashboard endpoints."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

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
