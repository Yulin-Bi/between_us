#!/usr/bin/env bash
# Rehearsable / repeatable migration from hosted Tokyo Supabase -> local self-hosted zhijian-sb-db.
# Preserves auth.users password hashes, all 72 migrations, public/private tables, and pgvector embeddings.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
AGENT_ENV="${AGENT_ENV:-$HOME/zhijian/agent-server/.env}"
DB_CONTAINER="${DB_CONTAINER:-zhijian-sb-db}"
WORK_DIR="${WORK_DIR:-$HOME/zhijian/migration-tmp}"

mkdir -p "$WORK_DIR"
chmod 700 "$WORK_DIR"

TOKYO_URL="$(python3 - "$AGENT_ENV" <<'PY'
import sys
from pathlib import Path
for line in Path(sys.argv[1]).read_text(encoding='utf-8').splitlines():
    s = line.strip()
    if s.startswith('DATABASE_URL='):
        url = s.split('=', 1)[1].strip().strip('"').strip("'")
        print(url.replace('postgresql+asyncpg://', 'postgresql://', 1))
        break
PY
)"

if [ -z "$TOKYO_URL" ]; then
  echo "ERROR: DATABASE_URL not found in $AGENT_ENV" >&2
  exit 1
fi

echo "[1/5] Checking whether business migrations are applied on $DB_CONTAINER..."
HAS_REL="$(docker exec "$DB_CONTAINER" psql -U supabase_admin -d postgres -tAc "SELECT to_regclass('public.relationships') IS NOT NULL;")"
if [ "$HAS_REL" != "t" ]; then
  echo "Applying SQL migrations from $ROOT_DIR/migrations..."
  for f in "$ROOT_DIR"/migrations/*.sql; do
    echo "  -> $(basename "$f")"
    docker exec -i "$DB_CONTAINER" psql -U supabase_admin -d postgres -v ON_ERROR_STOP=1 < "$f" >/dev/null
  done
  echo "All migrations applied."
else
  echo "Business schema already present; skipping initial migrations."
fi

PG17_IMAGE="${PG17_IMAGE:-postgres:17-alpine}"

echo "[2/5] Exporting Tokyo dynamic runtime tables (openJiuwen pgvector / kv_store / etc.) via $PG17_IMAGE..."
EXTRA_TABLES="$(python3 - "$TOKYO_URL" "$DB_CONTAINER" <<'PY'
import subprocess, sys
tokyo_url, container = sys.argv[1], sys.argv[2]
sql = "SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname IN ('public', 'private') ORDER BY 1;"
t_out = subprocess.check_output(
    ["docker", "exec", "-e", f"TOKYO_URL={tokyo_url}", container, "bash", "-c", f'psql "$TOKYO_URL" -tAc "{sql}"'],
    text=True,
)
l_out = subprocess.check_output(
    ["docker", "exec", container, "psql", "-U", "supabase_admin", "-d", "postgres", "-tAc", sql],
    text=True,
)
t_tables = [x.strip() for x in t_out.splitlines() if x.strip()]
l_tables = set(x.strip() for x in l_out.splitlines() if x.strip())
extra = [t for t in t_tables if (t not in l_tables) or t.startswith("private.openjiuwen_")]
print(" ".join(extra))
PY
)"

if [ -n "$EXTRA_TABLES" ]; then
  echo "  -> dynamic tables: $EXTRA_TABLES"
  T_ARGS=""
  for t in $EXTRA_TABLES; do T_ARGS="$T_ARGS -t $t"; done
  docker run --rm -e TOKYO_URL="$TOKYO_URL" "$PG17_IMAGE" sh -c "pg_dump \"\$TOKYO_URL\" --no-owner --no-privileges --clean --if-exists $T_ARGS" \
    | grep -Ev '^(SET transaction_timeout|\\restrict |\\unrestrict )' > "$WORK_DIR/extra_tables.sql" || true
  if [ -s "$WORK_DIR/extra_tables.sql" ]; then
    docker exec -i "$DB_CONTAINER" psql -U supabase_admin -d postgres -v ON_ERROR_STOP=1 < "$WORK_DIR/extra_tables.sql" >/dev/null
    echo "Imported dynamic runtime tables."
  fi
fi

echo "[3/5] Syncing auth.users and auth.identities via exact column intersection..."
python3 - "$TOKYO_URL" "$DB_CONTAINER" "$WORK_DIR" <<'PY'
import subprocess, sys
from pathlib import Path

tokyo_url, container, work_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])

def query_cols(target: str, table: str) -> list[str]:
    sql = (
        f"SELECT column_name FROM information_schema.columns "
        f"WHERE table_schema='auth' AND table_name='{table}' "
        f"AND is_generated='NEVER' ORDER BY ordinal_position;"
    )
    if target == "tokyo":
        cmd = ["docker", "exec", "-e", f"TOKYO_URL={tokyo_url}", container, "bash", "-c", f'psql "$TOKYO_URL" -tAc "{sql}"']
    else:
        cmd = ["docker", "exec", container, "psql", "-U", "supabase_admin", "-d", "postgres", "-tAc", sql]
    out = subprocess.check_output(cmd, text=True)
    return [line.strip() for line in out.splitlines() if line.strip()]

for table in ("users", "identities"):
    t_cols = query_cols("tokyo", table)
    l_cols = set(query_cols("local", table))
    common = [c for c in t_cols if c in l_cols]
    col_list = ", ".join(f'"{c}"' for c in common)
    csv_path = work_dir / f"auth_{table}.csv"
    export_sql = f"COPY (SELECT {col_list} FROM auth.{table}) TO STDOUT WITH (FORMAT csv)"
    with csv_path.open("wb") as fh:
        subprocess.run(
            ["docker", "exec", "-e", f"TOKYO_URL={tokyo_url}", container, "bash", "-c", f'psql "$TOKYO_URL" -c "{export_sql}"'],
            stdout=fh,
            check=True,
        )
    # Load into local DB using replica role (skips triggers) into staging temp table to allow idempotent upsert
    load_sql = (
        "SET session_replication_role = replica;\n"
        f"CREATE TEMP TABLE _stage_{table} (LIKE auth.{table} INCLUDING DEFAULTS);\n"
        f"COPY _stage_{table} ({col_list}) FROM STDIN WITH (FORMAT csv);\n"
    )
    # Use psql with two steps: copy via stdin into temp table inside one session
    script = (
        "BEGIN;\n"
        "SET LOCAL session_replication_role = replica;\n"
        f"TRUNCATE auth.{table} CASCADE;\n"
        f"COPY auth.{table} ({col_list}) FROM '/tmp/auth_{table}.csv' WITH (FORMAT csv);\n"
        "COMMIT;\n"
    )
    subprocess.run(["docker", "cp", str(csv_path), f"{container}:/tmp/auth_{table}.csv"], check=True)
    try:
        subprocess.run(
            ["docker", "exec", "-i", container, "psql", "-U", "supabase_admin", "-d", "postgres", "-v", "ON_ERROR_STOP=1"],
            input=script,
            text=True,
            check=True,
        )
    finally:
        subprocess.run(["docker", "exec", container, "rm", "-f", f"/tmp/auth_{table}.csv"], check=False)
    print(f"  -> synced auth.{table} ({len(common)} common columns)")
PY

echo "[4/5] Exporting & importing public + private business data via $PG17_IMAGE..."
EX_ARGS='--exclude-table=private.openjiuwen_*'
for t in $EXTRA_TABLES; do EX_ARGS="$EX_ARGS --exclude-table=$t"; done
docker run --rm -e TOKYO_URL="$TOKYO_URL" "$PG17_IMAGE" sh -c "
  pg_dump \"\$TOKYO_URL\" \
    --data-only \
    --disable-triggers \
    --schema=public \
    --schema=private \
    $EX_ARGS
" | grep -Ev '^(SET transaction_timeout|\\restrict |\\unrestrict )' > "$WORK_DIR/business_data.sql"

# Truncate public/private business tables (except dynamic runtime tables already imported) before loading cleanly
python3 - "$DB_CONTAINER" "$EXTRA_TABLES" <<'PY'
import subprocess, sys
container, extra_str = sys.argv[1], sys.argv[2]
skip = set(extra_str.split())
sql = "SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname IN ('public', 'private') ORDER BY 1;"
out = subprocess.check_output(
    ["docker", "exec", container, "psql", "-U", "supabase_admin", "-d", "postgres", "-tAc", sql],
    text=True,
)
to_trunc = [
    t.strip() for t in out.splitlines()
    if t.strip() and t.strip() not in skip and not t.strip().startswith("private.openjiuwen_")
]
if to_trunc:
    stmt = "TRUNCATE TABLE " + ", ".join(to_trunc) + " RESTART IDENTITY CASCADE;"
    subprocess.run(
        ["docker", "exec", container, "psql", "-U", "supabase_admin", "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", stmt],
        stdout=subprocess.DEVNULL,
        check=True,
    )
PY

{
  echo "SET session_replication_role = replica;"
  cat "$WORK_DIR/business_data.sql"
  echo "SET session_replication_role = origin;"
  echo "NOTIFY pgrst, 'reload schema';"
} | docker exec -i "$DB_CONTAINER" psql -U supabase_admin -d postgres -v ON_ERROR_STOP=1 >/dev/null

rm -rf "$WORK_DIR"

echo "[5/5] Verifying row counts (Tokyo vs Self-Hosted HK):"
for tbl in \
  auth.users \
  auth.identities \
  public.relationships \
  public.relationship_members \
  public.personal_items \
  private.memory_units \
  private.openjiuwen_memory_vectors \
  public.agent_threads \
  public.agent_messages \
  public.relationship_wish_cards \
  public.negotiations \
  public.relationship_advice \
  private.ace_advice_playbooks \
  private.user_worker_state \
  private.openjiuwen_vector_collections; do
  T_CNT="$(docker exec -e TOKYO_URL="$TOKYO_URL" "$DB_CONTAINER" bash -c "psql \"\$TOKYO_URL\" -tAc \"SELECT count(*) FROM $tbl;\"" 2>/dev/null || echo 'N/A')"
  L_CNT="$(docker exec "$DB_CONTAINER" psql -U supabase_admin -d postgres -tAc "SELECT count(*) FROM $tbl;" 2>/dev/null || echo 'N/A')"
  printf "  %-34s tokyo=%-6s  hk=%-6s\n" "$tbl" "$T_CNT" "$L_CNT"
done
