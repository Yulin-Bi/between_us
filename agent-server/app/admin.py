"""Operational monitoring & drill-down inspection service for 知间（Between Us）admin dashboard.

Design inspired by PocketBase Admin UI (master-detail tables & slide-over drawers),
Beszel (lightweight resource & container/DB gauges), and Umami (multi-range axis charts).
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.chat_metrics import chat_metrics
from app.config import Settings
from app.embedding import embedding_metrics, embedding_usage_metrics
from app.model_metrics import model_metrics
from app.llm_usage import task_usage_metrics, usage_metrics
from app.recall_metrics import recall_metrics
from app.traffic_metrics import ai_queue, auth_checks, traffic

logger = logging.getLogger(__name__)

BEIJING_TZ = timezone(timedelta(hours=8))
_SYSTEM_BOT_USER_ID = "00000000-0000-4000-8000-0000000000a1"
_BALANCE_CACHE_TTL_SECONDS = 300.0

# Group counters by table. Scalar subqueries evaluate the rolling cutoffs once.
_BUSINESS_SQL = """
SELECT
  users.*, spaces.*, messages.*, notes.*, items.*, cards.*, negotiations.*,
  reviews.*, advice.*, memories.*,
  (SELECT count(*) FROM public.deletion_requests) AS deletion_pending,
  (SELECT count(*) FROM public.agent_threads) AS threads_total,
  (SELECT count(*) FROM private.openjiuwen_memory_vectors) AS vectors_total,
  (SELECT count(*) FROM private.ace_advice_playbooks) AS playbooks_total
FROM (
  SELECT count(*) AS users_total,
         count(*) FILTER (WHERE confirmed_at IS NOT NULL) AS users_confirmed,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS users_7d,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '24 hours')) AS users_24h
  FROM auth.users WHERE id <> '00000000-0000-4000-8000-0000000000a1'
) users
CROSS JOIN (
  SELECT count(*) AS spaces_total,
         count(*) FILTER (WHERE is_companion IS NOT TRUE) AS spaces_two_person,
         count(*) FILTER (WHERE is_companion IS TRUE) AS spaces_companion
  FROM public.relationships
) spaces
CROSS JOIN (
  SELECT count(*) AS messages_total,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS messages_7d,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '24 hours')) AS messages_24h
  FROM public.agent_messages
) messages
CROSS JOIN (
  SELECT count(*) AS notes_total,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS notes_7d
  FROM public.private_notes
) notes
CROSS JOIN (
  SELECT count(*) AS items_total,
         count(*) FILTER (WHERE kind = 'todo' AND completed_at IS NULL) AS todos_open,
         count(*) FILTER (WHERE kind = 'todo' AND completed_at IS NOT NULL) AS todos_done,
         count(*) FILTER (WHERE kind = 'memo') AS memos_total,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS items_7d
  FROM public.personal_items
) items
CROSS JOIN (
  SELECT count(*) AS cards_total,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS cards_7d
  FROM public.relationship_wish_cards
) cards
CROSS JOIN (
  SELECT count(*) AS negotiations_total,
         count(*) FILTER (WHERE status IN ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING')) AS negotiations_active,
         count(*) FILTER (WHERE status = 'AGREED') AS negotiations_agreed
  FROM public.negotiations
) negotiations
CROSS JOIN (
  SELECT count(*) AS reviews_total,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS reviews_7d
  FROM public.personal_reviews
) reviews
CROSS JOIN (
  SELECT count(*) AS advice_total,
         count(*) FILTER (WHERE accepted) AS advice_accepted,
         count(*) FILTER (WHERE created_at >= (SELECT now() - interval '7 days')) AS advice_7d
  FROM public.relationship_advice
) advice
CROSS JOIN (
  SELECT count(*) AS memories_active,
         count(*) FILTER (WHERE confirmation_state = 'confirmed') AS memories_confirmed,
         count(*) FILTER (WHERE scope_type = 'personal') AS memories_personal,
         count(*) FILTER (WHERE scope_type = 'shared') AS memories_shared
  FROM private.memory_units WHERE lifecycle_state = 'active'
) memories
"""

# The chart covers Beijing calendar days, independent of the session time zone.
# Materialize both bounds once and filter before grouping the five event streams.
_TREND_SQL = """
WITH calendar AS (
  SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date AS today,
         CAST(:lookback AS integer) AS preceding_days
), bounds AS MATERIALIZED (
  SELECT ((today - preceding_days)::timestamp AT TIME ZONE 'Asia/Shanghai') AS start_at,
         ((today + 1)::timestamp AT TIME ZONE 'Asia/Shanghai') AS end_at
  FROM calendar
), days AS (
  SELECT today - n AS day
  FROM calendar CROSS JOIN LATERAL generate_series(0, preceding_days) s(n)
), events AS (
  SELECT created_at, 'messages' AS kind FROM public.agent_messages
  UNION ALL SELECT created_at, 'notes' FROM public.private_notes
  UNION ALL SELECT created_at, 'items' FROM public.personal_items
  UNION ALL SELECT created_at, 'cards' FROM public.relationship_wish_cards
  UNION ALL SELECT created_at, 'signups' FROM auth.users
    WHERE id <> '00000000-0000-4000-8000-0000000000a1'
), daily AS (
  SELECT (e.created_at AT TIME ZONE 'Asia/Shanghai')::date AS day,
         count(*) FILTER (WHERE kind = 'messages') AS messages,
         count(*) FILTER (WHERE kind = 'notes') AS notes,
         count(*) FILTER (WHERE kind = 'items') AS items,
         count(*) FILTER (WHERE kind = 'cards') AS cards,
         count(*) FILTER (WHERE kind = 'signups') AS signups
  FROM events e CROSS JOIN bounds
  WHERE e.created_at >= start_at
    AND e.created_at < end_at
  GROUP BY 1
)
SELECT to_char(day, 'MM-DD') AS label,
       to_char(day, 'YYYY-MM-DD') AS full_date,
       coalesce(messages, 0) AS messages,
       coalesce(notes, 0) AS notes,
       coalesce(items, 0) AS items,
       coalesce(cards, 0) AS cards,
       coalesce(signups, 0) AS signups
FROM days LEFT JOIN daily USING (day)
ORDER BY day
"""

# A role subject to RLS may see an empty queue even when work is pending.
_QUEUE_ACCESS_SQL = """
    SELECT
      has_table_privilege('private.advice_jobs', 'SELECT')
        AND NOT row_security_active('private.advice_jobs'::regclass) AS advice,
      (SELECT bool_and(has_table_privilege(rel, 'SELECT') AND NOT row_security_active(rel))
       FROM unnest(ARRAY[
         'private.advice_source_events', 'private.advice_runtime', 'public.private_notes',
         'public.relationships', 'public.relationship_members', 'private.membership_epochs',
         'private.advice_setting_epochs', 'public.relationship_advice_settings',
         'public.deletion_requests', 'public.relationship_advice', 'private.advice_deliveries',
         'private.advice_recipient_state'
       ]::regclass[]) AS source_tables(rel)) AS advice_sources,
      has_table_privilege('private.portrait_changes', 'SELECT')
        AND NOT row_security_active('private.portrait_changes'::regclass)
        AND has_table_privilege('private.user_worker_state', 'SELECT')
        AND NOT row_security_active('private.user_worker_state'::regclass)
        AND has_table_privilege('private.memory_outbox', 'SELECT')
        AND NOT row_security_active('private.memory_outbox'::regclass) AS memory,
      has_table_privilege('private.vector_changes', 'SELECT')
        AND NOT row_security_active('private.vector_changes'::regclass) AS vectors
"""

# Separate truly consumable advice source backlogs from notes still waiting on
# relationship-advice trigger gates (>=3 notes, >=2 Beijing days, send window,
# cooldown, recipient pause, or consent). Mirrors private.next_advice_candidate
# without projecting any PII or note content.
_ADVICE_SOURCE_QUEUE_SQL = """
    WITH cfg AS (
      SELECT
        coalesce((SELECT introduced_at FROM private.advice_runtime LIMIT 1), '-infinity'::timestamptz) AS introduced_at,
        coalesce((SELECT window_hour FROM private.advice_runtime LIMIT 1), 20) AS window_hour,
        coalesce((SELECT window_minutes FROM private.advice_runtime LIMIT 1), 60) AS window_minutes,
        coalesce((SELECT min_interval_hours FROM private.advice_runtime LIMIT 1), 48) AS min_interval_hours,
        now() AS now_ts
    ),
    active_events AS (
      SELECT e.id, e.owner_id, e.relationship_id, e.source_id, e.revision,
             e.created_at, greatest(e.created_at, e.retry_at) AS available_at,
             n.created_at AS note_created_at
      FROM private.advice_source_events e
      CROSS JOIN cfg
      JOIN public.private_notes n
        ON n.id = e.source_id
       AND n.revision = e.revision
       AND n.owner_id = e.owner_id
       AND n.relationship_id = e.relationship_id
      WHERE e.processed_at IS NULL
        AND e.retry_at <= cfg.now_ts
        AND e.event_type = 'upsert'
        AND e.attempts < 3
        AND n.created_at >= cfg.now_ts - interval '14 days'
    ),
    eligible_events AS (
      SELECT u.id, u.owner_id, u.relationship_id, u.available_at,
             (u.note_created_at AT TIME ZONE 'Asia/Shanghai')::date AS note_day,
             greatest(cfg.introduced_at, me.changed_at, se.changed_at) AS start_at,
             row_number() OVER (
               PARTITION BY u.owner_id, u.relationship_id
               ORDER BY u.available_at, u.id
             ) AS rn
      FROM active_events u
      CROSS JOIN cfg
      JOIN public.relationships r
        ON r.id = u.relationship_id
       AND r.status = 'active'
      LEFT JOIN private.membership_epochs me
        ON me.relationship_id = u.relationship_id
      LEFT JOIN private.advice_setting_epochs se
        ON se.owner_id = u.owner_id
       AND se.relationship_id = u.relationship_id
      LEFT JOIN public.relationship_advice_settings ras
        ON ras.owner_id = u.owner_id
       AND ras.relationship_id = u.relationship_id
      WHERE coalesce(ras.enabled, true)
        AND u.note_created_at >= greatest(
              cfg.introduced_at,
              me.changed_at,
              se.changed_at,
              cfg.now_ts - interval '14 days'
            )
        AND (
          SELECT count(*) FROM public.relationship_members rm
          WHERE rm.relationship_id = u.relationship_id
        ) = 2
        AND EXISTS (
          SELECT 1 FROM public.relationship_members rm
          WHERE rm.relationship_id = u.relationship_id
            AND rm.user_id = u.owner_id
        )
        AND NOT EXISTS (
          SELECT 1
          FROM public.relationship_members rm
          JOIN public.deletion_requests dr ON dr.user_id = rm.user_id
          WHERE rm.relationship_id = u.relationship_id
        )
    ),
    day_arrivals AS (
      SELECT owner_id, relationship_id, note_day, min(available_at) AS first_event_at, min(id) AS seed
      FROM eligible_events
      GROUP BY owner_id, relationship_id, note_day
    ),
    days AS (
      SELECT owner_id, relationship_id,
             (array_agg(first_event_at ORDER BY first_event_at))[2] AS second_day_event_at,
             (array_agg(seed ORDER BY seed))[1:2] AS seeds
      FROM day_arrivals
      GROUP BY owner_id, relationship_id
      HAVING count(*) >= 2
    ),
    grouped AS (
      SELECT ee.owner_id, ee.relationship_id, d.seeds,
             ee.available_at AS third_event_at, d.second_day_event_at, ee.start_at
      FROM eligible_events ee
      JOIN days d USING (owner_id, relationship_id)
      WHERE ee.rn = 3
    ),
    gated AS (
      SELECT g.owner_id,
             g.relationship_id,
             g.seeds,
             greatest(
               g.third_event_at,
               g.second_day_event_at,
               g.start_at,
               -- One batch per owner and space per Beijing window. A completed
               -- or invalid job also reserves its window, a failed one does not.
               (
                 SELECT max(j.window_start) + interval '24 hours'
                 FROM private.advice_jobs j
                 WHERE j.owner_id = g.owner_id AND j.relationship_id = g.relationship_id
                   AND j.status <> 'failed' AND j.window_start IS NOT NULL
               ),
               (
                 SELECT max(a.created_at) + make_interval(hours => cfg.min_interval_hours)
                 FROM public.relationship_advice a
                 WHERE a.source_user_id = g.owner_id
                   AND a.relationship_id = g.relationship_id
               ),
               (
                 SELECT max(d.delivered_at) + make_interval(hours => cfg.min_interval_hours)
                 FROM private.advice_deliveries d
                 WHERE d.owner_id = g.owner_id
                   AND d.relationship_id = g.relationship_id
               ),
               (
                 SELECT max(rs.pause_until)
                 FROM public.relationship_members peer
                 JOIN private.advice_recipient_state rs
                   ON rs.user_id = peer.user_id
                  AND rs.relationship_id = g.relationship_id
                 WHERE peer.relationship_id = g.relationship_id
                   AND peer.user_id <> g.owner_id
               )
             ) AS ready_base_at,
             cfg.window_hour,
             cfg.window_minutes,
             cfg.now_ts
      FROM grouped g
      CROSS JOIN cfg
      WHERE NOT EXISTS (
        SELECT 1
        FROM private.advice_jobs j
        WHERE j.owner_id = g.owner_id
          AND j.relationship_id = g.relationship_id
          AND j.status = 'running'
          AND j.lease_until > cfg.now_ts
      )
    ),
    windowed AS (
      SELECT g.owner_id,
             g.relationship_id,
             g.seeds,
             g.now_ts,
             CASE
               WHEN g.ready_base_at < win.w_day THEN win.w_day
               WHEN g.ready_base_at < win.w_day + make_interval(mins => g.window_minutes) THEN g.ready_base_at
               ELSE win.w_day + interval '1 day'
             END AS first_due_at
      FROM gated g
      CROSS JOIN LATERAL (
        SELECT
          (((g.ready_base_at AT TIME ZONE 'Asia/Shanghai')::date::timestamp
            + make_interval(hours => g.window_hour)) AT TIME ZONE 'Asia/Shanghai') AS w_day
      ) win
    ),
    ready_groups AS (
      SELECT owner_id, relationship_id, seeds, first_due_at
      FROM windowed
      WHERE first_due_at <= now_ts
    ),
    batch_positions AS (
      -- Same two day seeds, event order and ten-row cap as next_advice_candidate.
      SELECT ee.id, row_number() OVER (
        PARTITION BY ee.owner_id, ee.relationship_id
        ORDER BY (ee.id = ANY(rg.seeds)) DESC, ee.id
      ) AS position
      FROM eligible_events ee
      JOIN ready_groups rg USING (owner_id, relationship_id)
    )
    SELECT
      count(bp.id) AS ready_count,
      (SELECT count(*) FROM ready_groups) AS ready_batches,
      (SELECT min(first_due_at) FROM ready_groups) AS ready_oldest,
      count(*) FILTER (WHERE bp.id IS NULL) AS waiting_threshold_count,
      min(u.created_at) FILTER (WHERE bp.id IS NULL) AS waiting_threshold_oldest
    FROM active_events u
    LEFT JOIN batch_positions bp ON bp.id = u.id AND bp.position <= 10
"""

# Portrait entries are changes awaiting selection, not one executable job each.
# The worker checks thresholds, consent and scheduling separately. Only project
# counts and timestamps, never source IDs, authorization snapshots or content.
_MEMORY_QUEUE_SQL = """
    WITH events AS (
      SELECT 'portrait' AS kind,
             CASE WHEN w.memory_retry_at > now() THEN 'backoff'
                  WHEN w.memory_failures > 0 THEN 'retry_due'
                  WHEN q.continuation THEN 'continuation'
                  ELSE 'queued' END AS status,
             q.queued_at
      FROM private.portrait_changes q
      LEFT JOIN private.user_worker_state w ON w.user_id = q.owner_id
      UNION ALL
      SELECT CASE WHEN event_type = 'purge' THEN 'purge' ELSE 'shared' END,
             CASE WHEN event_type = 'upsert' AND attempts >= 3
                       AND (status = 'pending' OR (status = 'running' AND lease_until <= now())) THEN 'retry_limit'
                  WHEN status = 'running' AND lease_until <= now() THEN 'expired'
                  WHEN event_type = 'upsert' AND status = 'pending' AND retry_at > now() THEN 'backoff'
                  ELSE status END,
             created_at
      FROM private.memory_outbox
      WHERE (event_type = 'purge'
             OR (event_type = 'upsert' AND p3_kind = 'extract'
                 AND authorization_snapshot->>'scope_type' = 'shared'))
        AND (status IN ('pending', 'running') OR created_at >= now() - interval '7 days')
    )
    SELECT kind, status, count(*) AS cnt, min(queued_at) AS oldest, max(queued_at) AS newest
    FROM events
    WHERE NOT :attention_only OR status IN ('pending', 'expired', 'failed', 'retry_due', 'retry_limit')
    GROUP BY kind, status
    ORDER BY max(queued_at) DESC, kind, status
"""


def _normalize_async_db_url(raw_url: str) -> str:
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def _fmt_cst(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M CST")


def _memory_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "count": sum(int(row["cnt"]) for row in rows),
        "oldestCst": _fmt_cst(min((row["oldest"] for row in rows), default=None)),
    }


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


def _last_restore_drill(directory: Path) -> dict[str, str | None] | None:
    try:
        checked_at, archive = (directory / "restore-drill.latest").read_text(encoding="utf-8").splitlines()
        timestamp = datetime.fromisoformat(checked_at)
        if timestamp.tzinfo is None or not archive or Path(archive).name != archive:
            return None
        return {"checkedAtCst": _fmt_cst(timestamp), "archive": archive}
    except (OSError, ValueError):
        return None


def _inspect_backups(backup_dir: str) -> dict[str, Any]:
    path = Path(backup_dir)
    if not path.exists() or not path.is_dir():
        return {"available": False, "count": 0, "latest": None, "files": [], "lastRestore": None}

    files = sorted(
        [*path.glob("zhijian-pg-*.dump"), *path.glob("zhijian-pg-*.sql.gz")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    now_utc = datetime.now(timezone.utc)
    items: list[dict[str, Any]] = []
    for f in files[:20]:
        st = f.stat()
        mtime_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
        age_hours = round((now_utc - mtime_dt).total_seconds() / 3600, 1)
        items.append(
            {
                "filename": f.name,
                "sizeKb": round(st.st_size / 1024, 1),
                "createdAtCst": mtime_dt.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S CST"),
                "ageHours": age_hours,
                "stale": age_hours > 30,
            }
        )

    return {
        "available": True,
        "count": len(files),
        "latest": items[0] if items else None,
        "files": items,
        "lastRestore": _last_restore_drill(path),
    }


class _ForegroundMonitor(Protocol):
    def snapshot(self) -> Mapping[str, int | float]: ...


class AdminMonitorService:
    """Collects infrastructure, aggregate business, drill-down, worker, and balance metrics."""

    def __init__(self, settings: Settings, *, foreground_ai: _ForegroundMonitor | None = None) -> None:
        self._settings = settings
        self._foreground_ai = foreground_ai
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
                pool_size=3,
                max_overflow=3,
                pool_recycle=1800,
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

    async def collect_database_metrics(self, *, days: int = 7) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "error": "DATABASE_URL 未配置"}

        safe_days = days if days in (7, 14, 30) else 7
        lookback = safe_days - 1

        try:
            async with engine.connect() as conn:
                db_row = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                              pg_database_size(current_database()) AS db_bytes,
                              current_setting('max_connections')::int AS connection_limit,
                              current_setting('superuser_reserved_connections')::int AS reserved_conns,
                              count(*) AS total_conns,
                              count(*) FILTER (WHERE state = 'active' AND pid <> pg_backend_pid()) AS active_conns,
                              count(*) FILTER (WHERE wait_event_type = 'Lock') AS lock_waits
                            FROM pg_stat_activity
                            WHERE backend_type = 'client backend'
                            """
                        )
                    )
                ).mappings().one()

                biz_row = (
                    await conn.execute(
                        text(_BUSINESS_SQL)
                    )
                ).mappings().one()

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
                access = (await conn.execute(text(_QUEUE_ACCESS_SQL))).mappings().one()
                advice_jobs = (
                    await conn.execute(
                        text("SELECT status, count(*) AS cnt FROM private.advice_jobs GROUP BY status")
                    )
                ).mappings().all() if access["advice"] else []
                waiting = (await conn.execute(text("""
                    select 'reviews' as queue, count(*) as count, min(created_at) as oldest
                    from public.review_jobs where status = 'pending' and retry_at <= now()
                """))).mappings().all()
                waiting_summary: dict[str, dict[str, Any]] = {
                    row["queue"]: {"count": int(row["count"]), "oldestCst": _fmt_cst(row["oldest"])}
                    for row in waiting
                }
                if access["advice"] and access["advice_sources"]:
                    advice_src = (
                        await conn.execute(text(_ADVICE_SOURCE_QUEUE_SQL))
                    ).mappings().one()
                    waiting_summary["adviceSources"] = {
                        "count": int(advice_src["ready_count"]),
                        "oldestCst": _fmt_cst(advice_src["ready_oldest"]),
                        "readyBatches": int(advice_src["ready_batches"]),
                        "waitingThresholdCount": int(advice_src["waiting_threshold_count"]),
                        "waitingThresholdOldestCst": _fmt_cst(
                            advice_src["waiting_threshold_oldest"]
                        ),
                    }
                if access["vectors"]:
                    due = (await conn.execute(text("""
                        SELECT count(*) AS cnt, min(available_at) AS oldest
                        FROM private.vector_changes WHERE available_at <= now()
                    """))).mappings().one()
                    waiting_summary["vectors"] = {
                        "count": int(due["cnt"]), "oldestCst": _fmt_cst(due["oldest"]),
                    }
                portrait_summary = None
                if access["memory"]:
                    memory_rows = (
                        await conn.execute(text(_MEMORY_QUEUE_SQL), {"attention_only": False})
                    ).mappings().all()
                    portraits = [row for row in memory_rows if row["kind"] == "portrait"]
                    portrait_summary = {
                        **_memory_summary(portraits),
                        "byStatus": {row["status"]: int(row["cnt"]) for row in portraits},
                    }
                    waiting_summary["memoryEvents"] = _memory_summary(
                        [row for row in memory_rows if row["status"] in ("pending", "expired")]
                    )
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
                ).mappings().one() if access["memory"] else None

                plaza_mod_row: dict[str, int] = {"reports": 0, "hiddenPosts": 0}
                try:
                    mod_check = await conn.execute(
                        text("SELECT to_regclass('public.plaza_reports') IS NOT NULL AS has_reports")
                    )
                    if bool(mod_check.scalar_one()):
                        mod_res = (
                            await conn.execute(
                                text(
                                    """
                                    SELECT
                                      (SELECT count(*) FROM public.plaza_reports) AS reports,
                                      (SELECT count(*) FROM public.plaza_posts WHERE moderation_status <> 'active') AS hidden_posts
                                    """
                                )
                            )
                        ).mappings().one()
                        plaza_mod_row = {
                            "reports": int(mod_res["reports"]),
                            "hiddenPosts": int(mod_res["hidden_posts"]),
                        }
                except Exception:
                    pass

                trend_rows = (
                    await conn.execute(
                        text(_TREND_SQL),
                        {"lookback": lookback},
                    )
                ).mappings().all()

                table_rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT
                              schemaname AS schema_name,
                              relname AS table_name,
                              n_live_tup AS live_rows,
                              n_dead_tup AS dead_rows,
                              pg_total_relation_size(relid) AS total_bytes,
                              last_autovacuum
                            FROM pg_stat_user_tables
                            WHERE schemaname IN ('public', 'private', 'auth')
                            ORDER BY pg_total_relation_size(relid) DESC
                            LIMIT 25
                            """
                        )
                    )
                ).mappings().all()

            return {
                "connected": True,
                "db": {
                    "sizeMb": round(int(db_row["db_bytes"]) / (1024 * 1024), 2),
                    "totalConnections": int(db_row["total_conns"]),
                    "activeConnections": int(db_row["active_conns"]),
                    "connectionLimit": int(db_row["connection_limit"]),
                    "reservedConnections": int(db_row["reserved_conns"]),
                    "lockWaits": int(db_row["lock_waits"]),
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
                    "plazaReports": plaza_mod_row["reports"],
                    "plazaHiddenPosts": plaza_mod_row["hiddenPosts"],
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
                    "waiting": waiting_summary,
                    "reviewJobs": {r["status"]: int(r["cnt"]) for r in review_jobs},
                    "recentReviewErrors": [
                        {
                            "scope": r["scope"],
                            "errorCode": r["error_code"] or "UNKNOWN",
                            "createdAtCst": _fmt_cst(r["created_at"]),
                        }
                        for r in recent_review_errors
                    ],
                    "adviceJobs": {r["status"]: int(r["cnt"]) for r in advice_jobs} if access["advice"] else None,
                    "portraitChanges": portrait_summary,
                    "workerState": {
                        "trackedUsers": int(worker_state_row["tracked_users"]),
                        "latestConsolidationCst": _fmt_cst(
                            worker_state_row["latest_consolidation_at"]
                        ),
                        "latestMangoEvalCst": _fmt_cst(worker_state_row["latest_mango_eval_at"]),
                    } if worker_state_row is not None else None,
                },
                "trendDays": safe_days,
                "trend7d": [
                    {
                        "label": str(r["label"]),
                        "fullDate": str(r["full_date"]),
                        "messages": int(r["messages"]),
                        "notes": int(r["notes"]),
                        "items": int(r["items"]),
                        "cards": int(r["cards"]),
                        "signups": int(r["signups"]),
                    }
                    for r in trend_rows
                ],
                "tables": [
                    {
                        "schema": str(r["schema_name"]),
                        "name": str(r["table_name"]),
                        "liveRows": int(r["live_rows"]),
                        "deadRows": int(r["dead_rows"]),
                        "sizeKb": round(int(r["total_bytes"]) / 1024, 1),
                        "lastAutovacuumCst": _fmt_cst(r["last_autovacuum"]),
                    }
                    for r in table_rows
                ],
            }
        except Exception as exc:
            logger.warning("Admin database metrics query failed: %s", exc)
            return {"connected": False, "error": f"{type(exc).__name__}: {exc}"}

    async def list_users(
        self,
        *,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "total": 0, "items": []}

        safe_limit = max(1, min(limit, 100))
        safe_offset = max(0, offset)
        pattern = f"%{q.strip()}%"

        async with engine.connect() as conn:
            total = int(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM auth.users u
                            LEFT JOIN public.profiles p ON p.id = u.id
                            WHERE u.id <> '00000000-0000-4000-8000-0000000000a1'
                              AND (:q = '' OR coalesce(u.email, '') ILIKE :pattern OR coalesce(p.display_name, '') ILIKE :pattern OR u.id::text ILIKE :pattern)
                            """
                        ),
                        {"q": q.strip(), "pattern": pattern},
                    )
                ).scalar_one()
            )
            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          u.id::text AS id,
                          coalesce(u.email, '') AS email,
                          coalesce(p.display_name, '') AS nickname,
                          (u.confirmed_at IS NOT NULL) AS confirmed,
                          u.created_at,
                          u.last_sign_in_at,
                          dr.scheduled_at AS deletion_scheduled_at,
                          ws.last_memory_consolidated_at,
                          ws.last_mango_evaluated_at,
                          (SELECT count(*) FROM public.relationship_members rm WHERE rm.user_id = u.id) AS space_count,
                          (SELECT count(*) FROM public.agent_messages am JOIN public.agent_threads at ON at.id = am.thread_id WHERE at.owner_id = u.id) AS message_count,
                          (SELECT count(*) FROM public.private_notes pn WHERE pn.owner_id = u.id) AS note_count,
                          (SELECT count(*) FROM public.personal_items pi WHERE pi.owner_id = u.id) AS item_count,
                          (SELECT count(*) FROM public.personal_reviews pr WHERE pr.owner_id = u.id) AS review_count,
                          (SELECT count(*) FROM private.memory_units mu WHERE mu.owner_id = u.id AND mu.lifecycle_state = 'active') AS memory_count,
                          (SELECT count(*) FROM private.openjiuwen_memory_vectors mv WHERE mv.user_id = u.id::text) AS vector_count,
                          coalesce((
                            SELECT json_agg(json_build_object('scope', ap.scope, 'enabled', ap.enabled, 'autoEnabled', ap.auto_enabled, 'nextRunAt', ap.next_run_at))
                            FROM public.ai_permissions ap WHERE ap.owner_id = u.id
                          ), '[]'::json) AS ai_permissions
                        FROM auth.users u
                        LEFT JOIN public.profiles p ON p.id = u.id
                        LEFT JOIN public.deletion_requests dr ON dr.user_id = u.id
                        LEFT JOIN private.user_worker_state ws ON ws.user_id = u.id
                        WHERE u.id <> '00000000-0000-4000-8000-0000000000a1'
                          AND (:q = '' OR coalesce(u.email, '') ILIKE :pattern OR coalesce(p.display_name, '') ILIKE :pattern OR u.id::text ILIKE :pattern)
                        ORDER BY u.created_at DESC
                        LIMIT :limit OFFSET :offset
                        """
                    ),
                    {"q": q.strip(), "pattern": pattern, "limit": safe_limit, "offset": safe_offset},
                )
            ).mappings().all()

        return {
            "connected": True,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": [
                {
                    "id": r["id"],
                    "email": r["email"],
                    "nickname": r["nickname"] or "未设置昵称",
                    "confirmed": bool(r["confirmed"]),
                    "createdAtCst": _fmt_cst(r["created_at"]),
                    "lastSignInCst": _fmt_cst(r["last_sign_in_at"]),
                    "deletionScheduledCst": _fmt_cst(r["deletion_scheduled_at"]),
                    "lastConsolidatedCst": _fmt_cst(r["last_memory_consolidated_at"]),
                    "lastMangoEvalCst": _fmt_cst(r["last_mango_evaluated_at"]),
                    "counts": {
                        "spaces": int(r["space_count"]),
                        "messages": int(r["message_count"]),
                        "notes": int(r["note_count"]),
                        "items": int(r["item_count"]),
                        "reviews": int(r["review_count"]),
                        "memories": int(r["memory_count"]),
                        "vectors": int(r["vector_count"]),
                    },
                    "aiPermissions": r["ai_permissions"] if isinstance(r["ai_permissions"], list) else [],
                }
                for r in rows
            ],
        }

    async def list_spaces(
        self,
        *,
        kind: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "total": 0, "items": []}

        safe_limit = max(1, min(limit, 100))
        safe_offset = max(0, offset)
        safe_kind = kind if kind in ("all", "two_person", "companion") else "all"

        async with engine.connect() as conn:
            total = int(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT count(*) FROM public.relationships r
                            WHERE (:kind = 'all')
                               OR (:kind = 'companion' AND coalesce(r.is_companion, false) = true)
                               OR (:kind = 'two_person' AND coalesce(r.is_companion, false) = false)
                            """
                        ),
                        {"kind": safe_kind},
                    )
                ).scalar_one()
            )
            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          r.id::text AS id,
                          r.name,
                          r.type,
                          coalesce(r.is_companion, false) AS is_companion,
                          r.status,
                          r.created_at,
                          coalesce((
                            SELECT json_agg(json_build_object(
                              'id', rm.user_id::text,
                              'email', coalesce(u.email, ''),
                              'nickname', coalesce(p.display_name, '')
                            ) ORDER BY rm.joined_at ASC)
                            FROM public.relationship_members rm
                            LEFT JOIN auth.users u ON u.id = rm.user_id
                            LEFT JOIN public.profiles p ON p.id = rm.user_id
                            WHERE rm.relationship_id = r.id
                          ), '[]'::json) AS members,
                          (SELECT count(*) FROM public.agent_messages am JOIN public.agent_threads at ON at.id = am.thread_id WHERE at.relationship_id = r.id) AS message_count,
                          (SELECT count(*) FROM public.relationship_wish_cards wc WHERE wc.relationship_id = r.id) AS card_count,
                          (SELECT count(*) FROM public.negotiations n WHERE n.relationship_id = r.id) AS negotiation_count,
                          (SELECT count(*) FROM private.memory_units mu WHERE mu.relationship_id = r.id AND mu.lifecycle_state = 'active') AS shared_memory_count,
                          (SELECT count(*) FROM public.relationship_advice ra WHERE ra.relationship_id = r.id) AS advice_count,
                          (SELECT count(*) FROM private.ace_advice_playbooks ap WHERE ap.relationship_id = r.id) AS playbook_count
                        FROM public.relationships r
                        WHERE (:kind = 'all')
                           OR (:kind = 'companion' AND coalesce(r.is_companion, false) = true)
                           OR (:kind = 'two_person' AND coalesce(r.is_companion, false) = false)
                        ORDER BY r.created_at DESC
                        LIMIT :limit OFFSET :offset
                        """
                    ),
                    {"kind": safe_kind, "limit": safe_limit, "offset": safe_offset},
                )
            ).mappings().all()

        return {
            "connected": True,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "items": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "type": r["type"],
                    "isCompanion": bool(r["is_companion"]),
                    "status": r["status"],
                    "createdAtCst": _fmt_cst(r["created_at"]),
                    "members": r["members"] if isinstance(r["members"], list) else [],
                    "counts": {
                        "messages": int(r["message_count"]),
                        "cards": int(r["card_count"]),
                        "negotiations": int(r["negotiation_count"]),
                        "sharedMemories": int(r["shared_memory_count"]),
                        "advice": int(r["advice_count"]),
                        "playbooks": int(r["playbook_count"]),
                    },
                }
                for r in rows
            ],
        }

    async def list_vectors(
        self,
        *,
        collection: str = "",
        user_id: str = "",
        include_preview: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "total": 0, "collections": [], "items": []}

        safe_limit = max(1, min(limit, 100))
        safe_offset = max(0, offset)
        coll = collection.strip()
        uid = user_id.strip()

        async with engine.connect() as conn:
            collections = (
                await conn.execute(
                    text(
                        """
                        SELECT collection_name, count(*) AS cnt
                        FROM private.openjiuwen_memory_vectors
                        GROUP BY collection_name
                        ORDER BY cnt DESC, collection_name ASC
                        """
                    )
                )
            ).mappings().all()

            total = int(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM private.openjiuwen_memory_vectors v
                            WHERE (:coll = '' OR v.collection_name = :coll)
                              AND (:uid = '' OR v.user_id = :uid)
                            """
                        ),
                        {"coll": coll, "uid": uid},
                    )
                ).scalar_one()
            )

            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          v.collection_name,
                          v.doc_id,
                          v.scope_id,
                          v.user_id,
                          coalesce(u.email, '') AS user_email,
                          coalesce(p.display_name, '') AS user_name,
                          vector_dims(v.embedding) AS embedding_dim,
                          v.salience,
                          v.metadata,
                          char_length(coalesce(v.content, '')) AS char_len,
                          CASE WHEN :preview THEN left(coalesce(v.content, ''), 160) ELSE NULL END AS content_preview,
                          v.last_accessed_at,
                          v.created_at,
                          v.updated_at
                        FROM private.openjiuwen_memory_vectors v
                        LEFT JOIN auth.users u ON u.id::text = v.user_id
                        LEFT JOIN public.profiles p ON p.id::text = v.user_id
                        WHERE (:coll = '' OR v.collection_name = :coll)
                          AND (:uid = '' OR v.user_id = :uid)
                        ORDER BY v.updated_at DESC
                        LIMIT :limit OFFSET :offset
                        """
                    ),
                    {
                        "coll": coll,
                        "uid": uid,
                        "preview": include_preview,
                        "limit": safe_limit,
                        "offset": safe_offset,
                    },
                )
            ).mappings().all()

        return {
            "connected": True,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "includePreview": include_preview,
            "collections": [
                {"name": str(c["collection_name"]), "count": int(c["cnt"])} for c in collections
            ],
            "items": [
                {
                    "collectionName": r["collection_name"],
                    "docId": r["doc_id"],
                    "scopeId": r["scope_id"],
                    "userId": r["user_id"],
                    "userEmail": r["user_email"],
                    "userName": r["user_name"],
                    "embeddingDim": int(r["embedding_dim"]) if r["embedding_dim"] is not None else 0,
                    "salience": round(float(r["salience"]), 3) if r["salience"] is not None else None,
                    "metadata": r["metadata"] if isinstance(r["metadata"], dict) else {},
                    "charLen": int(r["char_len"]),
                    "contentPreview": r["content_preview"],
                    "lastAccessedAtCst": _fmt_cst(r["last_accessed_at"]),
                    "createdAtCst": _fmt_cst(r["created_at"]),
                    "updatedAtCst": _fmt_cst(r["updated_at"]),
                }
                for r in rows
            ],
        }

    async def list_memories(
        self,
        *,
        scope_type: str = "",
        confirmation_state: str = "",
        user_id: str = "",
        include_preview: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {"connected": False, "total": 0, "breakdown": [], "items": []}

        safe_limit = max(1, min(limit, 100))
        safe_offset = max(0, offset)
        st = scope_type.strip()
        cs = confirmation_state.strip()
        uid = user_id.strip()

        async with engine.connect() as conn:
            breakdown = (
                await conn.execute(
                    text(
                        """
                        SELECT scope_type, memory_type, confirmation_state, lifecycle_state, count(*) AS cnt
                        FROM private.memory_units
                        GROUP BY scope_type, memory_type, confirmation_state, lifecycle_state
                        ORDER BY cnt DESC
                        """
                    )
                )
            ).mappings().all()

            total = int(
                (
                    await conn.execute(
                        text(
                            """
                            SELECT count(*)
                            FROM private.memory_units m
                            WHERE (:st = '' OR m.scope_type = :st)
                              AND (:cs = '' OR m.confirmation_state = :cs)
                              AND (:uid = '' OR m.owner_id::text = :uid)
                            """
                        ),
                        {"st": st, "cs": cs, "uid": uid},
                    )
                ).scalar_one()
            )

            rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          m.id::text AS id,
                          m.scope_type,
                          m.memory_type,
                          m.confirmation_state,
                          m.lifecycle_state,
                          m.confidence,
                          m.version,
                          m.context_tag,
                          m.owner_id::text AS owner_id,
                          coalesce(u.email, '') AS owner_email,
                          coalesce(p.display_name, '') AS owner_name,
                          m.relationship_id::text AS relationship_id,
                          char_length(coalesce(m.content, '')) AS char_len,
                          CASE WHEN :preview THEN left(coalesce(m.content, ''), 160) ELSE NULL END AS content_preview,
                          m.created_at,
                          m.updated_at
                        FROM private.memory_units m
                        LEFT JOIN auth.users u ON u.id = m.owner_id
                        LEFT JOIN public.profiles p ON p.id = m.owner_id
                        WHERE (:st = '' OR m.scope_type = :st)
                          AND (:cs = '' OR m.confirmation_state = :cs)
                          AND (:uid = '' OR m.owner_id::text = :uid)
                        ORDER BY m.updated_at DESC
                        LIMIT :limit OFFSET :offset
                        """
                    ),
                    {
                        "st": st,
                        "cs": cs,
                        "uid": uid,
                        "preview": include_preview,
                        "limit": safe_limit,
                        "offset": safe_offset,
                    },
                )
            ).mappings().all()

        return {
            "connected": True,
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "includePreview": include_preview,
            "breakdown": [
                {
                    "scopeType": r["scope_type"],
                    "memoryType": r["memory_type"],
                    "confirmationState": r["confirmation_state"],
                    "lifecycleState": r["lifecycle_state"],
                    "count": int(r["cnt"]),
                }
                for r in breakdown
            ],
            "items": [
                {
                    "id": r["id"],
                    "scopeType": r["scope_type"],
                    "memoryType": r["memory_type"],
                    "confirmationState": r["confirmation_state"],
                    "lifecycleState": r["lifecycle_state"],
                    "confidence": round(float(r["confidence"]), 2) if r["confidence"] is not None else None,
                    "version": int(r["version"]) if r["version"] is not None else 1,
                    "contextTag": r["context_tag"],
                    "ownerId": r["owner_id"],
                    "ownerEmail": r["owner_email"],
                    "ownerName": r["owner_name"],
                    "relationshipId": r["relationship_id"],
                    "charLen": int(r["char_len"]),
                    "contentPreview": r["content_preview"],
                    "createdAtCst": _fmt_cst(r["created_at"]),
                    "updatedAtCst": _fmt_cst(r["updated_at"]),
                }
                for r in rows
            ],
        }

    async def list_jobs(self, *, limit: int = 50, attention_only: bool = False) -> dict[str, Any]:
        engine = self._get_engine()
        if engine is None:
            return {
                "connected": False,
                "reviewJobs": [],
                "adviceJobs": [],
                "memoryJobs": [],
                "deletionRequests": [],
            }

        safe_limit = max(1, min(limit, 100))
        async with engine.connect() as conn:
            review_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          j.id::text AS id,
                          coalesce(u.email, '') AS owner_email,
                          j.scope,
                          j.status,
                          j.attempts,
                          j.error_code,
                          j.period_start,
                          j.period_end,
                          j.created_at
                        FROM public.review_jobs j
                        LEFT JOIN auth.users u ON u.id = j.owner_id
                        WHERE NOT :attention_only
                           OR (j.status = 'pending' AND j.retry_at <= now())
                           OR (j.status = 'running' AND j.lease_until <= now())
                           OR (j.status = 'failed' AND j.created_at >= now() - interval '7 days')
                        ORDER BY CASE WHEN :attention_only AND j.status = 'failed' THEN 0 ELSE 1 END,
                                 CASE WHEN :attention_only AND j.status <> 'failed' THEN j.created_at END ASC,
                                 j.created_at DESC, j.id DESC
                        LIMIT :limit
                        """
                    ),
                    {"limit": safe_limit, "attention_only": attention_only},
                )
            ).mappings().all()

            access = (await conn.execute(text(_QUEUE_ACCESS_SQL))).mappings().one()
            advice_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          j.id::text AS id,
                          j.relationship_id::text AS relationship_id,
                          coalesce(u.email, '') AS target_email,
                          j.status,
                          j.created_at
                        FROM private.advice_jobs j
                        LEFT JOIN auth.users u ON u.id = j.target_id
                        WHERE NOT :attention_only
                           OR (j.status = 'running' AND j.lease_until <= now())
                           OR (j.status = 'failed' AND j.created_at >= now() - interval '7 days')
                        ORDER BY j.created_at DESC
                        LIMIT :limit
                        """
                    ),
                    {"limit": safe_limit, "attention_only": attention_only},
                )
            ).mappings().all() if access["advice"] else []

            memory_rows = (
                await conn.execute(
                    text(_MEMORY_QUEUE_SQL), {"attention_only": attention_only},
                )
            ).mappings().all() if access["memory"] else []

            del_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT
                          d.user_id::text AS user_id,
                          coalesce(u.email, '') AS email,
                          d.requested_at,
                          d.scheduled_at
                        FROM public.deletion_requests d
                        LEFT JOIN auth.users u ON u.id = d.user_id
                        ORDER BY d.scheduled_at ASC
                        LIMIT :limit
                        """
                    ),
                    {"limit": safe_limit},
                )
            ).mappings().all()

        return {
            "connected": True,
            "reviewJobs": [
                {
                    "id": r["id"],
                    "ownerEmail": r["owner_email"],
                    "scope": r["scope"],
                    "status": r["status"],
                    "attempts": int(r["attempts"] or 0),
                    "errorCode": r["error_code"],
                    "periodStartCst": _fmt_cst(r["period_start"]),
                    "periodEndCst": _fmt_cst(r["period_end"]),
                    "createdAtCst": _fmt_cst(r["created_at"]),
                }
                for r in review_rows
            ],
            "adviceJobsAvailable": access["advice"],
            "adviceJobs": [
                {
                    "id": r["id"],
                    "relationshipId": r["relationship_id"],
                    "targetEmail": r["target_email"],
                    "status": r["status"],
                    "createdAtCst": _fmt_cst(r["created_at"]),
                }
                for r in advice_rows
            ],
            "memoryJobs": [
                {
                    "kind": r["kind"],
                    "status": r["status"],
                    "count": int(r["cnt"]),
                    "oldestCst": _fmt_cst(r["oldest"]),
                    "newestCst": _fmt_cst(r["newest"]),
                }
                for r in memory_rows[:safe_limit]
            ] if access["memory"] else None,
            "deletionRequests": [
                {
                    "userId": r["user_id"],
                    "email": r["email"],
                    "requestedAtCst": _fmt_cst(r["requested_at"]),
                    "scheduledAtCst": _fmt_cst(r["scheduled_at"]),
                }
                for r in del_rows
            ],
        }

    async def build_overview(
        self,
        *,
        days: int = 7,
        force_refresh_balance: bool = False,
        last_scheduler_success_at: datetime | None = None,
    ) -> dict[str, Any]:
        system = self.collect_system()
        db_metrics = await self.collect_database_metrics(days=days)
        providers = await self.fetch_provider_status(force_refresh=force_refresh_balance)
        return {
            "environment": self._settings.admin_environment_label,
            "privacyNotice": (
                "开发调试预览已启用（ADMIN_ALLOW_CONTENT_PREVIEW=true）"
                if self._settings.admin_allow_content_preview
                else "严格零原文监控模式：仅统计聚合计数、任务状态、元数据与向量维度，生产环境已禁止内容预览。"
            ),
            "allowContentPreview": self._settings.admin_allow_content_preview,
            "system": system,
            "providers": providers,
            "modelCalls": model_metrics(),
            "modelUsage": usage_metrics(),
            "modelUsageByTask": task_usage_metrics(),
            "embeddingCalls": embedding_metrics(),
            "embeddingUsage": embedding_usage_metrics(),
            "chatTimings": chat_metrics(),
            "recallTimings": recall_metrics(),
            "agentTraffic": traffic.snapshot(),
            "requestTimings": {"auth": auth_checks.snapshot(), "aiQueue": ai_queue.snapshot()},
            "foregroundAI": dict(self._foreground_ai.snapshot()) if self._foreground_ai is not None else None,
            "scheduler": {
                "enabled": self._settings.enable_background_workers,
                "heartbeatMinutes": self._settings.worker_interval_minutes,
                "lastSuccessCst": _fmt_cst(last_scheduler_success_at),
                "memoryIntervalHours": self._settings.memory_consolidation_interval_hours,
                "memoryMinItems": self._settings.memory_consolidation_min_items,
                "memoryOffpeakOnly": self._settings.memory_consolidation_offpeak_only,
                "mangoWindowsCst": sorted(self._settings.mango_care_window_hour_set),
                "mangoCooldownHours": self._settings.mango_care_cooldown_hours,
            },
            "database": db_metrics,
        }
