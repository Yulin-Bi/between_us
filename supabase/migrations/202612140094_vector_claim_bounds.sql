-- Bound expensive consent/source validation by the lease batch, including
-- after a bulk import when planner statistics may still describe an empty DB.
begin;
set local lock_timeout='3s';
create or replace function public.claim_vector_changes(p_user uuid default null,p_limit int default 32) returns jsonb
language plpgsql security definer set search_path='' as $$
declare result jsonb; cutoff timestamptz:=clock_timestamp();
begin
 with due as (
  select v.memory_id from private.vector_changes v
  where v.available_at<=cutoff and (p_user is null or exists(
   select from private.memory_units m where m.id=v.memory_id and (
    (m.owner_id=p_user and m.scope_type='personal') or
    (m.scope_type='shared' and exists(
     select from public.relationship_members rm join public.relationships r on r.id=rm.relationship_id
     where rm.user_id=p_user and rm.relationship_id=m.relationship_id and r.status='active')))
   offset 0))
  order by v.available_at,v.memory_id limit greatest(1,least(p_limit,64)) for update of v skip locked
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
