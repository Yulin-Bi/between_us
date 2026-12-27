begin;

-- Detail-only source reads. Never return another person's private source,
-- stale revisions, or private contribution versions to either surface.
create function public.get_memory_sources(p_id uuid) returns jsonb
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
   if not exists(select 1 from jsonb_array_elements(public.get_archived_personal_memories()) x where x->>'id'=p_id::text) then raise exception 'STALE_CONTEXT';end if;
  elsif private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 elsif m.scope_type='shared' then
  if not private.is_member(m.relationship_id) or m.memory_type<>'pattern' then raise exception 'FORBIDDEN';end if;
  if private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 else raise exception 'FORBIDDEN';end if;

 select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'content',r.record->>'content','created_at',r.record->>'at') order by v.origin_at,s.source_id),'[]') into result
 from private.memory_sources s
 join private.source_revisions v on v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted
 cross join lateral (select private.extraction_record(s.source_table,s.source_id) as record) r
 where s.memory_id=p_id and private.memory_source_authorization(s.source_table,s.source_id)=m.authorization_snapshot
  and ((m.scope_type='personal' and s.source_table in ('personal_items','private_notes') and v.owner_id=uid)
    or (m.scope_type='shared' and s.source_table in ('relationship_wish_cards','lightweight_agreements','proposals') and v.relationship_id=m.relationship_id))
  and r.record->>'content' is not null;
 return result;
end $$;
revoke all on function public.get_memory_sources(uuid) from public,anon,service_role;
grant execute on function public.get_memory_sources(uuid) to authenticated;

-- For messages, withdrawal is the removal itself, including replies and all
-- source invalidation. Invitation withdrawal retains its established meaning.
create or replace function private.wish_card_action(action text,payload jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.relationship_wish_cards; uid uuid:=auth.uid(); cid uuid;rid uuid;
begin
 perform private.lock_ai_state();
 if action not in ('withdraw','delete') then return private.wish_card_action_pre_p0(action,payload);end if;
 if uid is null then raise exception 'UNAUTHENTICATED';end if;
 cid:=(payload->>'cardId')::uuid;
 if cid is null then raise exception 'INVALID_INPUT';end if;
 select relationship_id into rid from public.relationship_wish_cards where id=cid;
 -- A retry after a lost response is a successful no-op, with no source data
 -- disclosed. Existing cards still require membership and sender authority.
 if not found then return jsonb_build_object('id',cid);end if;
 perform 1 from public.relationships where id=rid and status='active' for update;
 if not found or not private.is_member(rid) then raise exception 'FORBIDDEN';end if;
 select * into c from public.relationship_wish_cards where id=cid for update;
 if not found or c.sender_id<>uid then raise exception 'FORBIDDEN';end if;
 if c.kind<>'message' then
  if action='delete' then raise exception 'FORBIDDEN';end if;
  return private.wish_card_action_pre_p0(action,payload);
 end if;
 -- Keep the old delete endpoint usable by older clients, without exposing a
 -- second deletion step in the current UI.
 if action='delete' and c.status<>'withdrawn' then raise exception 'CONFLICT';end if;
 if c.status not in ('sent','withdrawn') then raise exception 'CONFLICT';end if;
 delete from public.relationship_wish_cards where id=cid;
 return jsonb_build_object('id',cid);
end $$;
revoke all on function private.wish_card_action(text,jsonb) from public,anon,service_role;
grant execute on function private.wish_card_action(text,jsonb) to authenticated;
commit;
