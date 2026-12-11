"""Zero-PII operational monitoring service for 知间（Between Us）admin dashboard.

Strictly enforces privacy boundaries:
- Queries ONLY aggregate counts, status histograms, timestamps, DB sizes, and error codes.
- NEVER queries or returns user emails, nicknames, private notes, memos, chats, or memory texts.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import Settings

logger = logging.getLogger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))
_BALANCE_CACHE_TTL_SECONDS = 300.0


def _normalize_async_db_url(raw_url: str) -> str:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def _read_linux_meminfo() -> dict[str, Any] | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.exists():
        return None
    values_kb: dict[str, int] = {}
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split(":")
            if len(parts) != 2:
                continue
            key = parts[0].strip()
            num = parts[1].strip().split()[0]
            if num.isdigit():
                values_kb[key] = int(num)
    except OSError:
        return None

    total_kb = values_kb.get("MemTotal", 0)
    avail_kb = values_kb.get("MemAvailable", values_kb.get("MemFree", 0))
    swap_total_kb = values_kb.get("SwapTotal", 0)
    swap_free_kb = values_kb.get("SwapFree", 0)
    if total_kb <= 0:
        return None

    used_kb = max(0, total_kb - avail_kb)
    swap_used_kb = max(0, swap_total_kb - swap_free_kb)
    return {
        "totalMb": round(total_kb / 1024, 1),
        "usedMb": round(used_kb / 1024, 1),
        "availableMb": round(avail_kb / 1024, 1),
        "usedPercent": round(used_kb / total_kb * 100, 1),
        "swapTotalMb": round(swap_total_kb / 1024, 1),
        "swapUsedMb": round(swap_used_kb / 1024, 1),
    }


def _read_loadavg() -> list[float] | None:
    try:
        return [round(v, 2) for v in os.getloadavg()]
    except (AttributeError, OSError):
        return None


def _inspect_backups(backup_dir: str) -> dict[str, Any]:
    path = Path(backup_dir)
    if not path.exists() or not path.is_dir():
        return {"available": False, "count": 0, "latest": None}

    files = sorted(
        path.glob("zhijian-pg-*.sql.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not files:
        return {"available": True, "count": 0, "latest": None}

    latest = files[0]
    st = latest.stat()
    mtime_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    age_hours = round((datetime.now(timezone.utc) - mtime_dt).total_seconds() / 3600, 1)
    return {
        "available": True,
        "count": len(files),
        "latest": {
            "filename": latest.name,
            "sizeKb": round(st.st_size / 1024, 1),
            "createdAtCst": mtime_dt.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S CST"),
            "ageHours": age_hours,
            "stale": age_hours > 30,
        },
    }


class AdminMonitorService:
    """Collects non-PII infrastructure, aggregate business, worker, and balance metrics."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._started_at = time.monotonic()
        self._engine: AsyncEngine | None = None
        self._balance_cache: dict[str, Any] | None = None
        self._balance_cached_at: float = 0.0

    def _get_engine(self) -> AsyncEngine | None:
        if not self._settings.database_url:
            return None
        if self._engine is None:
            self._engine = create_async_engine(
                _normalize_async_db_url(self._settings.database_url),
                pool_size=2,
                max_overflow=2,
                pool_pre_ping=True,
            )
        return self._engine

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None

    def collect_system(self) -> dict[str, Any]:
        disk_root = Path("/")
        disk: dict[str, Any] | None = None
        try:
            usage = shutil.disk_usage(disk_root)
            disk = {
                "totalGb": round(usage.total / (1024**3), 1),
                "usedGb": round(usage.used / (1024**3), 1),
                "freeGb": round(usage.free / (1024**3), 1),
                "usedPercent": round(usage.used / usage.total * 100, 1) if usage.total else 0.0,
            }
        except OSError:
            disk = None

        return {
            "uptimeSeconds": int(time.monotonic() - self._started_at),
            "serverTimeCst": datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S CST"),
            "memory": _read_linux_meminfo(),
            "loadAvg": _read_loadavg(),
            "disk": disk,
            "backups": _inspect_backups(self._settings.backup_dir),
        }

    async def fetch_provider_status(self, *, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not force_refresh
            and self._balance_cache is not None
            and (now - self._balance_cached_at) < _BALANCE_CACHE_TTL_SECONDS
        ):
            return self._balance_cache

        llm_base = self._settings.llm_api_base.rstrip("/")
        embed_base = self._settings.embedding_api_base.rstrip("/")

        deepseek_info: dict[str, Any] = {
            "supported": "deepseek.com" in llm_base.lower(),
            "status": "unconfigured",
            "balances": [],
            "error": None,
        }

        if deepseek_info["supported"] and self._settings.llm_api_key:
            balance_url = "https://api.deepseek.com/user/balance"
            try:
                async with httpx.AsyncClient(timeout=6.0) as client:
                    resp = await client.get(
                        balance_url,
                        headers={"Authorization": f"Bearer {self._settings.llm_api_key}"},
                    )
                if resp.status_code == 200:
                    payload = resp.json()
                    deepseek_info["status"] = (
                        "available" if payload.get("is_available") else "exhausted"
                    )
                    deepseek_info["balances"] = [
                        {
                            "currency": item.get("currency", "CNY"),
                            "total": item.get("total_balance", "0"),
                            "granted": item.get("granted_balance", "0"),
                            "toppedUp": item.get("topped_up_balance", "0"),
                        }
                        for item in payload.get("balance_infos", [])
                    ]
                else:
                    deepseek_info["status"] = "error"
                    deepseek_info["error"] = f"HTTP {resp.status_code}"
            except Exception as exc:
                deepseek_info["status"] = "error"
                deepseek_info["error"] = type(exc).__name__

        embed_provider = (
            "阿里云百炼 (DashScope)"
            if "dashscope" in embed_base.lower()
            else ("SiliconFlow" if "siliconflow" in embed_base.lower() else "OpenAI-Compatible")
        )
        embed_balance_note = (
            "百炼模型 API Key 不提供余额查询接口，请到阿里云费用中心查看"
            if "dashscope" in embed_base.lower()
            else "已配置"
        )

        result = {
            "llm": {
                "provider": self._settings.llm_provider,
                "model": self._settings.llm_model,
                "configured": self._settings.llm_configured,
                "balance": deepseek_info,
            },
            "embedding": {
                "provider": embed_provider,
                "model": self._settings.embedding_model,
                "dim": self._settings.embedding_dim,
                "configured": self._settings.embedding_configured,
                "note": embed_balance_note,
            },
            "cachedAtCst": datetime.now(BEIJING_TZ).strftime("%H:%M:%S CST"),
        }
        self._balance_cache = result
        self._balance_cached_at = now
        return result

    async def collect_database_metrics(self) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "error": "DATABASE_URL 未配置"}

        try:
            async with engine.connect() as conn:
                # 1. PostgreSQL health & size
                db_row = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                              pg_database_size(current_database()) AS db_bytes,
                              (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS total_conns,
                              (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'active') AS active_conns
                            """
                        )
                    )
                ).mappings().one()

                # 2. Aggregate business counts (ZERO PII / ZERO user content)
                biz_row = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                              (SELECT count(*) FROM auth.users) AS users_total,
                              (SELECT count(*) FROM auth.users WHERE confirmed_at IS NOT NULL) AS users_confirmed,
                              (SELECT count(*) FROM auth.users WHERE created_at >= now() - interval '7 days') AS users_7d,
                              (SELECT count(*) FROM auth.users WHERE created_at >= now() - interval '24 hours') AS users_24h,
                              (SELECT count(*) FROM public.deletion_requests) AS deletion_pending,

                              (SELECT count(*) FROM public.relationships) AS spaces_total,
                              (SELECT count(*) FROM public.relationships WHERE coalesce(is_companion, false) = false) AS spaces_two_person,
                              (SELECT count(*) FROM public.relationships WHERE coalesce(is_companion, false) = true) AS spaces_companion,

                              (SELECT count(*) FROM public.agent_threads) AS threads_total,
                              (SELECT count(*) FROM public.agent_messages) AS messages_total,
                              (SELECT count(*) FROM public.agent_messages WHERE created_at >= now() - interval '7 days') AS messages_7d,
                              (SELECT count(*) FROM public.agent_messages WHERE created_at >= now() - interval '24 hours') AS messages_24h,

                              (SELECT count(*) FROM public.private_notes) AS notes_total,
                              (SELECT count(*) FROM public.private_notes WHERE created_at >= now() - interval '7 days') AS notes_7d,

                              (SELECT count(*) FROM public.personal_items) AS items_total,
                              (SELECT count(*) FROM public.personal_items WHERE kind = 'todo' AND completed_at IS NULL) AS todos_open,
                              (SELECT count(*) FROM public.personal_items WHERE kind = 'todo' AND completed_at IS NOT NULL) AS todos_done,
                              (SELECT count(*) FROM public.personal_items WHERE kind = 'memo') AS memos_total,
                              (SELECT count(*) FROM public.personal_items WHERE created_at >= now() - interval '7 days') AS items_7d,

                              (SELECT count(*) FROM public.relationship_wish_cards) AS cards_total,
                              (SELECT count(*) FROM public.relationship_wish_cards WHERE created_at >= now() - interval '7 days') AS cards_7d,

                              (SELECT count(*) FROM public.negotiations) AS negotiations_total,
                              (SELECT count(*) FROM public.negotiations WHERE status IN ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING')) AS negotiations_active,
                              (SELECT count(*) FROM public.negotiations WHERE status = 'AGREED') AS negotiations_agreed,

                              (SELECT count(*) FROM public.personal_reviews) AS reviews_total,
                              (SELECT count(*) FROM public.personal_reviews WHERE created_at >= now() - interval '7 days') AS reviews_7d,

                              (SELECT count(*) FROM public.relationship_advice) AS advice_total,
                              (SELECT count(*) FROM public.relationship_advice WHERE accepted = true) AS advice_accepted,
                              (SELECT count(*) FROM public.relationship_advice WHERE created_at >= now() - interval '7 days') AS advice_7d,

                              (SELECT count(*) FROM private.memory_units WHERE lifecycle_state = 'active') AS memories_active,
                              (SELECT count(*) FROM private.memory_units WHERE lifecycle_state = 'active' AND confirmation_state = 'confirmed') AS memories_confirmed,
                              (SELECT count(*) FROM private.memory_units WHERE lifecycle_state = 'active' AND scope_type = 'personal') AS memories_personal,
                              (SELECT count(*) FROM private.memory_units WHERE lifecycle_state = 'active' AND scope_type = 'shared') AS memories_shared,
                              (SELECT count(*) FROM private.openjiuwen_memory_vectors) AS vectors_total,
                              (SELECT count(*) FROM private.ace_advice_playbooks) AS playbooks_total
                            """
                        )
                    )
                ).mappings().one()

                # 3. Job queues & worker state
                review_jobs = (
                    await conn.execute(
                        text("SELECT status, count(*) AS cnt FROM public.review_jobs GROUP BY status")
                    )
                ).mappings().all()
                recent_review_errors = (
                    await conn.execute(
                        text(
                            """
                            SELECT scope, error_code, created_at
                            FROM public.review_jobs
                            WHERE status = 'failed' AND created_at >= now() - interval '7 days'
                            ORDER BY created_at DESC
                            LIMIT 5
                            """
                        )
                    )
                ).mappings().all()
                advice_jobs = (
                    await conn.execute(
                        text("SELECT status, count(*) AS cnt FROM private.advice_jobs GROUP BY status")
                    )
                ).mappings().all()
                memory_batches = (
                    await conn.execute(
                        text("SELECT status, count(*) AS cnt FROM private.memory_daily_batches GROUP BY status")
                    )
                ).mappings().all()
                worker_state_row = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                              count(*) AS tracked_users,
                              max(last_memory_consolidated_at) AS latest_consolidation_at,
                              max(last_mango_evaluated_at) AS latest_mango_eval_at
                            FROM private.user_worker_state
                            """
                        )
                    )
                ).mappings().one()

                # 4. 7-day Beijing-time daily activity trend (pure date counts)
                trend_rows = (
                    await conn.execute(
                        text(
                            """
                            WITH days AS (
                              SELECT generate_series(
                                (now() AT TIME ZONE 'Asia/Shanghai')::date - interval '6 days',
                                (now() AT TIME ZONE 'Asia/Shanghai')::date,
                                interval '1 day'
                              )::date AS day
                            )
                            SELECT
                              to_char(d.day, 'MM-DD') AS label,
                              coalesce((SELECT count(*) FROM public.agent_messages m WHERE (m.created_at AT TIME ZONE 'Asia/Shanghai')::date = d.day), 0) AS messages,
                              coalesce((SELECT count(*) FROM public.private_notes n WHERE (n.created_at AT TIME ZONE 'Asia/Shanghai')::date = d.day), 0) AS notes,
                              coalesce((SELECT count(*) FROM public.personal_items i WHERE (i.created_at AT TIME ZONE 'Asia/Shanghai')::date = d.day), 0) AS items,
                              coalesce((SELECT count(*) FROM public.relationship_wish_cards c WHERE (c.created_at AT TIME ZONE 'Asia/Shanghai')::date = d.day), 0) AS cards
                            FROM days d
                            ORDER BY d.day ASC
                            """
                        )
                    )
                ).mappings().all()

            def _fmt_cst(ts: datetime | None) -> str | None:
                if ts is None:
                    return None
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                return ts.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M CST")

            return {
                "connected": True,
                "db": {
                    "sizeMb": round(int(db_row["db_bytes"]) / (1024 * 1024), 2),
                    "totalConnections": int(db_row["total_conns"]),
                    "activeConnections": int(db_row["active_conns"]),
                },
                "users": {
                    "total": int(biz_row["users_total"]),
                    "confirmed": int(biz_row["users_confirmed"]),
                    "new7d": int(biz_row["users_7d"]),
                    "new24h": int(biz_row["users_24h"]),
                    "pendingDeletions": int(biz_row["deletion_pending"]),
                },
                "spaces": {
                    "total": int(biz_row["spaces_total"]),
                    "twoPerson": int(biz_row["spaces_two_person"]),
                    "companion": int(biz_row["spaces_companion"]),
                },
                "activity": {
                    "threadsTotal": int(biz_row["threads_total"]),
                    "messagesTotal": int(biz_row["messages_total"]),
                    "messages7d": int(biz_row["messages_7d"]),
                    "messages24h": int(biz_row["messages_24h"]),
                    "notesTotal": int(biz_row["notes_total"]),
                    "notes7d": int(biz_row["notes_7d"]),
                    "itemsTotal": int(biz_row["items_total"]),
                    "todosOpen": int(biz_row["todos_open"]),
                    "todosDone": int(biz_row["todos_done"]),
                    "memosTotal": int(biz_row["memos_total"]),
                    "items7d": int(biz_row["items_7d"]),
                    "cardsTotal": int(biz_row["cards_total"]),
                    "cards7d": int(biz_row["cards_7d"]),
                    "negotiationsTotal": int(biz_row["negotiations_total"]),
                    "negotiationsActive": int(biz_row["negotiations_active"]),
                    "negotiationsAgreed": int(biz_row["negotiations_agreed"]),
                    "reviewsTotal": int(biz_row["reviews_total"]),
                    "reviews7d": int(biz_row["reviews_7d"]),
                    "adviceTotal": int(biz_row["advice_total"]),
                    "adviceAccepted": int(biz_row["advice_accepted"]),
                    "advice7d": int(biz_row["advice_7d"]),
                },
                "memory": {
                    "activeTotal": int(biz_row["memories_active"]),
                    "confirmed": int(biz_row["memories_confirmed"]),
                    "personal": int(biz_row["memories_personal"]),
                    "shared": int(biz_row["memories_shared"]),
                    "vectorsTotal": int(biz_row["vectors_total"]),
                    "playbooksTotal": int(biz_row["playbooks_total"]),
                },
                "queues": {
                    "reviewJobs": {r["status"]: int(r["cnt"]) for r in review_jobs},
                    "recentReviewErrors": [
                        {
                            "scope": r["scope"],
                            "errorCode": r["error_code"] or "UNKNOWN",
                            "createdAtCst": _fmt_cst(r["created_at"]),
                        }
                        for r in recent_review_errors
                    ],
                    "adviceJobs": {r["status"]: int(r["cnt"]) for r in advice_jobs},
                    "memoryDailyBatches": {r["status"]: int(r["cnt"]) for r in memory_batches},
                    "workerState": {
                        "trackedUsers": int(worker_state_row["tracked_users"]),
                        "latestConsolidationCst": _fmt_cst(
                            worker_state_row["latest_consolidation_at"]
                        ),
                        "latestMangoEvalCst": _fmt_cst(worker_state_row["latest_mango_eval_at"]),
                    },
                },
                "trend7d": [
                    {
                        "label": str(r["label"]),
                        "messages": int(r["messages"]),
                        "notes": int(r["notes"]),
                        "items": int(r["items"]),
                        "cards": int(r["cards"]),
                    }
                    for r in trend_rows
                ],
            }
        except Exception as exc:
            logger.warning("Admin database metrics query failed: %s", exc)
            return {"connected": False, "error": f"{type(exc).__name__}: {exc}"}

    async def build_overview(self, *, force_refresh_balance: bool = False) -> dict[str, Any]:
        system = self.collect_system()
        db_metrics = await self.collect_database_metrics()
        providers = await self.fetch_provider_status(force_refresh=force_refresh_balance)
        return {
            "privacyNotice": "零原文监控模式：仅统计聚合计数、任务状态与资源水位，不读取任何用户私人文本。",
            "system": system,
            "providers": providers,
            "scheduler": {
                "enabled": self._settings.enable_background_workers,
                "heartbeatMinutes": self._settings.worker_interval_minutes,
                "memoryIntervalHours": self._settings.memory_consolidation_interval_hours,
                "memoryMinItems": self._settings.memory_consolidation_min_items,
                "memoryOffpeakOnly": self._settings.memory_consolidation_offpeak_only,
                "mangoWindowsCst": sorted(self._settings.mango_care_window_hour_set),
                "mangoCooldownHours": self._settings.mango_care_cooldown_hours,
            },
            "database": db_metrics,
        }
