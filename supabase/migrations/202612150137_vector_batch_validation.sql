-- Deduplicate source and dependency validation for vector work only.
begin;
set local lock_timeout = '5s';

-- Resolve the effective grant once per party, independent of the number
-- of rows scanned in memory_consents. Preserve all of the policy checks.
do $consent$
declare
  ddl text := pg_get_functiondef('private.memory_source_authorization_p3_sources(text,uuid)'::regprocedure);
  lookup text := $src$private.effective_memory_consent(uid,required_purpose,case when required_purpose='source_memory' then null else s.relationship_id end)$src$;
  prior text := 'where id=' || lookup || ';';
  revised text := 'where id=(select ' || lookup || ');';
begin
  if strpos(ddl, prior) > 0 then
    execute replace(ddl, prior, revised);
  elsif strpos(ddl, revised) = 0 then
    raise exception 'Unexpected source authorization lookup';
  end if;
end $consent$;

-- Reuse validation work within this statement only. No state survives a
-- second call, even when it is made in the same transaction.
create or replace function private.valid_vector_roots(p_ids uuid[])
returns setof uuid language sql stable security invoker set search_path = '' as $$
  with recursive roots(id) as (
    select distinct id from unnest(p_ids) as r(id)
  ), walk(root, id, required_version) as (
    -- Only the seed has no required version. UNION bounds cycles, retaining
    -- conflicting input versions and the identity of every dependent root.
    select id, id, null::bigint from roots
    union
    select w.root, d.input_memory_id, d.input_version
    from walk w cross join lateral (
      select input_memory_id, input_version
      from private.memory_comparison_dependencies where memory_id = w.id
      offset 0
    ) d
  ), nodes as materialized (
    select m.*
    from (select distinct id from walk) keys cross join lateral (
      select id, version, authorization_snapshot, valid_until
      from private.memory_units
      where id = keys.id and lifecycle_state = 'active' and content is not null
        and (valid_until is null or valid_until > clock_timestamp())
      offset 0
    ) m
  ), evidence as materialized (
    select m.id, s.source_table, s.source_id, s.source_version,
           coalesce(s.source_authorization, m.authorization_snapshot) as expected
    from nodes m cross join lateral (
      select source_table, source_id, source_version, source_authorization
      from private.memory_sources where memory_id = m.id offset 0
    ) s
  ), checked as materialized (
    -- Same UUIDs in different tables are unrelated. Only the live source
    -- lookup is shared. The expected revision and grant belong to each edge.
    select k.source_table, k.source_id, v.revision,
           private.memory_source_authorization(k.source_table, k.source_id) as current_grant
    from (select distinct source_table, source_id from evidence) k cross join lateral (
      select revision from private.source_revisions
      where source_table = k.source_table and source_id = k.source_id and not deleted
      offset 0
    ) v
  ), authorized as materialized (
    select e.id from evidence e left join checked c using (source_table, source_id)
    group by e.id
    having bool_and(c.revision is not null and c.revision = e.source_version
                    and c.current_grant is not distinct from e.expected)
  ), good as materialized (
    select m.id, m.version, m.valid_until from nodes m join authorized a using(id)
  )
  select w.root from walk w left join good g on g.id = w.id
  group by w.root
  having bool_and(g.id is not null and (g.valid_until is null or g.valid_until > clock_timestamp())
    and (w.required_version is null or
         (w.id <> w.root and g.version = w.required_version)));
$$;
revoke all on function private.valid_vector_roots(uuid[]) from public, anon, authenticated, service_role;

-- Formatting is shared by two guarded callers. This invoker helper has
-- no client grants and takes the already checked row, never a bare ID.
create or replace function private.format_validated_shared_memory(m private.memory_units)
returns text language plpgsql stable security invoker set search_path='' as $$
declare s private.memory_sources; a public.lightweight_agreements; status text; card_kind text;
begin
 if m.memory_type<>'shared_fact' then return m.content;end if;
 select * into s from private.memory_sources where memory_id=m.id and source_id=(m.factual_basis->0->>'source_id')::uuid limit 1;
 if s.source_table='lightweight_agreements' then
  select * into a from public.lightweight_agreements where id=s.source_id;
  return '共同约定（'||case when a.sender_done and a.recipient_done then '双方已完成' when a.sender_done or a.recipient_done then '一方已完成' else '待完成' end||'）：'||a.title;
 elsif s.source_table='proposals' then return '已达成的协商：'||m.content;
 elsif s.source_table='relationship_wish_cards' then
  select c.status,c.kind into status,card_kind from public.relationship_wish_cards c where id=s.source_id;
  if card_kind='message' then return '心里话：'||m.content;end if;
  return '小邀请（'||case status when 'accepted' then '已接受' when 'revise' then '待调整' else '待回应' end||'）：'||m.content;
 end if;
 return m.content;
end $$;
revoke all on function private.format_validated_shared_memory(private.memory_units)
  from public, anon, authenticated, service_role;

create or replace function private.shared_memory_text(p_id uuid)
returns text language plpgsql stable security definer set search_path='' as $$
declare m private.memory_units;
begin
  select * into m from private.memory_units where id=p_id;
  if not found or private.memory_unit_valid(p_id) is not true then return null; end if;
  return private.format_validated_shared_memory(m);
end $$;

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
 ), eligible as materialized (
  select m.* from candidates m where
    m.confirmation_state='confirmed' and m.lifecycle_state='active'
    and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
    and not exists(select from public.deletion_requests d where d.user_id=m.owner_id)
 ), valid as materialized (
  select m.* from eligible m
  join private.valid_vector_roots(array(select id from eligible)) ok(id) on ok.id=m.id
 )
 select coalesce(jsonb_agg(jsonb_build_object('id',v.memory_id,'ticket',v.ticket,'version',m.version,
  'owner_id',m.owner_id,'relationship_id',m.relationship_id,'scope_type',m.scope_type,
  'memory_type',m.memory_type,'updated_at',m.updated_at,
  'content',case when m.scope_type='shared' then private.format_validated_shared_memory(m::private.memory_units) else m.content end)), '[]')
 into result from taken v left join valid m on m.id=v.memory_id;
 return result;
end $$;

create or replace function public.verify_confirmed_memory_versions(p_items jsonb) returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
declare valid_ids jsonb;
begin
  perform pg_catalog.pg_advisory_xact_lock_shared(1429627981,0);
  with candidates as materialized (
    select distinct m.id
    from jsonb_to_recordset(coalesce(p_items, '[]'::jsonb)) as req(id uuid, version bigint)
    join private.memory_units m on m.id = req.id and (req.version is null or m.version = req.version)
    where m.confirmation_state = 'confirmed' and m.lifecycle_state = 'active'
      and not exists (select 1 from private.memory_sources s where s.memory_id = m.id and s.source_table = 'profile_entries')
      and not exists (select 1 from public.deletion_requests d where d.user_id = m.owner_id)
  )
  select coalesce(jsonb_agg(v.id::text order by v.id::text), '[]'::jsonb) into valid_ids
  from private.valid_vector_roots(array(select id from candidates)) v(id);
  return valid_ids;
end $$;

notify pgrst, 'reload schema';
commit;
