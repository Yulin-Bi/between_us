-- Keep the exact overview count independent of the 20-row list cursor.
begin;
set local lock_timeout = '5s';

create or replace function private.personal_portrait_count(p_owner uuid)
returns bigint language plpgsql stable security invoker set search_path = '' as $$
begin
  -- Avoid planning the full graph for new accounts or profile-only users.
  if not exists (
    select from private.memory_units m
     where m.owner_id=p_owner and m.scope_type='personal' and m.lifecycle_state='active'
       and m.content is not null
       and not exists(select from private.memory_sources s
                       where s.memory_id=m.id and s.source_table='profile_entries')
  ) then return 0; end if;

  return (
    with candidates as materialized (
      select m.id,m.authorization_snapshot,m.valid_until,
             exists(select from private.memory_comparison_dependencies d where d.memory_id=m.id) as compared
        from private.memory_units m
       where m.owner_id=p_owner and m.scope_type='personal' and m.lifecycle_state='active'
         and m.content is not null and (m.valid_until is null or m.valid_until>clock_timestamp())
         and not exists(select from private.memory_sources s
                         where s.memory_id=m.id and s.source_table='profile_entries')
    ), evidence as materialized (
      -- Retain every input, even a missing or revoked one. A single invalid
      -- edge must disqualify its entire portrait. An empty portrait has no row.
      select m.id,s.source_table,s.source_id,
             coalesce(s.source_authorization,m.authorization_snapshot) as expected,
             v.owner_id,v.relationship_id,v.forget_epoch,v.origin_at
        from candidates m join private.memory_sources s on s.memory_id=m.id
        left join private.source_revisions v
          on v.source_table=s.source_table and v.source_id=s.source_id
         and v.revision=s.source_version and not v.deleted
       where not m.compared
    ), eligible as materialized (
      -- Check all source-specific policy here, before grouping. The remaining
      -- grant (membership, epochs, account status and consent version) depends
      -- only on owner, table, space and forget epoch for these two source types.
      -- If personal source policy gains another per-record input, it must
      -- also participate here. Never group across source types or spaces.
      select distinct e.source_table,e.source_id,
             first_value(e.source_id) over (
               partition by e.source_table,e.relationship_id,e.forget_epoch order by e.source_id
             ) as representative
        from evidence e join private.memory_consents c
          on c.owner_id=p_owner and c.purpose='source_memory' and c.relationship_id is null
       where e.owner_id=p_owner and e.source_table in ('personal_items','private_notes')
         and c.enabled and e.source_table=any(c.source_tables)
         and e.origin_at>=c.since_at
         and e.origin_at>=coalesce((c.source_since->>e.source_table)::timestamptz,c.since_at)
         and not exists(select from private.memory_suppressions x
                         where x.owner_id=p_owner and x.source_table=e.source_table and x.source_id=e.source_id)
    ), grants as materialized (
      select source_table,representative,
             private.memory_source_authorization(source_table,representative) as snapshot
        from (select distinct source_table,representative from eligible) representatives
    ), ordinary as (
      select e.id from evidence e
        left join eligible k on k.source_table=e.source_table and k.source_id=e.source_id
        left join grants g on g.source_table=k.source_table and g.representative=k.representative
       group by e.id
      having bool_and(case
        when e.owner_id is null then false
        when e.owner_id=p_owner and e.source_table in ('personal_items','private_notes')
          then g.snapshot is not distinct from e.expected
        else private.memory_source_authorization(e.source_table,e.source_id) is not distinct from e.expected
      end)
    ), batches as (
      -- Bound the number of roots per recursive walk. Preserve comparison
      -- versions, cycles, legacy snapshots and each ancestor's own permissions.
      select array_agg(id) as ids from (
        select id,(row_number() over ()-1)/64 as batch from candidates where compared
      ) numbered group by batch
    ), valid as (
      select id from ordinary
      union all
      select r.id from batches b cross join lateral private.valid_vector_roots(b.ids) r(id)
    )
    select count(*) from valid v join candidates m on m.id=v.id
     where m.valid_until is null or m.valid_until>clock_timestamp()
  );
end $$;
revoke all on function private.personal_portrait_count(uuid) from public,anon,authenticated,service_role;

create or replace function public.personal_memory_state(p_preferences boolean default false, p_count boolean default false)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); st private.preference_state; answers jsonb:='[]'; total bigint;
begin
 if uid is null then raise exception 'FORBIDDEN';end if;
 select * into st from private.preference_state where owner_id=uid;
 if p_preferences or st.onboarding_status='pending' then
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', e.id,
        'field', e.field,
        'value', e.value,
        'version', e.revision,
        'suppressed', exists (
          select 1
            from private.memory_suppressions s
           where s.owner_id = uid
             and s.source_table = 'profile_entries'
             and s.source_id = e.id
        )
      )
      order by e.field
    ),
    '[]'::jsonb
  )
    into answers
    from private.profile_entries e
   where e.owner_id = uid;

 end if;
 if p_count then
  total:=private.personal_portrait_count(uid);
 end if;
 return jsonb_build_object(
   'version',coalesce(st.version,0),'onboarding_status',coalesce(st.onboarding_status,'existing'),
   'analysis_enabled',exists(select from private.memory_consents c where c.owner_id=uid
      and c.purpose='profile_memory' and c.relationship_id is null and c.enabled and 'profile_entries'=any(c.source_tables)),
   'paused',exists(select from public.deletion_requests d where d.user_id=uid),
   'entries',answers,'portrait_count',total);
end $$;

commit;
