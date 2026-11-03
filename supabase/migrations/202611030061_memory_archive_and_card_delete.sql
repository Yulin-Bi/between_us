begin;

-- Archives are a read-only owner view, never active context/model input.
-- Do not toggle lifecycle to reuse the active-memory validator: that would
-- fire invalidation triggers. Recheck the same source/consent boundaries here.
create function public.get_archived_personal_memories() returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); result jsonb;
begin
 perform private.lock_ai_state();
 if uid is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN';end if;
 select coalesce(jsonb_agg(jsonb_build_object(
  'id',m.id,'content',m.content,'type',m.memory_type,'version',m.version,'relationship_id',m.relationship_id,
  'confirmation_state',m.confirmation_state,'lifecycle_state',m.lifecycle_state,'updated_at',m.updated_at,
  'source_kind','inferred','context_tag',m.context_tag,'factual_basis',m.factual_basis,
  'source_refs',(select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'version',s.source_version)),'[]') from private.memory_sources s where s.memory_id=m.id)
 ) order by m.updated_at desc,m.id),'[]') into result
 from private.memory_units m
 where m.owner_id=uid and m.scope_type='personal'
  and not exists(select 1 from private.memory_sources where memory_id=m.id and source_table='profile_entries')
  and m.lifecycle_state='archived' and m.content is not null
  and (m.relationship_id is null or private.is_member(m.relationship_id))
  and exists(select 1 from private.memory_sources where memory_id=m.id)
  and not exists(select 1 from private.memory_sources s where s.memory_id=m.id and (
   not exists(select 1 from private.source_revisions v where v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted)
   or private.memory_source_authorization(s.source_table,s.source_id) is distinct from m.authorization_snapshot))
  and not exists(
   with recursive inputs(id,version) as (
    select input_memory_id,input_version from private.memory_comparison_dependencies where memory_id=m.id
    union select d.input_memory_id,d.input_version from private.memory_comparison_dependencies d join inputs i on d.memory_id=i.id
   ) select 1 from inputs i where i.id=m.id or not exists(select 1 from private.memory_units parent where parent.id=i.id and parent.version=i.version and private.memory_unit_valid(parent.id))
  );
 return result;
end $$;
revoke all on function public.get_archived_personal_memories() from public,anon,service_role;
grant execute on function public.get_archived_personal_memories() to authenticated;

-- Delete only a sender's withdrawn message. Invitations/agreements retain
-- their existing lifecycle. Existing source deletion triggers revoke derived
-- context and the FK removes replies in the same transaction.
create or replace function private.wish_card_action(action text,payload jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.relationship_wish_cards; uid uuid:=auth.uid(); cid uuid;rid uuid;
begin
 perform private.lock_ai_state();
 if action<>'delete' then return private.wish_card_action_pre_p0(action,payload);end if;
 if uid is null then raise exception 'UNAUTHENTICATED';end if;
 cid:=(payload->>'cardId')::uuid;
 select relationship_id into rid from public.relationship_wish_cards where id=cid;
 perform 1 from public.relationships where id=rid and status='active' for update;
 if not found or not private.is_member(rid) then raise exception 'FORBIDDEN';end if;
 select * into c from public.relationship_wish_cards where id=cid for update;
 if not found or c.sender_id<>uid or c.kind<>'message' then raise exception 'FORBIDDEN';end if;
 if c.status<>'withdrawn' then raise exception 'CONFLICT';end if;
 delete from public.relationship_wish_cards where id=cid;
 return jsonb_build_object('id',cid);
end $$;
revoke all on function private.wish_card_action(text,jsonb) from public,anon,service_role;
grant execute on function private.wish_card_action(text,jsonb) to authenticated;
commit;
