-- 107. A destructive operation holds the same exclusive AI fence as before.
begin;
set local lock_timeout='5s';
-- One transitive invalidation per DELETE statement. Keep body edits row-scoped.
-- Keep traversing disabled intermediate nodes, even when no write is necessary.
create or replace function private.invalidate_deleted_chat_messages()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  with recursive affected(kind,id) as (
    select 'agent_message'::text, old_msg.id from deleted_chat_rows old_msg
    union
    select d.artifact_kind,d.artifact_id
      from private.context_dependencies d
      join affected a
        on d.dependency_kind='artifact'
       and d.dependency_table=a.kind and d.dependency_id=a.id
  )
  update private.context_artifacts c set context_allowed=false
    from affected a
   where c.artifact_kind=a.kind and c.artifact_id=a.id and c.context_allowed;
  insert into private.legacy_context_blocks(owner_id,scene)
    select distinct owner_id,'personal_chat' from deleted_chat_rows
    on conflict do nothing;
  return null;
end $$;
revoke all on function private.invalidate_deleted_chat_messages()
  from public, anon, authenticated, service_role;

drop trigger chat_body_changed on public.agent_messages;
create trigger chat_body_changed after update on public.agent_messages
  for each row execute function private.context_body_changed();
create trigger chat_messages_deleted after delete on public.agent_messages
  referencing old table as deleted_chat_rows
  for each statement execute function private.invalidate_deleted_chat_messages();

-- Reap a bounded set of disabled, absent message nodes. A remaining dependent
-- protects every ancestor it still points to, including through disabled nodes.
-- Keep recovery IDs, pending snapshot history and legacy deny records intact.
create function private.prune_deleted_chat_context(p_limit integer)
returns integer language plpgsql security definer set search_path='' as $$
declare n int;
begin
  perform private.lock_ai_state();
  with recursive candidates as materialized (
    select c.artifact_id as id
    from private.context_artifacts c
    where c.artifact_kind='agent_message' and not c.context_allowed
      and not exists (select from public.agent_messages m where m.id=c.artifact_id)
      and not exists (select from private.chat_input_snapshots s
         where s.expires_at>now() and s.owner_id=c.owner_id and c.artifact_id=any(s.history_ids))
    order by c.artifact_id
    limit greatest(1,least(coalesce(p_limit,100),500))
  ), protected(id) as (
    select c.id from candidates c
    join private.context_dependencies d on d.dependency_kind='artifact'
     and d.dependency_table='agent_message' and d.dependency_id=c.id
    where d.artifact_kind<>'agent_message' or not exists
       (select from candidates x where x.id=d.artifact_id)
    union
    select c.id from protected p
      join private.context_dependencies d on d.artifact_kind='agent_message'
       and d.artifact_id=p.id and d.dependency_kind='artifact' and d.dependency_table='agent_message'
      join candidates c on c.id=d.dependency_id
  )
  delete from private.context_artifacts a using candidates c
   where a.artifact_id=c.id and a.artifact_kind='agent_message' and not a.context_allowed
     and not exists (select from protected p where p.id=c.id);
  get diagnostics n=row_count;
  -- A long graph may extend outside the batch. Remove terminal nodes to guarantee progress.
  if n=0 then
    delete from private.context_artifacts a
     where a.artifact_kind='agent_message' and a.artifact_id in (
       select c.artifact_id from private.context_artifacts c
        where c.artifact_kind='agent_message' and not c.context_allowed
          and not exists(select from public.agent_messages m where m.id=c.artifact_id)
          and not exists(select from private.context_dependencies d where d.dependency_kind='artifact'
              and d.dependency_table='agent_message' and d.dependency_id=c.artifact_id)
          and not exists(select from private.chat_input_snapshots s where s.owner_id=c.owner_id
              and s.expires_at>now() and c.artifact_id=any(s.history_ids))
        limit greatest(1,least(coalesce(p_limit,100),500)));
    get diagnostics n=row_count;
  end if;
  return n;
end $$;
revoke all on function private.prune_deleted_chat_context(integer) from public,anon,authenticated,service_role;

create or replace function public.purge_memory_batch(p_limit integer default 100)
returns integer language plpgsql security definer set search_path='' as $$
declare n integer;
begin
  n:=private.purge_memory_batch_before_p4(p_limit);
  delete from private.advice_deliveries where delivered_at<now()-interval '30 days';
  perform private.prune_deleted_chat_context(p_limit);
  return n;
end $$;
commit;
