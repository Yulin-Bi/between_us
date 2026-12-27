-- Private editor only. Never join another member's text, consent or history.
-- The Agent reads this projection before AND after inference. No durable ticket.
begin;
set local lock_timeout='5s';
create or replace function public.negotiation_alignment_input(
  p_negotiation_id uuid,p_version integer,p_revision uuid,p_context boolean
) returns jsonb language plpgsql stable security definer set search_path='' as $$
declare
  u uuid:=auth.uid();
  n public.negotiations;
  c public.negotiation_contributions;
  start_at timestamptz := statement_timestamp()-interval '7 days';
  info jsonb;
  items jsonb:='[]';
begin
  select * into n from public.negotiations where id=p_negotiation_id;
  if not found or u is null or not private.is_member(n.relationship_id)
    or not exists(select from public.relationships r where r.id=n.relationship_id and r.status='active' and not r.is_companion)
    or (select count(*) from public.relationship_members m where m.relationship_id=n.relationship_id)<>2
    or exists(select from public.relationship_members m join public.deletion_requests d on d.user_id=m.user_id
              where m.relationship_id=n.relationship_id) then raise exception 'FORBIDDEN'; end if;
  select * into c from public.negotiation_contributions where negotiation_id=n.id and user_id=u;
  if n.status<>'COLLECTING' or n.current_version is distinct from p_version
    or n.expires_at<=clock_timestamp() or c.brief_revision is distinct from p_revision
    or (c.consent_version=p_version and c.approved_at is not null and c.revoked_at is null)
    then raise exception 'CONFLICT'; end if;
  info:=jsonb_build_object('topic',n.topic,'membership',
    (select epoch from private.membership_epochs where relationship_id=n.relationship_id));
  if p_context is not true then return info||jsonb_build_object('items',items); end if;

  -- Bound the candidate set before evaluating dependencies and consent. The
  -- snapshot metadata is compared by the Agent and never sent to the model.
  with portraits as materialized (
    select m.id,m.content,m.version,m.updated_at from private.memory_units m
    where m.owner_id=u and m.scope_type='personal' and (m.relationship_id is null or m.relationship_id=n.relationship_id)
      and m.confirmation_state='confirmed' and m.lifecycle_state='active' and m.content is not null
    order by m.updated_at desc,m.id limit 12
  ), valid as (
    select 'profile' kind, id,version,updated_at as ts,left(content,160) as body
    from portraits m where private.memory_unit_valid(m.id) and private.portrait_in_scope(m.id,u,n.relationship_id,'personal_chat')
      and exists(select from private.memory_sources s where s.memory_id=m.id)
    order by m.updated_at desc,m.id limit 4
  ), moods as materialized (
    select id,created_at,mood from public.private_notes
    where owner_id=u and relationship_id=n.relationship_id and created_at between start_at and statement_timestamp()
      and mood is not null order by created_at desc,id limit 12
  ), recent_moods as (
    select 'mood' kind, m.id,s.revision,m.created_at,m.mood::text
    from moods m join private.source_revisions s on s.source_table='private_notes' and s.source_id=m.id
    where s.owner_id=u and s.relationship_id=n.relationship_id and not s.deleted
      and private.memory_source_authorization('private_notes',m.id) is not null
    order by m.created_at desc,m.id limit 4
  ), life as materialized (
    select id,created_at,content from public.personal_items
    where owner_id=u and created_at between start_at and statement_timestamp()
      and (kind='memo' or completed_at is null)
    order by created_at desc,id limit 12
  ), recent_life as (
    select 'life' kind,m.id,s.revision,m.created_at,left(m.content,140)
    from life m join private.source_revisions s on s.source_table='personal_items' and s.source_id=m.id
    where s.owner_id=u and s.relationship_id is null and not s.deleted
      and private.memory_source_authorization('personal_items',m.id) is not null
    order by m.created_at desc,m.id limit 4
  )
  select coalesce(jsonb_agg(jsonb_build_object('kind',kind,'text',body,'id',id,'version',version)
    order by kind,ts desc,id),'[]') into items
  from (select * from valid union all select * from recent_moods union all select * from recent_life) q;
  return info||jsonb_build_object('items',items,
    'processing',(select epoch from private.processing_epochs where user_id=u),
    'consents',(select jsonb_object_agg(purpose,version) from private.memory_consents
      where owner_id=u and relationship_id is null and purpose in ('source_memory','profile_memory')));
end $$;
revoke all on function public.negotiation_alignment_input(uuid,integer,uuid,boolean) from public,anon,service_role;
grant execute on function public.negotiation_alignment_input(uuid,integer,uuid,boolean) to authenticated;
notify pgrst,'reload schema';
commit;
