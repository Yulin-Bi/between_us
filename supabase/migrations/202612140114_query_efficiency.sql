-- 114. Reuse the personal portrait index without moving limits ahead of authorization.
begin;
set local lock_timeout='3s';

-- Cover due dates in the month view, including completed items. Existing
-- (owner_id, kind, completed_at, due_at) cannot bound the month on its own.
create index if not exists personal_items_owner_due_month
  on public.personal_items(owner_id, due_at)
  where due_at is not null;

-- Both the on-demand recall endpoint and the immutable chat snapshot use
-- the same authorization projection. Bound each domain before exact ranking.
create or replace function public.chat_recall_ledger(p_owner uuid,p_relationship uuid) returns jsonb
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
    -- Keep expensive checks on the current index candidate. OFFSET 0
    -- prevents flattening them into a scan followed by a full sort.
    -- Limit only the authorized result, including when newer rows expired.
    (select m.id,'inferred' from private.memory_units m
      cross join lateral (
        select 1 where private.memory_unit_valid(m.id)
          and private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat')
        offset 0
      ) authorized
      where m.owner_id=p_owner and m.scope_type='personal'
      and m.content is not null and m.confirmation_state='confirmed' and m.lifecycle_state='active'
      and not exists(select from private.memory_sources where memory_id=m.id and source_table='profile_entries')
      and exists(select from private.memory_consents where owner_id=p_owner and relationship_id is null
        and purpose='source_memory' and enabled)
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
    from (select m.id,m.version,m.content from private.memory_units m
      cross join lateral (
        select 1 where private.memory_unit_valid(m.id)
          and private.portrait_in_scope(m.id,p_owner,null,p_scene)
        offset 0
      ) authorized
      where m.owner_id=p_owner and m.scope_type='personal'
      and m.content is not null and m.confirmation_state='confirmed' and m.lifecycle_state='active'
      and not exists(select from private.memory_sources where memory_id=m.id and source_table='profile_entries')
      and exists(select from private.memory_consents where owner_id=p_owner and purpose='source_memory' and enabled)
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

 -- Keep authorization checks ahead of the content lookup. Materialize each
 -- extraction once before testing and projecting its content and timestamp.
 with records as materialized (
   select s.source_table, s.source_id, v.origin_at,
          private.extraction_record(s.source_table, s.source_id) as record
   from private.memory_sources s
   join private.source_revisions v on v.source_table = s.source_table and v.source_id = s.source_id
     and v.revision = s.source_version and not v.deleted
   where s.memory_id = p_id
     and private.memory_source_authorization(s.source_table, s.source_id) = coalesce(s.source_authorization, m.authorization_snapshot)
     and ((m.scope_type = 'personal' and s.source_table in ('personal_items','private_notes') and v.owner_id = uid)
       or (m.scope_type = 'shared' and s.source_table in ('relationship_wish_cards','lightweight_agreements','proposals')
         and v.relationship_id = m.relationship_id))
 )
 select coalesce(jsonb_agg(jsonb_build_object(
   'table', r.source_table, 'id', r.source_id,
   'content', r.record ->> 'content', 'created_at', r.record ->> 'at'
 ) order by r.origin_at, r.source_id), '[]'::jsonb) into result
 from records r
 where r.record ->> 'content' is not null;
 return result;
end $$;

create or replace function public.shared_memory_overview() returns jsonb
language sql security definer set search_path='' stable as $$
  -- Materialize after membership filtering. Referencing a simple LATERAL
  -- alias four times can run the whole state function four times per space.
  with states as materialized (
    select r.id, r.created_at, public.shared_memory_state(r.id) as data
    from public.relationships r
    join public.relationship_members me on me.relationship_id = r.id and me.user_id = auth.uid()
    where r.status = 'active'
  )
  select coalesce(jsonb_agg(
    (s.data - 'items') || jsonb_build_object(
      'relationship_id', s.id,
      'pattern_count', jsonb_array_length(s.data -> 'items'),
      'pending_count', counts.pending_count,
      'updated_at', counts.updated_at
    ) order by s.created_at, s.id
  ), '[]'::jsonb)
  from states s
  cross join lateral (
    select count(*) filter (where m ->> 'confirmation_state' <> 'confirmed') as pending_count,
           max(m ->> 'updated_at') as updated_at
    from jsonb_array_elements(s.data -> 'items') m
  ) counts;
$$;

-- Route an existing ticket by personal owner or shared space. This is only
-- a lookup key: claim checks the original row and live membership below.
-- Backfill in place to preserve outstanding ticket IDs and lease deadlines.
alter table private.vector_changes add column route_id uuid;
update private.vector_changes v set route_id=coalesce(m.owner_id,m.relationship_id)
from private.memory_units m where m.id=v.memory_id;
alter table private.vector_changes alter column route_id set not null;
create index vector_changes_route_ready on private.vector_changes(route_id,available_at,memory_id);

-- The normal enqueue path knows the owner already. Reconciliation in
-- recheck_vector_window inserts by memory_id alone and needs the same route.
create function private.fill_vector_route() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  select coalesce(m.owner_id,m.relationship_id) into strict new.route_id
  from private.memory_units m where m.id=new.memory_id;
  return new;
end $$;
revoke all on function private.fill_vector_route() from public,anon,authenticated,service_role;
create trigger fill_vector_route before insert on private.vector_changes
  for each row when (new.route_id is null) execute function private.fill_vector_route();

create or replace function private.enqueue_vector_change() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 if new.lifecycle_state='active' and new.confirmation_state='confirmed'
    and not exists(select from private.memory_sources where memory_id=new.id and source_table='profile_entries') then
  insert into private.vector_changes(memory_id,route_id) values(new.id,coalesce(new.owner_id,new.relationship_id))
  on conflict(memory_id) do update
   set ticket=gen_random_uuid(),available_at=clock_timestamp(),route_id=excluded.route_id;
 else delete from private.vector_changes where memory_id=new.id;
 end if;
 return null;
end $$;
drop trigger enqueue_vector on private.memory_units;
create trigger enqueue_vector after insert or update of version,confirmation_state,lifecycle_state,content,valid_until,
  scope_type,owner_id,relationship_id on private.memory_units for each row execute function private.enqueue_vector_change();

-- Keep the global FIFO and the scoped index scan on separate plans.
-- Pass concrete routes to the scoped scan. An array subquery inside the
-- scan can still make the planner walk the global queue in time order.
create or replace function public.claim_vector_changes(p_user uuid default null,p_limit int default 32) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb; cutoff timestamptz:=clock_timestamp(); routes uuid[];
begin
 if p_user is not null then
  routes:=array(select p_user union all
   select rm.relationship_id from public.relationship_members rm
   join public.relationships r on r.id=rm.relationship_id
   where rm.user_id=p_user and r.status='active');
 end if;
 with global_due as (
  select v.memory_id from private.vector_changes v
  where p_user is null and v.available_at<=cutoff
  order by v.available_at,v.memory_id limit greatest(1,least(p_limit,64)) for update of v skip locked
 ), scoped_due as (
  select v.memory_id from private.vector_changes v
  where p_user is not null and v.available_at<=cutoff
   and v.route_id=any(routes)
   and exists(
    select from private.memory_units m where m.id=v.memory_id and (
     (m.scope_type='personal' and m.owner_id=p_user) or
     (m.scope_type='shared' and exists(
       select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
       where rm.user_id=p_user and rm.relationship_id=m.relationship_id and r.status='active')))
    offset 0)
  order by v.available_at,v.memory_id limit greatest(1,least(p_limit,64)) for update of v skip locked
 ), due as (
  select memory_id from global_due union all select memory_id from scoped_due
 ), taken as (
  update private.vector_changes v set available_at=clock_timestamp()+interval '5 minutes',ticket=gen_random_uuid()
  from due where v.memory_id=due.memory_id returning v.memory_id,v.ticket
 ), candidates as materialized (
  select m.* from taken v cross join lateral (
   select * from private.memory_units u where u.id=v.memory_id offset 0
  ) m
 ), valid as materialized (
  select m.* from candidates m where
    m.confirmation_state='confirmed' and m.lifecycle_state='active' and private.memory_unit_valid(m.id)
    and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
    and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
 )
 select coalesce(jsonb_agg(jsonb_build_object('id',v.memory_id,'ticket',v.ticket,'version',m.version,
  'owner_id',m.owner_id,'relationship_id',m.relationship_id,'scope_type',m.scope_type,
  'memory_type',m.memory_type,'updated_at',m.updated_at,
  'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)), '[]')
 into result from taken v left join valid m on m.id=v.memory_id;
 return result;
end $$;
revoke all on function public.claim_vector_changes(uuid,int) from public,anon,authenticated;
grant execute on function public.claim_vector_changes(uuid,int) to service_role;
commit;
