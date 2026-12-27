#!/usr/bin/env bash
# Restore one archive to a disposable Supabase PostgreSQL container.
set -euo pipefail
umask 077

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

# Realtime creates its own role during service bootstrap. A bare database
# image does not have that role. Restore ownership without enabling a login
# or granting elevated privileges in the disposable cluster.
as_admin psql -X --no-password -U supabase_admin -d postgres -v ON_ERROR_STOP=1 <<'SQL'
do $$ begin
  if not exists(select from pg_roles where rolname='supabase_realtime_admin') then
    create role supabase_realtime_admin nologin;
  end if;
end $$;
SQL
as_admin createdb --no-password -U supabase_admin --template=template0 restore_drill </dev/null
as_admin sh -c 'cat > /tmp/restore-drill.dump' < "$archive"
# Supabase bootstrap metadata can refer to a GraphQL wrapper that is absent
# and event triggers owned by a demoted postgres role. App triggers and ACLs
# restore normally; the managed event triggers belong to stack initialization.
as_admin pg_restore --list /tmp/restore-drill.dump </dev/null \
  | awk '!/^[0-9]+; [0-9]+ [0-9]+ (ACL graphql_public FUNCTION graphql\(|EVENT TRIGGER - issue_)/' \
  | as_admin sh -c 'cat > /tmp/restore-drill.list'
as_admin pg_restore --no-password -U supabase_admin -d restore_drill \
  --exit-on-error --single-transaction --no-tablespaces \
  --use-list=/tmp/restore-drill.list /tmp/restore-drill.dump </dev/null

as_admin psql -X --no-password -U supabase_admin -d restore_drill -v ON_ERROR_STOP=1 <<'SQL'
do $$ begin
  if to_regclass('auth.users') is null or to_regclass('auth.identities') is null then
    raise exception 'Missing Auth schema';
  end if;
  if not exists (select 1 from pg_class where oid = 'public.personal_items'::regclass and relrowsecurity)
     or not has_table_privilege('authenticated', 'public.personal_items', 'SELECT') then
    raise exception 'Personal items RLS or grants missing';
  end if;
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public') then
    raise exception 'Missing Realtime publication or table membership';
  end if;
  if not exists (select 1 from pg_extension where extname = 'vector')
     or not exists (select 1 from pg_indexes where schemaname = 'private'
       and tablename = 'openjiuwen_memory_vectors' and indexdef ilike '%using hnsw%') then
    raise exception 'Missing vector extension or HNSW index';
  end if;
end $$;

-- Exercise the restored database, never return application data to stdout.
begin;
do $$ declare
  k text := gen_random_uuid()::text;
  v extensions.vector(1024) := array_fill(1::real, array[1024])::extensions.vector;
  d float8;
  occurrence_column name;
begin
  -- Migration 111 replaced the next item ID with an issuance flag.
  -- Exactly one of these must exist, including when restoring older archives.
  select attname into strict occurrence_column from pg_catalog.pg_attribute
    where attrelid='public.personal_items'::regclass and not attisdropped
      and attname in ('next_occurrence_id','next_occurrence_generated');
  if has_table_privilege('anon', 'public.personal_items', 'TRUNCATE')
    or has_column_privilege('authenticated','public.personal_items',occurrence_column,'UPDATE')
    or has_column_privilege('authenticated','public.personal_items',occurrence_column,'INSERT')
    or not has_table_privilege('service_role','public.deletion_requests','SELECT') then
    raise exception 'Unexpected client or worker grants after restore';
  end if;
  insert into private.openjiuwen_memory_vectors(collection_name,doc_id,embedding)
    values (k,k,v);
  select embedding operator(extensions.<=>) v into strict d
    from private.openjiuwen_memory_vectors where collection_name=k and doc_id=k;
  if d is null or abs(d)>1e-6 then raise exception 'Vector comparison failed'; end if;
  perform set_config('request.jwt.claim.sub',k,true);
end $$;
set local role authenticated;
do $$ begin
  if auth.uid() is null or exists (select from public.personal_items limit 1) then
    raise exception 'Unexpected access for synthetic identity';
  end if;
end $$;
rollback;
SQL
if [[ -n "$report_dir" ]]; then
  report_tmp="$(mktemp "$report_dir/.restore-drill.XXXXXX")"
  printf '%s\n%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$(basename -- "$archive")" > "$report_tmp"
  chmod 644 "$report_tmp"
  mv -- "$report_tmp" "$report_dir/restore-drill.latest"
fi
echo 'Restore verified (Auth, ACL/RLS, Realtime publication pgvector index and synthetic queries).'
