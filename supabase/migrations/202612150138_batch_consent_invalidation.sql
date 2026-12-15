-- The consent write gate still covers the entire change. Keep the memory
-- row triggers for audit, comparison descendants, portraits and vector pruning.
begin;
set local lock_timeout = '5s';

create or replace function private.invalidate_consent_memories(p_ids uuid[])
returns void language plpgsql set search_path = '' as $$
declare
  mid uuid;
begin
  if coalesce(cardinality(p_ids),0)=0 then return; end if;

  -- Comparison children backed by shared evidence can enqueue a new
  -- extraction when an input changes. Preserve the original row order and
  -- visibility in that case, even if both parent and child are direct roots.
  if exists (
    select from private.memory_comparison_dependencies d
    join private.memory_sources s on s.memory_id=d.memory_id
    where d.memory_id=any(p_ids)
      and s.source_table not in ('personal_items','private_notes','profile_entries')
  ) then
    foreach mid in array p_ids loop
      perform private.invalidate_memory(mid);
    end loop;
    return;
  end if;

  update private.memory_units
     set lifecycle_state='inactive', version=version+1, updated_at=clock_timestamp()
   where id=any(p_ids) and lifecycle_state<>'inactive';

  -- Consent dependencies may also name already inactive memories. Repair
  -- their context and purge records too, without incrementing versions again.
  with recursive affected(kind,id) as (
    select d.artifact_kind,d.artifact_id from private.context_dependencies d
     where d.dependency_kind='memory' and d.dependency_table='memory_units'
       and d.dependency_id=any(p_ids)
    union
    select d.artifact_kind,d.artifact_id
      from affected a join private.context_dependencies d
        on d.dependency_kind='artifact' and d.dependency_table=a.kind and d.dependency_id=a.id
  )
  -- A blocked node can still lead to an allowed descendant.
  update private.context_artifacts c set context_allowed=false
    from affected a
   where c.artifact_kind=a.kind and c.artifact_id=a.id and c.context_allowed;

  insert into private.memory_outbox(event_type,memory_id,generation_key)
    select 'purge',id,id::text from unnest(p_ids) r(id) on conflict do nothing;
end $$;
revoke all on function private.invalidate_consent_memories(uuid[]) from public,anon,authenticated,service_role;

create or replace function private.memory_consent_after() returns trigger
language plpgsql security definer set search_path='' as $$
declare cid uuid; s record; k text; uid uuid;
begin
  cid:=case when tg_op='DELETE' then old.id else new.id end;
  if coalesce(new.purpose,old.purpose)='source_memory' then
    uid:=coalesce(new.owner_id,old.owner_id);
    foreach k in array array['personal_items','private_notes'] loop
      if tg_op='UPDATE' and (
        (not (old.enabled and k=any(old.source_tables)) and not (new.enabled and k=any(new.source_tables)))
        or coalesce((old.source_versions->>k)::bigint,old.version)
          =coalesce((new.source_versions->>k)::bigint,new.version)
      ) then continue;end if;
      delete from private.portrait_changes where owner_id=uid and source_table=k;
      if tg_op<>'INSERT' then
        perform private.invalidate_consent_memories(array(
          select m.id from private.memory_units m
          where m.owner_id=uid and m.scope_type='personal' and m.lifecycle_state<>'inactive'
            and exists(select from private.memory_sources ms where ms.memory_id=m.id and ms.source_table=k)
        ));
      end if;
      if tg_op<>'DELETE' and new.enabled and k=any(new.source_tables) then
        perform private.queue_portrait_source(v.source_table,v.source_id)
          from private.source_revisions v where v.owner_id=uid and v.source_table=k and not v.deleted
          and v.origin_at>=coalesce((new.source_since->>k)::timestamptz,new.since_at);
      end if;
    end loop;
    return null;
  end if;

  perform private.invalidate_consent_memories(array(
    select memory_id from private.memory_dependencies where consent_id=cid
  ));
  if tg_op<>'DELETE' then
    -- A local deny can supersede a global allow. Check snapshots only for
    -- roots not already handled by the direct dependency pass above.
    perform private.invalidate_consent_memories(array(
      -- Filter before calling the per-source authorization function.
      with remaining as materialized (
        select m.id,m.authorization_snapshot from private.memory_units m
         where (m.owner_id=new.owner_id or (m.scope_type='shared' and m.relationship_id=new.relationship_id))
         and (new.relationship_id is null or m.relationship_id=new.relationship_id)
         and not exists(select from private.memory_dependencies d where d.consent_id=cid and d.memory_id=m.id)
      )
      select m.id from remaining m
       where exists(
           select from private.memory_sources ms where ms.memory_id=m.id
             and private.memory_source_authorization(ms.source_table,ms.source_id)
                 is distinct from coalesce(ms.source_authorization,m.authorization_snapshot)
         )
    ));
    if new.enabled then
      for s in select source_table,source_id from private.source_revisions where
        (owner_id=new.owner_id or (source_table='relationship_wish_cards' and relationship_id=new.relationship_id))
        and (new.relationship_id is null or relationship_id=new.relationship_id) and not deleted loop
        perform private.enqueue_memory_source(s.source_table,s.source_id);
      end loop;
    end if;
  end if;
  return null;
end $$;

commit;
