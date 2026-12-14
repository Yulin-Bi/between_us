-- 097. Keep evidence, authorization and processing progress in the same transaction.
begin;
set local lock_timeout='5s';

-- Earlier single-domain and shared records retain their existing snapshot.
-- New cross-source portraits keep the precise authorization of every input.
alter table private.memory_sources add column source_authorization jsonb;

create or replace function private.memory_unit_valid_before_comparisons(p_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
      from private.memory_units m
     where m.id = p_id
       and m.lifecycle_state = 'active'
       and m.content is not null
       and (m.valid_until is null or m.valid_until > clock_timestamp())
       and exists (
         select 1 from private.memory_sources s0 where s0.memory_id = m.id
       )
       and not exists (
         select 1
           from private.memory_sources s
          where s.memory_id = m.id
            and (
              not exists (
                select 1
                  from private.source_revisions v
                 where v.source_table = s.source_table
                   and v.source_id = s.source_id
                   and v.revision = s.source_version
                   and not v.deleted
              )
              or private.memory_source_authorization(s.source_table, s.source_id)
                   is distinct from coalesce(s.source_authorization,m.authorization_snapshot)
            )
       )
  );
$$;

create or replace function private.memory_consent_after() returns trigger language plpgsql security definer set search_path='' as $$
declare cid uuid; mid uuid; s record;
begin
 cid:=case when TG_OP='DELETE' then old.id else new.id end;
 for mid in select memory_id from private.memory_dependencies where consent_id=cid loop perform private.invalidate_memory(mid); end loop;
 -- A newly added local deny also supersedes a formerly effective global allow.
 if TG_OP<>'DELETE' then
  for mid in select m.id from private.memory_units m where
   (owner_id=new.owner_id or (scope_type='shared' and relationship_id=new.relationship_id)) and
   (new.relationship_id is null or relationship_id=new.relationship_id) and exists(select 1 from private.memory_sources ms
    where ms.memory_id=m.id and private.memory_source_authorization(ms.source_table,ms.source_id) is distinct from coalesce(ms.source_authorization,m.authorization_snapshot))
   loop perform private.invalidate_memory(mid); end loop;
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

create or replace function public.personal_portraits(p_archived boolean, p_before timestamptz, p_id uuid, p_detail uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); paused boolean; items jsonb;
begin
 select exists(select from public.deletion_requests where user_id=uid) into paused;
 if uid is null or p_archived is null or (p_archived and paused) then raise exception 'FORBIDDEN';end if;
 with page as materialized (
  select m.* from private.memory_units m
   where m.owner_id=uid and m.scope_type='personal' and m.content is not null
   and m.lifecycle_state=case when p_archived then 'archived' else 'active' end
   and (p_detail is null or m.id=p_detail)
   and (p_before is null or (m.updated_at,m.id)<(p_before,p_id))
   and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
   and case when not p_archived then private.memory_unit_valid(m.id) else true
  and (m.relationship_id is null or private.is_member(m.relationship_id))
  and exists(select 1 from private.memory_sources where memory_id=m.id)
  and not exists(select 1 from private.memory_sources s where s.memory_id=m.id and (
   not exists(select 1 from private.source_revisions v where v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted)
   or private.memory_source_authorization(s.source_table,s.source_id) is distinct from coalesce(s.source_authorization,m.authorization_snapshot)))
  and not exists(
   with recursive inputs(id,version) as (
    select input_memory_id,input_version from private.memory_comparison_dependencies where memory_id=m.id
    union select d.input_memory_id,d.input_version from private.memory_comparison_dependencies d join inputs i on d.memory_id=i.id
   ) select 1 from inputs i where i.id=m.id or not exists(select 1 from private.memory_units parent where parent.id=i.id and parent.version=i.version and private.memory_unit_valid(parent.id))
  )
   end
   order by m.updated_at desc,m.id desc limit 20
 )
 select coalesce(jsonb_agg(jsonb_build_object(
   'id',m.id,'content',m.content,'type',m.memory_type,'version',m.version,
   'relationship_id',m.relationship_id,'confirmation_state',m.confirmation_state,
   'lifecycle_state',m.lifecycle_state,'updated_at',m.updated_at,'source_kind','inferred',
   'context_tag',m.context_tag,'confidence',m.confidence,'valid_until',m.valid_until,
   'operation',m.operation,'related_memory',m.related_memory,'related_memory_version',m.related_memory_version,
   'factual_basis',case when p_detail is not null then m.factual_basis end,
   'source_refs',case when p_detail is null then '[]'::jsonb else coalesce((select jsonb_agg(
       jsonb_build_object('table',s.source_table,'id',s.source_id,'version',s.source_version))
       from private.memory_sources s where s.memory_id=m.id),'[]') end
 ) order by m.updated_at desc,m.id desc),'[]') into items from page m;
 return jsonb_build_object('paused',paused,'memories',items);
end $$;

create or replace function public.get_memory_sources(p_id uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); m private.memory_units; result jsonb;
begin
 perform private.lock_ai_state();
 if uid is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 select * into m from private.memory_units where id=p_id;
 if not found then raise exception 'FORBIDDEN';end if;
 if m.scope_type='personal' then
  if m.owner_id is distinct from uid then raise exception 'FORBIDDEN';end if;
  if m.lifecycle_state='archived' then
   if (public.personal_portraits(true,null,null,p_id) #>> '{memories,0,id}') is distinct from p_id::text then
    raise exception 'STALE_CONTEXT';
   end if;
  elsif private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 elsif m.scope_type='shared' then
  if not private.is_member(m.relationship_id) or m.memory_type<>'pattern' then raise exception 'FORBIDDEN';end if;
  if private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 else raise exception 'FORBIDDEN';end if;

 select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'content',r.record->>'content','created_at',r.record->>'at') order by v.origin_at,s.source_id),'[]') into result
 from private.memory_sources s
 join private.source_revisions v on v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted
 cross join lateral (select private.extraction_record(s.source_table,s.source_id) as record) r
 where s.memory_id=p_id and private.memory_source_authorization(s.source_table,s.source_id)=coalesce(s.source_authorization,m.authorization_snapshot)
  and ((m.scope_type='personal' and s.source_table in ('personal_items','private_notes') and v.owner_id=uid)
    or (m.scope_type='shared' and s.source_table in ('relationship_wish_cards','lightweight_agreements','proposals') and v.relationship_id=m.relationship_id))
  and r.record->>'content' is not null;
 return result;
end $$;

create or replace function private.insert_cross_source_memory_candidates(
  p_owner uuid,
  p_candidates jsonb,
  p_source_refs jsonb,
  p_existing_memory_refs jsonb
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_verified_refs jsonb := '[]'::jsonb;
  v_primary_auth jsonb := null;
  v_primary_src_id uuid := null;
  v_all_consents jsonb := '[]'::jsonb;
  v_ref jsonb;
  v_ref_table text;
  v_ref_id uuid;
  v_ref_rev bigint;
  v_cur_rev bigint;
  v_cur_auth jsonb;
  v_mem_ref jsonb;
  v_mem_id uuid;
  v_mem_ver bigint;
  v_cur_mem_ver bigint;
  x jsonb;
  c jsonb;
  raw_type text;
  mapped_type text;
  mapped_tag text;
  body text;
  quote text;
  mid uuid;
  inserted_count integer := 0;
  valid_duplicate boolean := false;
  relevant_relationship uuid;
begin
  if p_owner is null or jsonb_typeof(p_candidates) is distinct from 'array' then
    raise exception 'INVALID_INPUT';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  -- Strictly require a non-empty source snapshot; NO legacy fallback allowed.
  if p_source_refs is null or jsonb_typeof(p_source_refs) is distinct from 'array' or jsonb_array_length(p_source_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  for v_ref in select * from jsonb_array_elements(p_source_refs) loop
    v_ref_table := v_ref->>'table';
    begin
      v_ref_id := (v_ref->>'id')::uuid;
      v_ref_rev := (v_ref->>'revision')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_ref_table not in ('personal_items', 'private_notes') or v_ref_id is null or v_ref_rev is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select s.revision, private.memory_source_authorization(s.source_table, s.source_id)
      into v_cur_rev, v_cur_auth
      from private.source_revisions s
     where s.owner_id = p_owner
       and s.source_table = v_ref_table
       and s.source_id = v_ref_id
       and s.deleted is false;

    if not found or v_cur_rev is distinct from v_ref_rev or v_cur_auth is null
       or v_cur_auth is distinct from v_ref->'authorization' then
      raise exception 'STALE_CONTEXT';
    end if;

    if v_primary_auth is null then
      v_primary_auth := v_cur_auth;
      v_primary_src_id := v_ref_id;
    end if;
    v_all_consents := v_all_consents || coalesce(v_cur_auth->'consents', '[]'::jsonb);
    v_verified_refs := v_verified_refs || jsonb_build_array(
      jsonb_build_object('table', v_ref_table, 'id', v_ref_id, 'revision', v_cur_rev, 'authorization', v_cur_auth)
    );
  end loop;

  -- Re-verify EVERY existing memory that entered the LLM prompt (id + version + validity).
  if jsonb_typeof(p_existing_memory_refs) is distinct from 'array' then
    raise exception 'STALE_CONTEXT';
  end if;
  for v_mem_ref in select * from jsonb_array_elements(p_existing_memory_refs) loop
    begin
      v_mem_id := (v_mem_ref->>'id')::uuid;
      v_mem_ver := (v_mem_ref->>'version')::bigint;
    exception when others then
      raise exception 'STALE_CONTEXT';
    end;
    if v_mem_id is null or v_mem_ver is null then
      raise exception 'STALE_CONTEXT';
    end if;

    select m.version
      into v_cur_mem_ver
      from private.memory_units m
     where m.id = v_mem_id
       and m.owner_id = p_owner
       and m.scope_type = 'personal'
       and m.lifecycle_state = 'active'
       and m.confirmation_state in ('confirmed', 'candidate')
       and private.memory_unit_valid(m.id) is true;

    if not found or v_cur_mem_ver is distinct from v_mem_ver then
      raise exception 'STALE_CONTEXT';
    end if;
  end loop;

  if v_primary_auth is null or jsonb_array_length(v_verified_refs) = 0 then
    raise exception 'STALE_CONTEXT';
  end if;

  -- A single space can be recorded on the unit. Cross-space conclusions
  -- remain personal and are excluded from any one relationship's chat.
  select case when count(distinct r) = 1 then (array_agg(r) filter(where r is not null))[1] end
    into relevant_relationship
    from (select (ref->'authorization'->>'relationship_id')::uuid r
          from jsonb_array_elements(v_verified_refs) ref) a;

  for x in select * from jsonb_array_elements(p_candidates) limit 5 loop
    body := btrim(coalesce(x->>'content', ''));
    if length(body) not between 8 and 240 then
      continue;
    end if;
    if body ~ '(抑郁症|焦虑症|人格障碍|精神疾病|依恋类型|性取向|政治倾向|宗教信仰|身份证|确诊|诊断)' then
      continue;
    end if;

    if exists (
      select 1
      from private.memory_units m
      where m.scope_type = 'personal'
        and m.owner_id = p_owner
        and m.lifecycle_state = 'active'
        and m.confirmation_state in ('confirmed', 'candidate')
        and lower(btrim(m.content)) = lower(body)
        and private.memory_unit_valid(m.id)
    ) then
      valid_duplicate := true;
      continue;
    end if;

    raw_type := coalesce(x->>'memory_type', 'habit_pattern');
    mapped_type := case raw_type
      when 'life_goal' then 'goal'
      when 'preference' then 'preference'
      else 'pattern'
    end;
    mapped_tag := case raw_type
      when 'life_goal' then 'goal'
      when 'emotional_trigger' then 'emotion_pattern'
      when 'relationship_style' then 'communication'
      when 'preference' then 'care'
      else 'event'
    end;
    quote := left(btrim(coalesce(x->>'evidence_quote', body)), 140);

    insert into private.memory_units (
      scope_type,
      owner_id,
      relationship_id,
      memory_type,
      content,
      authorization_snapshot,
      factual_basis,
      context_tag,
      confidence,
      valid_until,
      operation,
      confirmation_state,
      lifecycle_state
    )
    values (
      'personal',
      p_owner,
      relevant_relationship,
      mapped_type,
      body,
      v_primary_auth,
      jsonb_build_array(jsonb_build_object('source_id', v_primary_src_id, 'quote', quote)),
      mapped_tag,
      0.85,
      clock_timestamp() + interval '180 days',
      'ADD',
      'candidate',
      'active'
    )
    returning id into mid;

    for v_ref in select * from jsonb_array_elements(v_verified_refs) loop
      insert into private.memory_sources (memory_id, source_table, source_id, source_version, source_authorization)
      values (mid, v_ref->>'table', (v_ref->>'id')::uuid, (v_ref->>'revision')::bigint, v_ref->'authorization')
      on conflict do nothing;
    end loop;

    for c in select * from jsonb_array_elements(v_all_consents) loop
      insert into private.memory_dependencies (memory_id, consent_id, consent_version)
      values (mid, (c->>'id')::uuid, (c->>'version')::bigint)
      on conflict do nothing;
    end loop;

    insert into private.memory_comparison_dependencies(memory_id, input_memory_id, input_version)
    select mid, ref.id, ref.version
    from jsonb_to_recordset(p_existing_memory_refs) as ref(id uuid, version bigint)
    on conflict do nothing;

    insert into private.memory_audit (operation, memory_id, status)
    values ('ADD', mid, 'done');

    if private.memory_unit_valid(mid) is not true then raise exception 'STALE_CONTEXT';end if;
    inserted_count := inserted_count + 1;
  end loop;

  -- An explicitly empty or deduplicated result is valid. A malformed
  -- non-empty result must not consume the source cursor in the outer RPC.
  if inserted_count=0 and not valid_duplicate and jsonb_array_length(p_candidates)>0 then
    raise exception 'INVALID_MEMORY';
  end if;
  return inserted_count;
end $$;

-- Only the owner's processing epoch may change during a reversible pause.
-- Snapshot changes below are atomic with account withdrawal.
create function private.resume_portrait(p_id uuid,p_owner uuid) returns boolean
language plpgsql security definer set search_path='' as $$
declare m private.memory_units; s record; current_auth jsonb; epoch_path text[]:=array['processing_epochs',p_owner::text];
begin
  select * into m from private.memory_units where id=p_id and owner_id=p_owner
    and scope_type='personal' and lifecycle_state in ('paused','archived') for update;
  if not found or exists(select from public.deletion_requests where user_id=p_owner) then return false;end if;
  for s in select ms.*,v.revision,v.deleted from private.memory_sources ms
      join private.source_revisions v using(source_table,source_id)
      where ms.memory_id=p_id loop
    current_auth:=private.memory_source_authorization(s.source_table,s.source_id);
    if current_auth is null or s.deleted or s.revision<>s.source_version
        or (s.source_authorization #- epoch_path) is distinct from (current_auth #- epoch_path) then
      return false;
    end if;
  end loop;
  if current_auth is null then return false;end if;
  update private.memory_sources set source_authorization=jsonb_set(source_authorization,epoch_path,current_auth #> epoch_path)
    where memory_id=p_id;
  update private.memory_units set authorization_snapshot=jsonb_set(authorization_snapshot,epoch_path,current_auth #> epoch_path),
    lifecycle_state=case when lifecycle_state='paused' then 'active' else lifecycle_state end,
    version=version+case when lifecycle_state='paused' then 1 else 0 end where id=p_id;
  return true;
end $$;
revoke all on function private.resume_portrait(uuid,uuid) from public,anon,authenticated,service_role;

create or replace function private.memory_processing_changed() returns trigger language plpgsql security definer set search_path='' as $$
declare m record; a jsonb; x record; valid boolean; uid uuid;
begin
 uid:=(to_jsonb(new)->>'user_id')::uuid;
 for m in select * from private.memory_units where
  (TG_TABLE_NAME='membership_epochs' and (
      relationship_id=(to_jsonb(new)->>'relationship_id')::uuid
      or exists(select from private.memory_sources s join private.source_revisions r
         using(source_table,source_id) where s.memory_id=memory_units.id
         and s.source_authorization is not null and r.relationship_id=(to_jsonb(new)->>'relationship_id')::uuid)))
  or (TG_TABLE_NAME='processing_epochs' and (owner_id=uid or authorization_snapshot->'processing_epochs' ? uid::text)) loop
  if TG_TABLE_NAME='membership_epochs' then perform private.invalidate_memory(m.id);
  elsif exists(select 1 from public.deletion_requests where user_id=uid) then
   -- Grace period is reversible: stop reads and invalidate generation snapshots, retain body.
   update private.memory_units set lifecycle_state='paused',version=version+1 where id=m.id and lifecycle_state='active';
   perform private.invalidate_context('memory','memory_units',m.id);
  elsif m.lifecycle_state='paused' then
   if exists(select 1 from jsonb_object_keys(m.authorization_snapshot->'processing_epochs') party
    join public.deletion_requests d on d.user_id=party::uuid) then continue; end if;
   if exists(select from private.memory_sources where memory_id=m.id and source_authorization is not null) then
     if private.resume_portrait(m.id,uid) is not true then perform private.invalidate_memory(m.id);end if;
     continue;
   end if;
   valid:=true; a:=null;
   for x in select * from private.memory_sources where memory_id=m.id loop
    if not exists(select 1 from private.source_revisions where source_table=x.source_table and source_id=x.source_id and revision=x.source_version and not deleted) then valid:=false; exit; end if;
    if a is null then a:=private.memory_source_authorization(x.source_table,x.source_id);
    elsif a is distinct from private.memory_source_authorization(x.source_table,x.source_id) then valid:=false; end if;
   end loop;
   if valid and a is not null then
    update private.memory_units set lifecycle_state='active',authorization_snapshot=a,version=version+1 where id=m.id;
   else perform private.invalidate_memory(m.id); end if;
  end if;
 end loop;
 if TG_TABLE_NAME='processing_epochs' and not exists(select 1 from public.deletion_requests where user_id=uid) then
  for x in select source_table,source_id from private.source_revisions v where not deleted and (owner_id=uid or
    (source_table='relationship_wish_cards' and exists(select 1 from public.relationship_wish_cards c where c.id=v.source_id and uid in(c.sender_id,c.recipient_id)))) loop
   perform private.enqueue_memory_source(x.source_table,x.source_id);
  end loop;
 end if;
 return null;
end $$;

-- Preserve 096's existing archive checks and restore per-source snapshots
-- only on the user's explicit withdrawal, never by a generic epoch update.
alter function private.refresh_archived_authorization(uuid) rename to refresh_single_source_archives;
create function private.refresh_archived_authorization(p_owner uuid) returns void
language plpgsql security definer set search_path='' as $$
begin
  perform private.refresh_single_source_archives(p_owner);
  perform private.resume_portrait(m.id,p_owner) from private.memory_units m
  where m.owner_id=p_owner and m.lifecycle_state='archived' and m.content is not null
    and (m.relationship_id is null or private.is_member(m.relationship_id))
    and exists(select from private.memory_sources s where s.memory_id=m.id and s.source_authorization is not null)
    and not exists(select from private.memory_comparison_dependencies d where d.memory_id=m.id and not exists(
      select from private.memory_units parent where parent.id=d.input_memory_id
      and parent.version=d.input_version and private.memory_unit_valid(parent.id)));
end $$;
revoke all on function private.refresh_archived_authorization(uuid) from public,anon,authenticated,service_role;

-- Repair only candidate rows for which the original consent, processing
-- epoch and every source revision are still provable. Do not resurrect deleted,
-- archived or revoked items, or bind an old input to replacement members.
do $$
declare m private.memory_units; refs jsonb; stats int:=0; repaired int:=0;
begin
  perform private.lock_ai_state();
  for m in select u.* from private.memory_units u where u.scope_type='personal'
    and u.relationship_id is null and u.confirmation_state='candidate'
    and u.lifecycle_state='active' and u.operation='ADD'
    and u.valid_until>clock_timestamp()
    and (select count(distinct coalesce(r.relationship_id::text,'global'))
      from private.memory_sources s join private.source_revisions r using(source_table,source_id)
      where s.memory_id=u.id)>1
  loop
    stats:=stats+1;
    select jsonb_agg(jsonb_build_object('k',q.source_table,'id',q.source_id,'auth',q.a)) into refs
    from (
      select s.*,r.owner_id,r.revision,r.deleted,e.changed_at,
        private.memory_source_authorization(s.source_table,s.source_id) a
      from private.memory_sources s join private.source_revisions r using(source_table,source_id)
      left join private.membership_epochs e on e.relationship_id=r.relationship_id
      where s.memory_id=m.id
    ) q
    having bool_and(q.a is not null and q.owner_id=m.owner_id and q.source_table in ('private_notes','personal_items')
      and not q.deleted and q.source_version=q.revision and (q.changed_at is null or q.changed_at<=m.created_at)
      and (q.a-'relationship_id'-'membership_epoch')=(m.authorization_snapshot-'relationship_id'-'membership_epoch'))
      and bool_or(q.a=m.authorization_snapshot);
    if refs is not null then
      update private.memory_sources s set source_authorization=x->'auth'
        from jsonb_array_elements(refs) x where s.memory_id=m.id and s.source_table=x->>'k' and s.source_id=(x->>'id')::uuid;
      if private.memory_unit_valid(m.id) then repaired:=repaired+1;
      else update private.memory_sources set source_authorization=null where memory_id=m.id;end if;
    end if;
  end loop;
  raise notice 'Mixed-source candidates checked %, restored %',stats,repaired;
end $$;

-- A null relationship on its own is not evidence of global scope. Trace the
-- complete input graph, including comparisons, before scoring a portrait.
create function private.portrait_in_scope(p_memory uuid,p_owner uuid,p_relationship uuid,p_scene text)
returns boolean language sql stable security definer set search_path='' as $$
  with recursive inputs(id) as (
    select p_memory
    union
    select d.input_memory_id from private.memory_comparison_dependencies d join inputs i on i.id=d.memory_id
  )
  select not exists(
    select 1 from inputs i join private.memory_units m on m.id=i.id
    join private.memory_sources s on s.memory_id=m.id
    join private.source_revisions r using(source_table,source_id)
    where m.scope_type<>'personal' or m.owner_id is distinct from p_owner or r.owner_id is distinct from p_owner
      or s.source_table not in ('private_notes','personal_items','profile_entries')
      or (p_scene='personal_chat' and (
        (m.relationship_id is not null and m.relationship_id is distinct from p_relationship)
        or (s.source_table='private_notes' and r.relationship_id is distinct from p_relationship)
        or (r.relationship_id is not null and r.relationship_id is distinct from p_relationship)))
      or (p_scene in ('memo_review','emotion_review') and s.source_table<>'profile_entries' and not exists(
        select from public.ai_permissions p where p.owner_id=p_owner and p.enabled and p.auto_enabled
          and p.scope=case when s.source_table='private_notes' then 'emotion' else 'memo' end
          and p.scope||'_review'=p_scene and (p.processing_since is null or r.origin_at>=p.processing_since)
      ))
  );
$$;
revoke all on function private.portrait_in_scope(uuid,uuid,uuid,text) from public,anon,authenticated,service_role;

-- Both the on-demand recall endpoint and the immutable chat snapshot use
-- the same authorization projection. Bound each domain before exact ranking.
create function public.chat_recall_ledger(p_owner uuid,p_relationship uuid) returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare result jsonb;
begin
  if p_owner is null or exists(select from public.deletion_requests where user_id=p_owner)
    or not exists(select from public.relationships r join public.relationship_members rm on rm.relationship_id=r.id
      where r.id=p_relationship and r.status='active' and rm.user_id=p_owner)
    then raise exception 'FORBIDDEN';end if;
  with chosen as (
    (select m.id,e.field from private.memory_units m
      join private.memory_sources s on s.memory_id=m.id and s.source_table='profile_entries'
      join private.profile_entries e on e.id=s.source_id and e.owner_id=p_owner
      where m.owner_id=p_owner and m.scope_type='personal' and m.relationship_id is null
        and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
        and not exists(select from private.memory_sources other where other.memory_id=m.id and other.source_table<>'profile_entries')
        and exists(select from private.memory_consents where owner_id=p_owner and relationship_id is null and purpose='profile_memory'
          and enabled and 'profile_entries'=any(source_tables))
      order by e.field,m.id limit 5)
    union all
    (select m.id,'inferred' from private.memory_units m where m.owner_id=p_owner and m.scope_type='personal'
      and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
      and not exists(select from private.memory_sources where memory_id=m.id and source_table='profile_entries')
      and exists(select from private.memory_consents where owner_id=p_owner and relationship_id is null
        and purpose='source_memory' and enabled)
      and private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat')
      order by m.updated_at desc,m.id limit 32)
    union all
    (select m.id,'shared' from private.memory_units m where m.relationship_id=p_relationship and m.scope_type='shared'
      and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
      and (select count(*) from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id
        where c.relationship_id=p_relationship and purpose='space_memory' and enabled and c.membership_epoch=e.epoch)=2
      order by m.updated_at desc,m.id limit 32)
  )
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field',c.field,'updated_at',m.updated_at,
    'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,
    'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)
    order by m.updated_at desc,m.id),'[]') into result from chosen c join private.memory_units m on m.id=c.id;
  return result;
end $$;
revoke all on function public.chat_recall_ledger(uuid,uuid) from public,anon,authenticated;
grant execute on function public.chat_recall_ledger(uuid,uuid) to service_role;

create or replace function private.capture_personal_memory(p_owner uuid,p_relationship uuid,p_scene text,p_expires timestamptz)
returns jsonb language plpgsql security definer set search_path='' as $$
declare data jsonb; items jsonb; refs jsonb; sid uuid;
begin
  if p_scene='personal_chat' then
    -- Internal profile-only reads precede choosing a relationship.
    if p_relationship is null then
      return private.capture_personal_memory_p2(p_owner,null,p_scene,p_expires);
    end if;
    if not exists(select from private.memory_consents c where c.owner_id=p_owner and c.enabled and
       ((c.relationship_id is null and c.purpose in ('source_memory','profile_memory'))
        or (c.relationship_id=p_relationship and c.purpose='space_memory'))) then
      return jsonb_build_object('snapshot_id',null,'memories','[]'::jsonb);
    end if;
    items:=public.chat_recall_ledger(p_owner,p_relationship);
  else
    data:=private.capture_personal_memory_p2(p_owner,p_relationship,p_scene,p_expires);
    sid:=(data->>'snapshot_id')::uuid;
    select (data->'memories') || coalesce(jsonb_agg(jsonb_build_object(
      'id',m.id,'version',m.version,'field','inferred','content',m.content)),'[]') into items
    from (select * from private.memory_units m where m.owner_id=p_owner and m.scope_type='personal'
      and m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
      and not exists(select from private.memory_sources where memory_id=m.id and source_table='profile_entries')
      and exists(select from private.memory_consents where owner_id=p_owner and purpose='source_memory' and enabled)
      and private.portrait_in_scope(m.id,p_owner,null,p_scene)
      order by m.updated_at desc,m.id limit 3) m;
  end if;
  if jsonb_array_length(items)>0 then
    select jsonb_agg(jsonb_build_object('id',x->>'id','version',x->'version')) into refs from jsonb_array_elements(items) x;
    if sid is null then
      insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at)
        values(p_owner,p_relationship,p_scene,refs,p_expires) returning id into sid;
    else update private.memory_context_snapshots set items=refs where id=sid;end if;
  end if;
  return jsonb_build_object('snapshot_id',sid,'memories',items);
end $$;

create or replace function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; history jsonb; memories jsonb;
begin
 perform private.lock_chat_owner(p_owner);
 select * into r from private.chat_requests where owner_id=p_owner and request_id=p_request and token=p_token and status='running' and lease_until>clock_timestamp();
 if not found then raise exception 'FORBIDDEN'; end if;
 select * into s from private.chat_input_snapshots where id=r.snapshot_id;
 if not found or s.expires_at<=clock_timestamp() or s.processing_epoch<>coalesce((select epoch from private.processing_epochs where user_id=p_owner),0)
  or not exists(select 1 from private.membership_epochs where relationship_id=r.relationship_id and epoch=s.membership_epoch)
  or exists(select 1 from public.deletion_requests where user_id=p_owner)
  or not exists(select 1 from public.relationships rel join public.relationship_members m on m.relationship_id=rel.id where rel.id=r.relationship_id and rel.status='active' and m.user_id=p_owner)
  or private.memory_context_valid(s.memory_snapshot,p_owner) is not true
  or private.chat_history_valid(s.history_ids,p_owner,r.relationship_id) is not true then raise exception 'STALE_CONTEXT'; end if;
 select coalesce(jsonb_agg(jsonb_build_object('role',role,'content',content) order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'updated_at',m.updated_at,'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'confirmed_memories',memories,'mode',r.mode);
end $$;

-- A review's main and companion inputs are selected together. Never use a
-- previous cycle's end to move the lower bound before re-enrolment.
alter table private.review_input_snapshots
  add column permissions jsonb,
  add column previous_ids uuid[] not null default '{}';

create function private.review_grants(p_owner uuid) returns jsonb
language sql stable security definer set search_path='' as $$
  select coalesce(jsonb_object_agg(scope,jsonb_build_object('version',version,'since',processing_since)),'{}')
  from public.ai_permissions where owner_id=p_owner and enabled and auto_enabled;
$$;
create function private.review_snapshot_valid(j public.review_jobs,s private.review_input_snapshots)
returns boolean language sql stable security definer set search_path='' as $$
  select s.job_id=j.id and s.token=j.lease_token and j.status='running' and j.lease_until>clock_timestamp()
    and not exists(select from public.deletion_requests where user_id=j.owner_id)
    and s.permissions is not null and s.permissions ? j.scope
    and (s.permissions->j.scope->>'version')::integer=j.permission_version
    and private.review_grants(j.owner_id) @> s.permissions
    and s.processing_epoch=coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0)
    and private.memory_context_valid(s.memory_snapshot,j.owner_id)
    and not exists(select from jsonb_each_text(s.memberships) x where not exists(
      select from private.membership_epochs e join public.relationships r on r.id=e.relationship_id
      join public.relationship_members rm on rm.relationship_id=r.id
      where e.relationship_id=x.key::uuid and e.epoch=x.value::bigint and r.status='active' and rm.user_id=j.owner_id))
    and not exists(select from jsonb_array_elements(s.sources) x where not exists(
      select from private.source_revisions v where v.source_table=x->>'table' and v.source_id=(x->>'id')::uuid
      and v.owner_id=j.owner_id and v.revision=(x->>'revision')::bigint and not v.deleted))
    and not exists(select from unnest(s.previous_ids) p(id) where not exists(
      select from public.personal_reviews r where r.id=p.id and r.owner_id=j.owner_id
      and private.context_artifact_valid('personal_review',r.id)));
$$;
revoke all on function private.review_grants(uuid),private.review_snapshot_valid(public.review_jobs,private.review_input_snapshots)
  from public,anon,authenticated,service_role;

create or replace function public.review_job_context(jid uuid,token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
<<review_job_context>>
declare
  j public.review_jobs; permissions jsonb; inputs jsonb; refs jsonb; mem jsonb; prev jsonb;
  parents uuid[]; spaces uuid[]; epochs jsonb; n int; chars int; eligible boolean; since_at timestamptz;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id=jid for update;
  permissions:=private.review_grants(j.owner_id);
  if j.id is null or (permissions->j.scope->>'version')::int is distinct from j.permission_version
    or exists(select from public.deletion_requests where user_id=j.owner_id) then raise exception 'FORBIDDEN';end if;
  if j.lease_token is distinct from token or token is null or j.status<>'running' or j.lease_until<=clock_timestamp()
    then raise exception 'CONFLICT';end if;
  since_at:=greatest(j.period_start,(permissions->j.scope->>'since')::timestamptz);

  -- Freshness uses updated_at. An edit during a later grant cannot enrol
  -- a record authored before that grant. Both domains require current grants.
  with candidates as (
    select 'memo' scope,'personal_items' tbl,p.id,p.revision,p.updated_at,null::uuid rid,
      jsonb_build_object('kind',p.kind,'content',p.content,'due_at',p.due_at,
        'completed',p.completed_at is not null,'created_at',p.created_at) body
    from public.personal_items p where p.owner_id=j.owner_id and permissions ? 'memo'
      and p.updated_at>=greatest(since_at,(permissions->'memo'->>'since')::timestamptz) and p.updated_at<j.period_end
      and p.created_at>=coalesce((permissions->'memo'->>'since')::timestamptz,'-infinity')
    union all
    select 'emotion','private_notes',n.id,n.revision,n.updated_at,n.relationship_id,
      jsonb_build_object('mood',n.mood,'content',n.content,'space',n.relationship_id,'created_at',n.created_at)
    from public.private_notes n join public.relationships r on r.id=n.relationship_id and r.status='active'
    where n.owner_id=j.owner_id and permissions ? 'emotion'
      and n.updated_at>=greatest(since_at,(permissions->'emotion'->>'since')::timestamptz) and n.updated_at<j.period_end
      and n.created_at>=coalesce((permissions->'emotion'->>'since')::timestamptz,'-infinity')
      and exists(select from public.relationship_members rm where rm.relationship_id=r.id and rm.user_id=j.owner_id)
  ), ranked as (
    select c.*,row_number() over(partition by c.scope order by c.updated_at desc,c.id) pos,
      length(regexp_replace(coalesce(c.body->>'content',''),'\s+','','g')) size
    from candidates c join private.source_revisions s on s.source_table=c.tbl and s.source_id=c.id
      and s.owner_id=j.owner_id and s.revision=c.revision and not s.deleted
  )
  select coalesce(jsonb_agg(body order by updated_at,id) filter(where scope=j.scope),'[]'),
    coalesce(jsonb_agg(jsonb_build_object('table',tbl,'id',id,'revision',revision) order by updated_at desc,id),'[]'),
    coalesce(array_agg(distinct rid) filter(where rid is not null),'{}'),
    count(*) filter(where scope=j.scope and size>=2),
    coalesce(sum(size) filter(where scope=j.scope and size>=2),0)
  into inputs,refs,spaces,n,chars from ranked where scope=j.scope or pos<=25;

  -- Older letters without a complete input snapshot may still be displayed
  -- to their owner, but cannot silently re-enter a new model prompt.
  with history as (
    select r.* from public.personal_reviews r
    join private.review_input_snapshots old on old.job_id=r.job_id and old.permissions is not null
    where r.owner_id=j.owner_id and r.period_end<=since_at and review_job_context.permissions ? r.scope
      and review_job_context.permissions @> old.permissions
      and not exists(select from jsonb_each_text(old.memberships) x where not exists(
        select from private.membership_epochs e where e.relationship_id=x.key::uuid and e.epoch=x.value::bigint))
      and r.period_start>=coalesce((review_job_context.permissions->r.scope->>'since')::timestamptz,'-infinity')
      and private.context_artifact_valid('personal_review',r.id)
      and not exists(select from unnest(r.relationship_ids) rel(id) where not exists(
        select from public.relationships a join public.relationship_members b on b.relationship_id=a.id
        where a.id=rel.id and a.status='active' and b.user_id=j.owner_id))
    order by r.period_end desc,r.created_at desc,r.id desc limit 4
  )
  select coalesce(array_agg(id order by period_end desc,created_at desc,id desc),'{}'),
    (jsonb_agg(jsonb_build_object('title',title,'summary',summary,'advice',advice,'period_end',period_end)
         order by period_end desc,created_at desc,id desc) filter(where scope=j.scope))->0
  into parents,prev from history;
  spaces:=array(select unnest(spaces) union select unnest(relationship_ids) from public.personal_reviews where id=any(parents));
  select coalesce(jsonb_object_agg(relationship_id::text,epoch),'{}') into epochs
    from private.membership_epochs where relationship_id=any(spaces);
  if (select count(*) from jsonb_object_keys(epochs))<>cardinality(spaces) then raise exception 'STALE_CONTEXT';end if;
  if not exists(select from jsonb_array_elements(refs) x where x->>'table'<>
          case when j.scope='memo' then 'personal_items' else 'private_notes' end)
     and not exists(select from private.review_input_snapshots old join public.personal_reviews r on r.job_id=old.job_id
        where r.id=any(parents) and (old.permissions-j.scope)<>'{}'::jsonb) then
    permissions:=jsonb_build_object(j.scope,permissions->j.scope);
  end if;
  eligible:=n>=4 and chars>=60;
  if eligible then
    insert into private.ai_usage(user_id,calls,last_call) values(j.owner_id,0,now()-interval '1 minute') on conflict do nothing;
    update private.ai_usage set calls=calls+1,last_call=now()
      where user_id=j.owner_id and day=current_date and calls<30;
    if not found then raise exception 'RATE_LIMITED';end if;
  end if;
  mem:=private.capture_personal_memory(j.owner_id,null,j.scope||'_review',j.lease_until);
  insert into private.review_input_snapshots(job_id,token,sources,memberships,processing_epoch,previous_review,
      memory_snapshot,permissions,previous_ids)
    values(jid,token,refs,epochs,coalesce((select epoch from private.processing_epochs where user_id=j.owner_id),0),
      parents[1],(mem->>'snapshot_id')::uuid,permissions,parents)
  on conflict(job_id) do update set token=excluded.token,sources=excluded.sources,memberships=excluded.memberships,
    processing_epoch=excluded.processing_epoch,previous_review=excluded.previous_review,memory_snapshot=excluded.memory_snapshot,
    permissions=excluded.permissions,previous_ids=excluded.previous_ids;
  return jsonb_build_object('scope',j.scope,'period_start',since_at,'period_end',j.period_end,'records',inputs,
    'confirmed_memories',mem->'memories','relationship_ids',spaces,'previous_review',prev,
    'gate',jsonb_build_object('min_records',4,'min_chars',60,'valid_records',n,'valid_chars',chars,'eligible',eligible));
end $$;

-- Retire the superseded unbounded read path. Only the original private
-- finish helper (permission, lease, result constraints) is still needed.
drop function private.review_job_context_p0b(uuid,uuid);
drop function private.review_job_context_pre_p0(uuid,uuid);

create or replace function public.review_job_cross_domain_enrichment(p_job uuid,p_token uuid)
returns jsonb language plpgsql volatile security definer set search_path='' as $$
declare j public.review_jobs; s private.review_input_snapshots; companion text; records jsonb; previous jsonb;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id=p_job;
  select * into s from private.review_input_snapshots where job_id=p_job and token=p_token;
  if not found or private.review_snapshot_valid(j,s) is not true then raise exception 'STALE_CONTEXT';end if;
  companion:=case when j.scope='memo' then 'emotion' else 'memo' end;
  select coalesce(jsonb_agg(case when companion='memo' then jsonb_build_object('kind',p.kind,
        'content',left(p.content,240),'completed',p.completed_at is not null,'created_at',p.created_at)
      else jsonb_build_object('mood',n.mood,'content',left(n.content,240),'created_at',n.created_at) end order by ord),'[]')
  into records from jsonb_array_elements(s.sources) with ordinality q(x,ord)
    left join public.private_notes n on x->>'table'='private_notes' and n.id=(x->>'id')::uuid and n.owner_id=j.owner_id
    left join public.personal_items p on x->>'table'='personal_items' and p.id=(x->>'id')::uuid and p.owner_id=j.owner_id
    where (companion='memo' and p.id is not null) or (companion='emotion' and n.id is not null);
  select coalesce(jsonb_agg(jsonb_build_object('title',r.title,'summary',left(r.summary,320),'advice',r.advice,
    'scope',r.scope,'period_start',r.period_start,'period_end',r.period_end) order by q.ord),'[]')
    into previous from unnest(s.previous_ids) with ordinality q(id,ord) join public.personal_reviews r on r.id=q.id;
  return jsonb_build_object('companion_scope',companion,'companion_allowed',s.permissions ? companion,
    'companion_records',records,'previous_reviews',previous);
end $$;

create or replace function public.finish_review_job(jid uuid,token uuid,result jsonb,item_count integer,rids uuid[])
returns void language plpgsql security definer set search_path='' as $$
declare j public.review_jobs; s private.review_input_snapshots; mid uuid; spaces uuid[];
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id=jid;
  if j.id is null or (private.review_grants(j.owner_id)->j.scope->>'version')::int is distinct from j.permission_version
    then raise exception 'FORBIDDEN';end if;
  if j.status<>'running' or j.lease_token is distinct from token then raise exception 'CONFLICT';end if;
  select * into s from private.review_input_snapshots where job_id=jid and review_input_snapshots.token=$2;
  if not found or private.review_snapshot_valid(j,s) is not true then raise exception 'STALE_CONTEXT';end if;
  -- Use the captured relationship set, never a caller-supplied subset.
  spaces:=array(select jsonb_object_keys(s.memberships)::uuid);
  perform private.finish_review_job_pre_p0(jid,token,result,item_count,spaces);
  select id into mid from public.personal_reviews where job_id=jid;
  if mid is not null then
    perform private.record_context('personal_review',mid,j.owner_id,null,s.sources,s.previous_ids);
    perform private.attach_memory_context('personal_review',mid,s.memory_snapshot);
  end if;
end $$;

-- Permission changes must invalidate downstream letters even when only a
-- companion domain was used. The owner's historical result is not rewritten.
create function private.invalidate_companion_reviews() returns trigger
language plpgsql security definer set search_path='' as $$
declare mid uuid;
begin
  if tg_op='UPDATE' and new.enabled=old.enabled and new.auto_enabled=old.auto_enabled
      and new.version=old.version and new.processing_since is not distinct from old.processing_since then return null;end if;
  for mid in select r.id from public.personal_reviews r join private.review_input_snapshots s on s.job_id=r.job_id
    where r.owner_id=old.owner_id and s.permissions ? old.scope
  loop
    update private.context_artifacts set context_allowed=false where artifact_kind='personal_review' and artifact_id=mid;
    perform private.invalidate_context('artifact','personal_review',mid);
  end loop;
  return null;
end $$;
revoke all on function private.invalidate_companion_reviews() from public,anon,authenticated,service_role;
create trigger retire_review_grant after update or delete on public.ai_permissions
for each row execute function private.invalidate_companion_reviews();

-- A due signal and a claim use exactly the same scope, epoch, cooldown,
-- live revision, minimum evidence and two-day checks.
create function private.next_advice_candidate(p_limit integer,t timestamptz)
returns table(subject uuid,space_id uuid,recipient uuid,since_at timestamptz,window_at timestamptz,
  events bigint[],sources jsonb) language plpgsql stable security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;
  refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;
begin
  select * into cfg from private.advice_runtime;
  w:=((t at time zone 'Asia/Shanghai')::date+make_interval(hours=>cfg.window_hour)) at time zone 'Asia/Shanghai';
  if t<w or t>=w+make_interval(mins=>cfg.window_minutes) then return;end if;
 for c in select e.owner_id,e.relationship_id from private.advice_source_events e
   join public.private_notes n on n.id=e.source_id and n.revision=e.revision and n.owner_id=e.owner_id
     and n.relationship_id=e.relationship_id and n.created_at>=t-interval '14 days'
   where e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
   group by e.owner_id,e.relationship_id having count(*)>=3 and min((n.created_at at time zone 'Asia/Shanghai')::date)<max((n.created_at at time zone 'Asia/Shanghai')::date)
   order by min(e.id),e.owner_id,e.relationship_id loop
  uid:=c.owner_id;start_at:=private.advice_processing_since(uid,c.relationship_id);
  if not private.advice_subject_allowed(uid,c.relationship_id)
   or exists(select 1 from private.advice_input_snapshots s join private.advice_jobs old on old.id=s.id
     where s.owner_id=uid and s.relationship_id=c.relationship_id and s.window_start=w and old.status<>'failed')
   or exists(select 1 from private.advice_jobs where owner_id=uid and relationship_id=c.relationship_id and status='running' and lease_until>t)
   or exists(select 1 from public.relationship_advice where source_user_id=uid and relationship_id=c.relationship_id and created_at>t-make_interval(hours=>cfg.min_interval_hours))
   or exists(select 1 from private.advice_deliveries where owner_id=uid and relationship_id=c.relationship_id and delivered_at>t-make_interval(hours=>cfg.min_interval_hours))
   then continue;end if;
  select user_id into target from public.relationship_members where relationship_id=c.relationship_id and user_id<>uid;
  if exists(select 1 from private.advice_recipient_state where user_id=target and relationship_id=c.relationship_id and pause_until>t) then continue;end if;
  select jsonb_agg(jsonb_build_object('id',x.source_id,'revision',x.revision) order by x.id),array_agg(x.id order by x.id) into refs,ids from
   (select e.* from private.advice_source_events e join public.private_notes n on n.id=e.source_id and n.revision=e.revision
    where e.owner_id=uid and e.relationship_id=c.relationship_id and n.owner_id=uid and n.relationship_id=c.relationship_id and e.processed_at is null and e.event_type='upsert' and e.attempts<3 and e.retry_at<=t
     and n.created_at>=greatest(start_at,t-interval '14 days') order by e.id limit least(greatest(coalesce(p_limit,50),1),50)) x;
  if coalesce(array_length(ids,1),0)<3 or (select count(distinct (n.created_at at time zone 'Asia/Shanghai')::date) from private.advice_source_events e join public.private_notes n on n.id=e.source_id where e.id=any(ids))<2 then continue;end if;

  return query select uid,c.relationship_id,target,start_at,w,ids,refs;
  return;
 end loop;
end $$;
revoke all on function private.next_advice_candidate(integer,timestamptz) from public,anon,authenticated,service_role;

create or replace function public.claim_advice_job(p_limit integer default 50) returns jsonb language plpgsql security definer set search_path='' as $$
declare cfg private.advice_runtime;c record;uid uuid;target uuid;j private.advice_jobs;
 refs jsonb;ids bigint[];start_at timestamptz;w timestamptz;t timestamptz:=clock_timestamp();
begin
 perform private.lock_ai_state();select * into cfg from private.advice_runtime;
 t:=clock_timestamp();
 with expired as (
   update private.advice_jobs set status='failed' where status='running' and lease_until<=t
   and id in(select id from private.advice_input_snapshots) returning event_ids
 ) update private.advice_source_events set attempts=attempts+1,retry_at=t+interval '5 minutes'*(attempts+1)
 where processed_at is null and id in (select unnest(event_ids) from expired);
 select * into c from private.next_advice_candidate(p_limit,t);
 if not found then return null;end if;
 uid:=c.subject;target:=c.recipient;start_at:=c.since_at;w:=c.window_at;ids:=c.events;refs:=c.sources;
  -- Only release failed window reservations after fresh eligibility checks.
  delete from private.advice_input_snapshots s using private.advice_jobs old
    where s.id=old.id and s.owner_id=uid and s.relationship_id=c.space_id and s.window_start=w and old.status='failed';
  insert into private.advice_jobs(relationship_id,owner_id,target_id,setting_epoch,membership_epoch,source_epoch,target_epoch,sources,event_ids)
  values(c.space_id,uid,target,coalesce((select epoch from private.advice_setting_epochs where relationship_id=c.space_id and owner_id=uid),0),
   (select epoch from private.membership_epochs where relationship_id=c.space_id),coalesce((select epoch from private.processing_epochs where user_id=uid),0),coalesce((select epoch from private.processing_epochs where user_id=target),0),refs,ids) returning * into j;
  insert into private.advice_input_snapshots(id,owner_id,relationship_id,window_start,window_end,scope_since,recipient_epoch,policy_version,runtime_snapshot,policy_hash)
  values(j.id,uid,c.space_id,w,w+make_interval(mins=>cfg.window_minutes),start_at,
   coalesce((select epoch from private.advice_recipient_state where user_id=target and relationship_id=c.space_id),0),cfg.policy_version,to_jsonb(cfg),(select md5(templates::text) from private.advice_policies where version=cfg.policy_version));
  return jsonb_build_object('id',j.id,'token',j.token,'relationship_id',j.relationship_id);

end $$;

create index advice_pending_age on private.advice_source_events(created_at) where processed_at is null;
create or replace function public.worker_due() returns jsonb language sql stable security definer set search_path='' as $$
 select jsonb_build_object(
  'vectors',exists(select from private.vector_changes where available_at<=now()),
  'deletion',exists(select from public.deletion_requests where scheduled_at<=now()),
  'extract',exists(select from private.memory_outbox where event_type='upsert' and p3_kind='extract'
   and authorization_snapshot->>'scope_type'='shared' and ((status='pending' and attempts<3 and retry_at<=now()) or (status='running' and lease_until<=now()))),
  'recap',exists(select from public.ai_permissions where enabled and auto_enabled and next_run_at<=now())
   or exists(select from public.review_jobs where (status='pending' and retry_at<=now()) or (status='running' and lease_until<=now())),
  'advice_oldest_pending_seconds',(select greatest(0,extract(epoch from now()-created_at)::bigint)
    from private.advice_source_events where processed_at is null order by created_at limit 1),
  'advice',exists(select from private.advice_jobs j join private.advice_input_snapshots s on s.id=j.id
    where j.status='running' and j.lease_until<=now()) or exists(select from private.next_advice_candidate(50,now()))
 );
$$;

create or replace function public.advice_job_enrichment(
  p_job uuid,
  p_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
volatile
as $$
declare
  j private.advice_jobs;
  refs jsonb;
  sid uuid;
  shared_mems jsonb := '[]'::jsonb;
  recent_fb jsonb := '[]'::jsonb;
begin
  perform private.lock_ai_state();
  if private.advice_input_valid(p_job, p_token) is not true then
    raise exception 'STALE_CONTEXT';
  end if;
  select * into j from private.advice_jobs where id = p_job;

  select memory_snapshot into sid from private.advice_input_snapshots where id=p_job;
  if sid is null then raise exception 'STALE_CONTEXT';end if;
  select coalesce(jsonb_agg(left(m.mem_text,160) order by m.updated_at desc,m.id),'[]'),
    coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version)),'[]')
  into shared_mems,refs
  from (
    select private.shared_memory_text(mu.id) as mem_text, mu.updated_at,mu.id,mu.version
    from private.memory_units mu
    where mu.scope_type = 'shared'
      and mu.relationship_id = j.relationship_id
      and mu.confirmation_state = 'confirmed'
      and mu.lifecycle_state = 'active'
      and private.memory_unit_valid(mu.id) is true
    order by mu.updated_at desc,mu.id
    limit 6
  ) m
  where m.mem_text is not null and btrim(m.mem_text) <> '';

  -- The publish RPC already verifies and attaches this snapshot. Preserve
  -- earlier refs on repeated reads so a retry cannot drop a dependency.
  update private.memory_context_snapshots s set items=(
    select coalesce(jsonb_agg(distinct x),'[]') from jsonb_array_elements(s.items||refs) x
  ) where s.id=sid and s.owner_id=j.owner_id and s.relationship_id=j.relationship_id;
  if not found then raise exception 'STALE_CONTEXT';end if;

  select coalesce(
    jsonb_agg(
      jsonb_build_object('feedback', f.feedback, 'reason', f.reason)
      order by f.updated_at desc
    ),
    '[]'::jsonb
  )
  into recent_fb
  from (
    select af.feedback, af.reason, af.updated_at
    from public.advice_feedback af
    join public.relationship_advice ra on ra.id = af.advice_id
    where af.user_id = j.target_id
      and ra.relationship_id = j.relationship_id
      and af.updated_at >= now() - interval '30 days'
    order by af.updated_at desc
    limit 5
  ) f;

  return jsonb_build_object(
    'shared_memories', shared_mems,
    'recent_feedback', recent_fb
  );
end $$;

-- Retire non-retryable evidence without acknowledging merely paused
-- subscriptions, cooldowns or records waiting for a second day of activity.
alter function public.maintain_memory_batch() set schema private;
revoke all on function private.maintain_memory_batch() from public,anon,authenticated,service_role;
create function public.maintain_memory_batch() returns integer
language plpgsql security definer set search_path='' as $$
declare n integer;
begin
  n:=private.maintain_memory_batch();
  with stale as (
    select e.id from private.advice_source_events e
    where e.processed_at is null and (e.event_type='delete' or e.attempts>=3 or not exists(
      select from public.private_notes p where p.id=e.source_id and p.revision=e.revision
        and p.owner_id=e.owner_id and p.relationship_id=e.relationship_id and p.created_at>=now()-interval '14 days'))
    order by e.id limit 500 for update skip locked
  )
  update private.advice_source_events e set processed_at=clock_timestamp() from stale where e.id=stale.id;
  return n;
end $$;
revoke all on function public.maintain_memory_batch() from public,anon,authenticated;
grant execute on function public.maintain_memory_batch() to service_role;

-- Batch selection can precede its model call by several minutes. Validate
-- the cursor and every version just before dispatch as well as at commit.
alter table private.user_worker_state add column memory_retry_at timestamptz,
  add column memory_failures int not null default 0;

create function public.check_consolidation_batch(p_owner uuid,p_source_refs jsonb,
  p_existing_memory_refs jsonb,p_checkpoint jsonb,p_defer boolean default false)
returns boolean language plpgsql security definer set search_path='' as $$
declare prior private.user_worker_state;
begin
  perform private.lock_ai_state();
  select * into prior from private.user_worker_state where user_id=p_owner;
  if jsonb_typeof(p_checkpoint) is distinct from 'object'
     or prior.last_memory_source_at is distinct from (p_checkpoint->>'previous_at')::timestamptz
     or prior.last_memory_source_table is distinct from p_checkpoint->>'previous_table'
     or prior.last_memory_source_id is distinct from (p_checkpoint->>'previous_id')::uuid
     or exists(select from public.deletion_requests where user_id=p_owner)
     or prior.memory_retry_at>now()
     then return false;end if;
  if p_defer then
    -- No contents in retry state. A stale failure cannot delay a newer cursor.
    insert into private.user_worker_state as w(user_id,memory_failures,memory_retry_at)
      values(p_owner,1,now()+interval '5 minutes') on conflict(user_id) do update
      set memory_failures=least(w.memory_failures+1,7),
          memory_retry_at=now()+interval '5 minutes'*(1<<least(w.memory_failures,6));
    return true;
  end if;
  perform private.insert_cross_source_memory_candidates(p_owner,'[]',p_source_refs,p_existing_memory_refs);
  return true;
end $$;
revoke all on function public.check_consolidation_batch(uuid,jsonb,jsonb,jsonb,boolean) from public,anon,authenticated;
grant execute on function public.check_consolidation_batch(uuid,jsonb,jsonb,jsonb,boolean) to service_role;

create or replace function public.finish_cross_source_memory_batch(
  p_owner uuid, p_candidates jsonb, p_source_refs jsonb, p_existing_memory_refs jsonb, p_checkpoint jsonb
) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  old_state private.user_worker_state;
  last_source private.source_revisions;
  pending_through timestamptz;
  inserted_count integer;
begin
  perform private.lock_ai_state();
  select * into old_state from private.user_worker_state where user_id = p_owner;
  if jsonb_typeof(p_checkpoint) is distinct from 'object'
     or jsonb_typeof(p_checkpoint->'has_more') is distinct from 'boolean'
     or old_state.last_memory_source_at is distinct from (p_checkpoint->>'previous_at')::timestamptz
     or old_state.last_memory_source_table is distinct from p_checkpoint->>'previous_table'
     or old_state.last_memory_source_id is distinct from (p_checkpoint->>'previous_id')::uuid then
    raise exception 'STALE_CONTEXT';
  end if;

  inserted_count := private.insert_cross_source_memory_candidates(p_owner, p_candidates, p_source_refs, p_existing_memory_refs);
  select s.* into last_source
  from jsonb_to_recordset(p_source_refs) as ref("table" text, id uuid)
  join private.source_revisions s on s.source_table = ref."table" and s.source_id = ref.id
  order by s.origin_at desc, s.source_table desc, s.source_id desc limit 1;
  if not found or (old_state.last_memory_source_at is not null and not (
    last_source.origin_at > old_state.last_memory_source_at or (
      last_source.origin_at = old_state.last_memory_source_at and coalesce(
        (last_source.source_table, last_source.source_id) > (old_state.last_memory_source_table, old_state.last_memory_source_id), false
      )
    )
  )) then
    raise exception 'STALE_CONTEXT';
  end if;
  pending_through := (p_checkpoint->>'pending_through')::timestamptz;
  if (p_checkpoint->>'has_more')::boolean is distinct from (pending_through is not null)
     or pending_through < last_source.origin_at then
    raise exception 'STALE_CONTEXT';
  end if;
  insert into private.user_worker_state(user_id, last_memory_consolidated_at, last_memory_source_at,
    last_memory_source_table, last_memory_source_id, memory_consolidation_pending_through, updated_at)
  values (p_owner, now(), last_source.origin_at, last_source.source_table, last_source.source_id,
    pending_through, now())
  on conflict (user_id) do update set
    last_memory_consolidated_at = excluded.last_memory_consolidated_at,
    last_memory_source_at = excluded.last_memory_source_at,
    last_memory_source_table = excluded.last_memory_source_table,
    last_memory_source_id = excluded.last_memory_source_id,
    memory_consolidation_pending_through = excluded.memory_consolidation_pending_through,
    updated_at = excluded.updated_at,
    memory_retry_at = null, memory_failures=0;
  return inserted_count;
end $$;

-- Give each owner a turn before the next continuation of a large import.
create or replace function public.list_cross_source_candidates(
  p_hours integer default 72,
  p_limit integer default 15,
  p_min_items integer default 3,
  p_min_chars integer default 60,
  p_max_pending_candidates integer default 6
) returns jsonb
language sql stable security definer set search_path = '' as $$
  with eligible_users as (
    select c.owner_id as user_id, w.last_memory_consolidated_at,w.last_memory_source_at, w.last_memory_source_table,
           w.last_memory_source_id, w.memory_consolidation_pending_through,
           (w.last_memory_consolidated_at is null or w.last_memory_consolidated_at <= now() -
             make_interval(hours => least(greatest(coalesce(p_hours,72),1),720))) as cooldown_elapsed,
           case when w.memory_consolidation_pending_through is not null then w.last_memory_source_at
                else greatest(w.last_memory_source_at, now() - interval '14 days') end as source_after
    from private.memory_consents c
    left join private.user_worker_state w on w.user_id = c.owner_id
    where c.purpose = 'source_memory' and c.relationship_id is null and c.enabled
      and (w.memory_retry_at is null or w.memory_retry_at<=now())
      and not exists (select 1 from public.deletion_requests d where d.user_id = c.owner_id)
      and (w.memory_consolidation_pending_through is not null or w.last_memory_consolidated_at is null
           or w.last_memory_consolidated_at <= now() - make_interval(hours => least(greatest(coalesce(p_hours,72),1),720)))
      and (select count(*) from (select 1 from private.memory_units m
           where m.owner_id = c.owner_id and m.scope_type = 'personal'
             and m.confirmation_state = 'candidate' and m.lifecycle_state = 'active'
             and private.memory_unit_valid(m.id) limit least(greatest(coalesce(p_max_pending_candidates,6),1),50)) capped) < least(greatest(coalesce(p_max_pending_candidates,6),1),50)
  ), authorized_records as materialized (
    select u.user_id, s.source_table, s.source_id, s.origin_at, s.revision,
           a.authorization,
           length(btrim(coalesce(p.content,n.content,''))) as chars
    from eligible_users u
    join private.source_revisions s on s.owner_id = u.user_id and not s.deleted
    left join public.personal_items p on s.source_table = 'personal_items' and p.id = s.source_id
    left join public.private_notes n on s.source_table = 'private_notes' and n.id = s.source_id
    cross join lateral (select private.memory_source_authorization(s.source_table, s.source_id) as authorization) a
    where (p.id is not null or n.id is not null) and a.authorization is not null
      and (s.origin_at > u.source_after or (
        s.origin_at = u.source_after and s.origin_at = u.last_memory_source_at
        and (s.source_table, s.source_id) > (u.last_memory_source_table, u.last_memory_source_id)
      ))
  ), totals as (
    select r.user_id,count(*) item_count,sum(r.chars) char_count,max(r.origin_at) latest_at,
           bool_or(r.origin_at<=u.memory_consolidation_pending_through) continuation
    from authorized_records r join eligible_users u using(user_id) group by r.user_id
  ), activity as (
    select u.*,a.item_count,a.char_count,a.latest_at
    from eligible_users u join totals a using(user_id)
    where a.item_count > 0 and (a.continuation or (
      u.cooldown_elapsed and a.item_count >= least(greatest(coalesce(p_min_items,3),1),50)
      and a.char_count >= least(greatest(coalesce(p_min_chars,60),0),5000)
    ))
    order by u.last_memory_consolidated_at asc nulls first, a.latest_at, u.user_id
    limit least(greatest(coalesce(p_limit,15),1),50)
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'user_id', u.user_id,
    'new_item_count', u.item_count,
    'new_total_chars', u.char_count,
    'memos', batch.memos,
    'emotions', batch.emotions,
    'chat_messages', '[]'::jsonb,
    'source_refs', batch.refs,
    'checkpoint', jsonb_build_object(
      'previous_at', u.last_memory_source_at, 'previous_table', u.last_memory_source_table,
      'previous_id', u.last_memory_source_id, 'has_more', u.item_count > jsonb_array_length(batch.refs),
      'pending_through', case when u.item_count > jsonb_array_length(batch.refs) then u.latest_at end
    ),
    'existing_memories', existing.memories,
    'existing_memory_refs', existing.refs
  )), '[]'::jsonb)
  from activity u
  cross join lateral (
    select
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'personal_items'), '[]'::jsonb) as memos,
      coalesce(jsonb_agg(r.record order by r.origin_at, r.source_id)
        filter (where r.source_table = 'private_notes'), '[]'::jsonb) as emotions,
      jsonb_agg(jsonb_build_object('table', r.source_table, 'id', r.source_id,
        'revision', r.revision, 'authorization', r.authorization)
        order by r.origin_at, r.source_table, r.source_id) as refs
    from (
      select q.*,case when q.source_table='personal_items' then
        jsonb_build_object('id',p.id,'kind',p.kind,'content',p.content,'created_at',p.created_at,'revision',q.revision)
        else jsonb_build_object('id',n.id,'mood',n.mood,'content',n.content,'created_at',n.created_at,'revision',q.revision)
        end as record
      from (select * from authorized_records where user_id=u.user_id
        order by origin_at,source_table,source_id limit 15) q
      left join public.personal_items p on q.source_table='personal_items' and p.id=q.source_id
      left join public.private_notes n on q.source_table='private_notes' and n.id=q.source_id
    ) r
  ) batch
  cross join lateral (
    select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version, 'content', m.content,
             'type', m.memory_type, 'state', m.confirmation_state) order by m.updated_at desc, m.id), '[]'::jsonb) as memories,
           coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'version', m.version)
             order by m.updated_at desc, m.id), '[]'::jsonb) as refs
    from (
      select * from private.memory_units m where m.owner_id = u.user_id and m.scope_type = 'personal'
        and m.confirmation_state in ('confirmed','candidate') and m.lifecycle_state = 'active'
        and private.memory_unit_valid(m.id)
      order by updated_at desc, id limit 25
    ) m
  ) existing;
$$;

-- Questionnaire rows are represented by explicit preferences, never by
-- embeddings. The source link may be written after the memory itself.
create or replace function private.enqueue_vector_change() returns trigger language plpgsql security definer set search_path='' as $$
begin
 if new.lifecycle_state='active' and new.confirmation_state='confirmed'
    and not exists(select from private.memory_sources where memory_id=new.id and source_table='profile_entries') then
  insert into private.vector_changes(memory_id) values(new.id) on conflict(memory_id)
   do update set ticket=gen_random_uuid(),available_at=clock_timestamp();
 else delete from private.vector_changes where memory_id=new.id;
 end if;
 return null;
end $$;

create function private.prune_profile_ticket() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  delete from private.vector_changes where memory_id=new.memory_id;
  return null;
end $$;
revoke all on function private.prune_profile_ticket() from public,anon,authenticated,service_role;
create trigger profile_vector_exclusion after insert on private.memory_sources
  for each row when(new.source_table='profile_entries') execute function private.prune_profile_ticket();
delete from private.vector_changes v where exists(
  select from private.memory_sources where memory_id=v.memory_id and source_table='profile_entries');

notify pgrst,'reload schema';
commit;
