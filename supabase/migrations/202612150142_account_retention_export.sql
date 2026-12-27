-- 142. Reduce deletion work under the AI fence and page authorized exports.

begin;
set local lock_timeout='4s';

-- Skip active chat nodes on both passes of prune_deleted_chat_context.
create index if not exists chat_disabled_nodes on private.context_artifacts (artifact_id)
 where artifact_kind='agent_message' and not context_allowed;
-- Retention checks only touch old ranges. BRIN summaries avoid a full-sized
-- secondary B-tree per event log. Rows are rechecked under the existing lock.
create index if not exists memory_audit_retention on private.memory_audit using brin(created_at) with (pages_per_range=32);
create index if not exists advice_job_retention on private.advice_jobs using brin(created_at) with (pages_per_range=32);
create index if not exists advice_event_retention on private.advice_source_events using brin(processed_at) with (pages_per_range=32);
create index if not exists memory_outbox_retention on private.memory_outbox using brin(created_at) with (pages_per_range=32);

CREATE OR REPLACE FUNCTION private.prune_deleted_chat_context(p_limit integer)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare n int; batch_size int:=greatest(1,least(coalesce(p_limit,100),500));
begin
  perform private.lock_ai_state();
  with recursive leaves as materialized (
    select c.artifact_id as id
    from private.context_artifacts c
    where c.artifact_kind='agent_message' and not c.context_allowed
      and not exists(select from public.agent_messages m where m.id=c.artifact_id)
      and not exists(select from private.context_dependencies d where d.dependency_kind='artifact'
        and d.dependency_table='agent_message' and d.dependency_id=c.artifact_id)
      and not exists(select from private.chat_input_snapshots s where s.owner_id=c.owner_id
        and s.expires_at>now() and c.artifact_id=any(s.history_ids))
    limit batch_size
  ), walk(id) as (
    select id from leaves
    union
    select c.artifact_id
    from walk w
    cross join lateral (
      select d.dependency_id from private.context_dependencies d
       where d.artifact_kind='agent_message' and d.artifact_id=w.id
         and d.dependency_kind='artifact' and d.dependency_table='agent_message' offset 0
    ) d
    cross join lateral (
      select a.artifact_id,a.owner_id from private.context_artifacts a
       where a.artifact_kind='agent_message' and a.artifact_id=d.dependency_id
         and not a.context_allowed offset 0
    ) c
    where not exists(select from public.agent_messages m where m.id=c.artifact_id offset 0)
      and not exists(select from private.chat_input_snapshots s where s.owner_id=c.owner_id
        and s.expires_at>now() and c.artifact_id=any(s.history_ids) offset 0)
  ), candidates as materialized (
    -- Read at most one page from the walk; no sort or join before LIMIT.
    (select id from walk limit batch_size)
    union all
    -- A standalone closed cycle has no leaves. Keep the original bounded scan.
    (select c.artifact_id from private.context_artifacts c
     where not exists (select from leaves)
       and c.artifact_kind='agent_message' and not c.context_allowed
       and not exists (select from public.agent_messages m where m.id=c.artifact_id)
       and not exists (select from private.chat_input_snapshots s
         where s.expires_at>now() and s.owner_id=c.owner_id and c.artifact_id=any(s.history_ids))
     order by c.artifact_id limit batch_size)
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
  return n;
end $function$;

-- One bounded transaction per follow-up. Full retention and advisory
-- locking checks stay in the same private function as the hourly sweep.
create or replace function public.prune_chat_backlog()
returns integer language sql security definer set search_path='' as $$
 select private.prune_deleted_chat_context(100)
$$;
revoke all on function public.prune_chat_backlog() from public,anon,authenticated;
grant execute on function public.prune_chat_backlog() to service_role;

CREATE OR REPLACE FUNCTION private.memory_source_changed()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  mid uuid;
  personal_change boolean;
begin
  -- Keep the original first-write shortcut (124) and no-op check (041).
  if tg_op='INSERT' and new.source_table in ('personal_items','private_notes')
     and new.revision=1 and not new.deleted
     and not exists(select from private.memory_sources where source_table=new.source_table and source_id=new.source_id)
     and not exists(select from private.context_dependencies where dependency_kind='source'
                    and dependency_table=new.source_table and dependency_id=new.source_id)
  then return null; end if;
  if tg_op='UPDATE' and new.revision=old.revision and new.deleted=old.deleted and new.forget_epoch=old.forget_epoch
  then return null; end if;

  -- A deleted private row cannot enqueue shared extraction. Its direct edges,
  -- dependent memories, legacy blocks and portrait tickets are still handled.
  personal_change := (new.deleted and new.source_table in ('personal_items','private_notes'))
    or (tg_op='UPDATE' and new.source_table='personal_items'
    and not old.deleted and not new.deleted and new.revision<>old.revision and new.forget_epoch=old.forget_epoch);

  -- Derived memories have their own edges and always need invalidation.
  for mid in select memory_id from private.memory_sources
      where source_table=new.source_table and source_id=new.source_id loop
    perform private.invalidate_memory(mid);
  end loop;
  -- Match the anchor of invalidate_context. Without a direct edge, the
  -- recursive walk cannot reach any descendants. The gate excludes new edges.
  if not personal_change or exists(select from private.context_dependencies
      where dependency_kind='source' and dependency_table=new.source_table and dependency_id=new.source_id) then
    perform private.invalidate_context('source',new.source_table,new.source_id);
  end if;
  if tg_op='UPDATE' then
    insert into private.legacy_context_blocks values(new.owner_id,'personal_chat') on conflict do nothing;
    insert into private.legacy_context_blocks values(new.owner_id,case when new.source_table='private_notes'
      then 'emotion_review' else 'memo_review' end) on conflict do nothing;
  end if;

  -- Since 078 the outbox only extracts shared facts. A private source
  -- cannot qualify. Its portrait ticket is maintained by a separate trigger
  -- (113), including the consent, suppression and source revision checks.
  if not personal_change then
    perform private.enqueue_memory_source(new.source_table,new.source_id);
  end if;
  return null;
end $function$;

CREATE OR REPLACE FUNCTION private.portrait_source_changed()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
begin
  if tg_op='INSERT' or new.revision<>old.revision or new.deleted<>old.deleted or new.forget_epoch<>old.forget_epoch then
    if new.deleted and new.source_table in ('personal_items','private_notes') then
      -- queue_portrait_source would fail its not-deleted check and remove this ticket.
      delete from private.portrait_changes where source_table=new.source_table and source_id=new.source_id;
    else
      perform private.queue_portrait_source(new.source_table,new.source_id);
    end if;
  end if;
  return null;
end $function$;

CREATE OR REPLACE FUNCTION private.execute_account_deletion_086(p_user uuid)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_req public.deletion_requests;
begin
  perform private.lock_ai_state();

  select * into v_req
  from public.deletion_requests
  where user_id = p_user
  for update;

  if not found or (v_req.status <> 'executing' and v_req.scheduled_at > now()) then
    raise exception 'DELETION_NOT_DUE';
  end if;

  update public.deletion_requests
  set status = 'executing'
  where user_id = p_user;

  -- Drop this owner's recovery records once before SET NULL cascades.
  delete from private.chat_requests where owner_id=p_user;

  delete from public.plaza_reports where reporter_id = p_user;
  delete from public.plaza_user_state where user_id = p_user;
  delete from public.plaza_hidden_posts where user_id = p_user;
  delete from public.plaza_post_likes where user_id = p_user;
  delete from public.plaza_comments where author_id = p_user;
  delete from public.plaza_posts where author_id = p_user;
  delete from public.drift_bottles where sender_id = p_user;
  update public.drift_bottles
  set status = 'floating',
      picker_id = null,
      picker_alias = null,
      picked_at = null,
      deadline_at = null
  where picker_id = p_user and status = 'pending';
  update public.drift_bottles
  set picker_id = null
  where picker_id = p_user and status <> 'pending';
  delete from public.drift_user_state where user_id = p_user;

  delete from private.ace_advice_playbooks
  where relationship_id in (
    select id from public.relationships where created_by = p_user and is_companion = true
  );

  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    execute 'delete from private.openjiuwen_memory_vectors
             where user_id = $1
                or scope_id = $2
                or scope_id in (
                  select ''shared:'' || id::text
                  from public.relationships
                  where created_by = $3 and is_companion = true
                )'
      using p_user::text, 'personal:' || p_user::text, p_user;
  end if;

  delete from private.user_worker_state where user_id = p_user;
  delete from public.relationships where created_by = p_user and is_companion = true;
  perform private.execute_account_deletion_before_solo(p_user);
end;
$function$;

CREATE OR REPLACE FUNCTION public.delete_all_chat_threads(p_relationship uuid)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  removed integer;
begin
  perform private.lock_ai_state();
  if not exists (
    select 1
    from public.relationship_members rm
    where rm.user_id = auth.uid()
      and rm.relationship_id = p_relationship
  ) then
    raise exception 'FORBIDDEN';
  end if;
  -- A pending first turn has no thread row to cascade through.
  update private.chat_requests
    set status='cancelled',token=null,error_code='STALE_CONTEXT'
    where owner_id=auth.uid() and relationship_id=p_relationship and status='running';
  -- Keep idempotency keys while detaching the result columns in one update.
  update private.chat_requests
    set result_thread=null,result_user=null,result_assistant=null
    where owner_id=auth.uid() and relationship_id=p_relationship and result_thread is not null;
  delete from public.agent_threads
  where relationship_id = p_relationship
    and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed;
end;
$function$;

CREATE OR REPLACE FUNCTION public.delete_chat_thread(p_relationship uuid, p_thread uuid)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  removed integer;
begin
  perform private.lock_ai_state();
  if not exists (
    select 1
    from public.relationship_members rm
    where rm.user_id = auth.uid()
      and rm.relationship_id = p_relationship
  ) then
    raise exception 'FORBIDDEN';
  end if;
  -- Detach all result columns together while preserving the request key.
  update private.chat_requests
    set result_thread=null,result_user=null,result_assistant=null
    where owner_id=auth.uid() and relationship_id=p_relationship and result_thread=p_thread;
  delete from public.agent_threads
  where id = p_thread
    and relationship_id = p_relationship
    and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed > 0;
end;
$function$;

CREATE OR REPLACE FUNCTION private.erase_private_data()
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
begin
 perform private.lock_ai_state();
 -- Erasing personal data will delete every thread owned by this caller.
 -- Keep request tombstones and the processing epoch fence.
 update private.chat_requests set result_thread=null,result_user=null,result_assistant=null
 where owner_id=auth.uid() and result_thread is not null;
 perform private.erase_private_data_p0b();
 delete from private.profile_entries where owner_id=auth.uid();
 update private.preference_state set onboarding_status='skipped',version=version+1 where owner_id=auth.uid();
end $function$;

create index if not exists memory_export_cursor on private.memory_units(owner_id,id)
where lifecycle_state='active' and content is not null;

-- Export only the initiating user's currently authorized records. The cursor
-- is an immutable ID, so a correction cannot duplicate or skip another row.
-- A short page can have a successor. Only a null next cursor signals EOF.
create or replace function public.export_personal_memory_page(p_after uuid default null)
returns jsonb language plpgsql stable security definer set search_path='' set plan_cache_mode=force_custom_plan as $$
declare
  uid uuid := auth.uid();
  cursor_id uuid := p_after;
  ids uuid[];
  memories jsonb;
  result jsonb := '{}';
  successor uuid;
begin
  if uid is null then raise exception 'FORBIDDEN'; end if;
  if p_after is null then
    result := jsonb_build_object('state', public.personal_memory_state(true,false) - 'portrait_count');
  end if;
  loop
    ids := array(
      select m.id from private.memory_units m
      where m.owner_id=uid and m.lifecycle_state='active' and m.content is not null
        and (m.valid_until is null or m.valid_until > clock_timestamp())
        and (cursor_id is null or m.id>cursor_id)
      order by m.id limit 500
    );
    if cardinality(ids)=0 then memories:='[]';exit;end if;
    -- Use the same bounded graph validation as portrait counting, including
    -- comparison dependencies, profile inputs, source versions and expiry.
    with batches as (
      select array_agg(id) as roots from unnest(ids) with ordinality x(id,pos)
      group by (pos-1)/64
    ), valid as materialized (
      select r.id from batches b cross join lateral private.valid_vector_roots(b.roots) r(id)
    )
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', m.id,
          'content', m.content,
          'type', m.memory_type,
          'version', m.version,
          'relationship_id', m.relationship_id,
          'confirmation_state', m.confirmation_state,
          'lifecycle_state', m.lifecycle_state,
          'updated_at', m.updated_at,
          'source_kind', case when src.has_profile then 'user_confirmed' else 'inferred' end,
          'source_refs', coalesce(src.refs, '[]'::jsonb),
          'factual_basis', m.factual_basis,
          'context_tag', m.context_tag,
          'confidence', m.confidence,
          'valid_until', m.valid_until,
          'operation', m.operation,
          'related_memory', m.related_memory,
          'related_memory_version', m.related_memory_version
        )
        order by m.id
      ),
      '[]'::jsonb
    )
      into memories
      from valid v join private.memory_units m on m.id=v.id
      left join lateral (
        select
          coalesce(bool_or(s.source_table = 'profile_entries'), false) as has_profile,
          coalesce(
            jsonb_agg(
              jsonb_build_object(
                'table', s.source_table,
                'id', s.source_id,
                'version', s.source_version
              )
            ),
            '[]'::jsonb
          ) as refs
          from private.memory_sources s
         where s.memory_id = m.id
      ) src on true
     where m.owner_id = uid
       and m.lifecycle_state = 'active'
       and m.content is not null
       and (m.valid_until is null or m.valid_until>clock_timestamp());
    if cardinality(ids)<500 then exit;end if;
    if jsonb_array_length(memories)>0 then
      successor := (memories->-1->>'id')::uuid;
      exit;
    end if;
    -- Do not expose an unauthorized record's ID to the caller.
    cursor_id := ids[500];
  end loop;
  return result || jsonb_build_object('memories',memories,'next',successor);
end $$;
revoke all on function public.export_personal_memory_page(uuid) from public,anon,service_role;
grant execute on function public.export_personal_memory_page(uuid) to authenticated;

notify pgrst, 'reload schema';
commit;
