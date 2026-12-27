"""Exercise the dashboard SQL on disposable PostgreSQL, including Beijing midnight."""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.admin import _BUSINESS_SQL, _TREND_SQL


@pytest.mark.skipif(os.getenv("PERF_SYNTHETIC") != "yes", reason="disposable container only")
async def test_admin_totals_and_calendar_days():
    engine = create_async_engine(os.environ["PERF_FIXTURE_DSN"])

    def temporary(sql: str):
        for schema in ("public", "auth", "private"):
            sql = sql.replace(schema + ".", "pg_temp.")
        return text(sql)

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SET LOCAL TIME ZONE 'America/Los_Angeles'"))
            await conn.execute(text("""
                CREATE TEMP VIEW sample AS
                SELECT ((now() AT TIME ZONE 'Asia/Shanghai')::date::timestamp
                         AT TIME ZONE 'Asia/Shanghai') AS midnight
            """))
            await conn.execute(text("""
                CREATE TEMP VIEW users AS
                SELECT id, midnight AS created_at, midnight AS confirmed_at
                FROM sample CROSS JOIN (VALUES
                    ('00000000-0000-4000-8000-0000000000a1'::uuid), (gen_random_uuid())
                ) u(id)
            """))
            await conn.execute(text("""
                CREATE TEMP VIEW personal_items AS
                SELECT kind, midnight + delta AS created_at,
                       CASE WHEN done THEN midnight END AS completed_at
                FROM sample CROSS JOIN (VALUES
                    ('memo', interval '-1 microsecond', false),
                    ('todo', interval '0 seconds', true),
                    ('todo', interval '-6 days', false)
                ) i(kind, delta, done)
            """))
            for table in ("agent_messages", "private_notes", "relationship_wish_cards",
                          "personal_reviews", "relationship_advice", "relationships",
                          "deletion_requests", "agent_threads", "negotiations", "memory_units",
                          "openjiuwen_memory_vectors", "ace_advice_playbooks"):
                await conn.execute(text(f"""
                    CREATE TEMP VIEW {table} AS SELECT now() AS created_at,
                        false AS accepted, false AS is_companion, '' AS status,
                        '' AS lifecycle_state, '' AS confirmation_state, '' AS scope_type
                    WHERE false
                """))
            row = (await conn.execute(temporary(_BUSINESS_SQL))).mappings().one()
            assert row["users_total"] == row["users_confirmed"] == 1
            assert row["items_total"] == row["items_7d"] == 3
            assert row["memos_total"] == row["todos_done"] == row["todos_open"] == 1
            assert row["memories_active"] == row["messages_total"] == 0
            for days in (7, 14, 30):
                result = await conn.execute(temporary(_TREND_SQL), {"lookback": days - 1})
                rows = result.mappings().all()
                assert [r["items"] for r in rows] == [0] * (days - 7) + [1, 0, 0, 0, 0, 1, 1]
                assert [r["signups"] for r in rows] == [0] * (days - 1) + [1]
                assert all(r["messages"] == r["notes"] == r["cards"] == 0 for r in rows)
    finally:
        await engine.dispose()
