-- A companion space is removed before the account's other private data.
-- Keep the revision tombstone on cascades, but never enqueue advice for a
-- relationship that has already gone away. Direct note deletion still emits.
begin;
set local lock_timeout = '3s';

create or replace function private.note_revision_after()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  n public.private_notes;
  rev bigint;
begin
  if tg_op = 'DELETE' then
    n := old;
    rev := old.revision + 1;
  else
    n := new;
    rev := new.revision;
  end if;
  insert into private.source_revisions(
    source_table, source_id, owner_id, relationship_id, revision, deleted, origin_at
  ) values (
    'private_notes', n.id, n.owner_id, n.relationship_id, rev, tg_op = 'DELETE', n.created_at
  ) on conflict (source_table, source_id) do update
    set revision = excluded.revision, deleted = excluded.deleted, changed_at = clock_timestamp();

  if tg_op = 'DELETE' and not exists (
    select from public.relationships where id = n.relationship_id
  ) then
    return null;
  end if;

  if tg_op <> 'INSERT' or n.created_at = transaction_timestamp()
     or n.created_at > clock_timestamp() - interval '24 hours' then
    insert into private.advice_source_events(relationship_id, owner_id, source_id, revision, event_type)
    values (n.relationship_id, n.owner_id, n.id, rev,
            case when tg_op = 'DELETE' then 'delete' else 'upsert' end)
    on conflict do nothing;
  end if;
  return null;
end $$;
revoke all on function private.note_revision_after() from public, anon, authenticated, service_role;
commit;
