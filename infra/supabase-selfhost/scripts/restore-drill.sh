#!/usr/bin/env bash
# Restore one archive to a disposable Supabase PostgreSQL container.
set -euo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
  echo 'Usage: bash restore-drill.sh /path/to/zhijian-pg-....dump' >&2
  exit 2
fi

archive="$1"
image="${RESTORE_IMAGE:-supabase/postgres:15.8.1.060}"
report_dir="${RESTORE_REPORT_DIR:-}"
report_tmp=''
container="$(docker run -d --rm --network none \
  -e POSTGRES_PASSWORD=isolated-restore-drill \
  "$image" -c cron.database_name=restore_drill)"
cleanup() {
  docker rm -f "$container" >/dev/null
  if [[ -n "$report_tmp" ]]; then rm -f -- "$report_tmp"; fi
}
trap cleanup EXIT

for ((attempt = 1; attempt <= 60; attempt++)); do
  if docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  if (( attempt == 60 )); then
    echo 'Restore container did not become ready.' >&2
    exit 1
  fi
  sleep 2
done

as_admin() {
  docker exec -i "$container" sh -ec 'export PGPASSWORD="$POSTGRES_PASSWORD"; exec "$@"' restore "$@"
}

as_admin createdb --no-password -U supabase_admin --template=template0 restore_drill
as_admin sh -c 'cat > /tmp/restore-drill.dump' < "$archive"
# Supabase bootstrap metadata can refer to a GraphQL wrapper that is absent
# and event triggers owned by a demoted postgres role. App triggers and ACLs
# restore normally; the managed event triggers belong to stack initialization.
as_admin pg_restore --list /tmp/restore-drill.dump \
  | awk '!/^[0-9]+; [0-9]+ [0-9]+ (ACL graphql_public FUNCTION graphql\(|EVENT TRIGGER - issue_)/' \
  | as_admin sh -c 'cat > /tmp/restore-drill.list'
as_admin pg_restore --no-password -U supabase_admin -d restore_drill \
  --exit-on-error --single-transaction --no-tablespaces \
  --use-list=/tmp/restore-drill.list /tmp/restore-drill.dump

as_admin psql -X --no-password -U supabase_admin -d restore_drill -v ON_ERROR_STOP=1 <<'SQL'
do $$ begin
  if to_regclass('auth.users') is null or to_regclass('auth.identities') is null then
    raise exception 'Missing Auth schema';
  end if;
  if not exists (select 1 from pg_class where oid = 'public.personal_items'::regclass and relrowsecurity)
     or not has_table_privilege('authenticated', 'public.personal_items', 'SELECT') then
    raise exception 'Personal items RLS or grants missing';
  end if;
  if not exists (select 1 from pg_publication where pubname = 'supabase_realtime') then
    raise exception 'Missing Realtime publication';
  end if;
  if not exists (select 1 from pg_extension where extname = 'vector')
     or not exists (select 1 from pg_indexes where schemaname = 'private'
       and tablename = 'openjiuwen_memory_vectors' and indexdef ilike '%using hnsw%') then
    raise exception 'Missing vector extension or HNSW index';
  end if;
end $$;
SQL
if [[ -n "$report_dir" ]]; then
  report_tmp="$(mktemp "$report_dir/.restore-drill.XXXXXX")"
  printf '%s\n%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(basename -- "$archive")" > "$report_tmp"
  chmod 644 "$report_tmp"
  mv -- "$report_tmp" "$report_dir/restore-drill.latest"
fi
echo 'Restore verified (Auth, ACL/RLS, Realtime publication and pgvector index).'
