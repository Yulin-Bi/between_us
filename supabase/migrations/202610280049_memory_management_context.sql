begin;
-- The list shows candidates to their owner without making them model inputs.
alter function public.get_personal_memory() rename to get_personal_memory_p2;
alter function public.get_personal_memory_p2() set schema private;
create function public.get_personal_memory() returns jsonb language plpgsql security definer set search_path='' as $$
declare data jsonb;items jsonb;
begin
 data:=private.get_personal_memory_p2();
 select coalesce(jsonb_agg(x||jsonb_build_object('factual_basis',m.factual_basis,'context_tag',m.context_tag,'confidence',m.confidence,'valid_until',m.valid_until,'operation',m.operation,'related_memory',m.related_memory)),'[]') into items
 from jsonb_array_elements(data->'memories') x join private.memory_units m on m.id=(x->>'id')::uuid;
 return data||jsonb_build_object('memories',items);
end $$;
create function public.shared_memory_state(p_relationship uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();items jsonb;enabled boolean;peer_enabled boolean;
begin
 perform private.lock_ai_state();
 if uid is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 select coalesce(bool_or(c.enabled and c.membership_epoch=e.epoch) filter(where c.owner_id=uid),false),coalesce(bool_or(c.enabled and c.membership_epoch=e.epoch) filter(where c.owner_id<>uid),false)
 into enabled,peer_enabled from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id where c.relationship_id=p_relationship and c.purpose='space_memory';
 items:='[]';
 if enabled and peer_enabled and not exists(select 1 from public.relationship_members r join public.deletion_requests d on d.user_id=r.user_id where r.relationship_id=p_relationship) then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'content',private.shared_memory_text(m.id),'type',m.memory_type,'version',m.version,'confirmation_state',m.confirmation_state,'updated_at',m.updated_at,'factual_basis',m.factual_basis,
  'confirmed_by_me',exists(select 1 from private.memory_confirmations where memory_id=m.id and user_id=uid and version=m.version),'source_refs',(select jsonb_agg(jsonb_build_object('table',source_table,'id',source_id,'version',source_version)) from private.memory_sources where memory_id=m.id)) order by m.updated_at desc),'[]') into items
 from private.memory_units m where m.scope_type='shared' and m.relationship_id=p_relationship and private.memory_unit_valid(m.id);
 end if;
 return jsonb_build_object('enabled',enabled,'peer_enabled',peer_enabled,'items',items);
end $$;
create function public.manage_shared_memory(p_relationship uuid,p_id uuid,p_action text,p_version bigint) returns void language plpgsql security definer set search_path='' as $$
declare m private.memory_units;uid uuid:=auth.uid();
begin
 perform private.lock_ai_state();
 if uid is null or not private.is_member(p_relationship) then raise exception 'FORBIDDEN';end if;
 select * into m from private.memory_units where id=p_id and relationship_id=p_relationship and scope_type='shared' for update;
 if not found or m.version<>p_version or private.memory_unit_valid(p_id) is not true then raise exception 'STALE_CONTEXT';end if;
 if p_action='confirm' then
  insert into private.memory_confirmations values(p_id,uid,p_version) on conflict(memory_id,user_id) do update set version=excluded.version;
  if (select count(*) from private.memory_confirmations c join public.relationship_members r on r.user_id=c.user_id and r.relationship_id=p_relationship where c.memory_id=p_id and c.version=p_version)=2 then
   update private.memory_units set confirmation_state='confirmed',version=version+1 where id=p_id;end if;
 elsif p_action='forget' then
  insert into private.memory_suppressions(owner_id,source_table,source_id) select uid,source_table,source_id from private.memory_sources where memory_id=p_id on conflict do nothing;
  update private.source_revisions v set forget_epoch=v.forget_epoch+1 from private.memory_sources s where s.memory_id=p_id and v.source_table=s.source_table and v.source_id=s.source_id;
  perform private.invalidate_memory(p_id);
 elsif p_action='archive' then update private.memory_units set lifecycle_state='archived',version=version+1 where id=p_id;perform private.invalidate_context('memory','memory_units',p_id);
 else raise exception 'INVALID_ACTION';end if;
 insert into private.memory_audit(actor_id,operation,memory_id,status) values(uid,p_action,p_id,'done');
end $$;
alter function public.manage_memory(uuid,text) rename to manage_memory_p2;
alter function public.manage_memory_p2(uuid,text) set schema private;
create function public.manage_memory(p_id uuid,p_action text) returns void language plpgsql security definer set search_path='' as $$
declare m private.memory_units;
begin
 perform private.lock_ai_state();select * into m from private.memory_units where id=p_id;
 perform private.manage_memory_p2(p_id,case when p_action='replace' then 'confirm' else p_action end);
 if p_action in ('confirm','replace') and m.memory_type='preference' then update private.memory_units set valid_until=null where id=p_id;end if;
 if p_action='replace' and m.related_memory is not null then
  -- Only explicit acceptance can supersede another inference, never a questionnaire entry.
  update private.memory_units old set lifecycle_state='archived',version=version+1,operation='SUPERSEDE' where old.id=m.related_memory and old.owner_id=auth.uid()
   and not exists(select 1 from private.memory_sources where memory_id=old.id and source_table='profile_entries');
  perform private.invalidate_context('memory','memory_units',m.related_memory);
 end if;
end $$;
create function public.correct_memory(p_id uuid,p_version bigint,p_content text) returns void language plpgsql security definer set search_path='' as $$
begin
 perform private.lock_ai_state();
 if p_content is null or length(btrim(p_content)) not between 1 and 300 or not exists(select 1 from private.memory_units where id=p_id and owner_id=auth.uid() and version=p_version and private.memory_unit_valid(p_id))
  or exists(select 1 from private.memory_sources where memory_id=p_id and source_table='profile_entries') then raise exception 'FORBIDDEN';end if;
 update private.memory_units set content=btrim(p_content),confirmation_state='confirmed',version=version+1,confidence=null,operation='USER_CORRECTION',valid_until=case when memory_type='preference' then null else valid_until end,updated_at=clock_timestamp() where id=p_id;
 perform private.invalidate_context('memory','memory_units',p_id);
end $$;
create function private.shared_memory_text(p_id uuid) returns text language plpgsql security definer set search_path='' stable as $$
declare m private.memory_units;s private.memory_sources;a public.lightweight_agreements;status text;
begin
 select * into m from private.memory_units where id=p_id;
 if not found or private.memory_unit_valid(p_id) is not true then return null;end if;
 if m.memory_type<>'shared_fact' then return m.content;end if;
 select * into s from private.memory_sources where memory_id=p_id and source_id=(m.factual_basis->0->>'source_id')::uuid limit 1;
 if s.source_table='lightweight_agreements' then
  select * into a from public.lightweight_agreements where id=s.source_id;
  return '共同约定（'||case when a.sender_done and a.recipient_done then '双方已完成' when a.sender_done or a.recipient_done then '一方已完成' else '待完成' end||'）：'||a.title;
 elsif s.source_table='proposals' then return '已达成的协商：'||m.content;
 elsif s.source_table='relationship_wish_cards' then
  select c.status into status from public.relationship_wish_cards c where id=s.source_id;
  return '心意卡（'||case status when 'accepted' then '已接受' when 'revise' then '待调整' else '待回应' end||'）：'||m.content;
 end if;
 return m.content;
end $$;
create function public.memory_suppressed_sources(p_relationship uuid default null) returns jsonb language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();items jsonb;
begin
 if uid is null or (p_relationship is not null and not private.is_member(p_relationship)) then raise exception 'FORBIDDEN';end if;
 select coalesce(jsonb_agg(jsonb_build_object('table',s.source_table,'id',s.source_id,'label',private.extraction_record(s.source_table,s.source_id)->>'content')),'[]') into items
 from private.memory_suppressions s join private.source_revisions v on v.source_table=s.source_table and v.source_id=s.source_id
 where s.owner_id=uid and not v.deleted and (v.relationship_id is null or private.is_member(v.relationship_id))
  and ((p_relationship is null and v.owner_id=uid and s.source_table in ('personal_items','private_notes'))
   or (p_relationship=v.relationship_id and s.source_table in ('relationship_wish_cards','lightweight_agreements','proposals')));
 return items;
end $$;
create or replace function public.restore_memory_source(p_table text,p_source uuid) returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid();v private.source_revisions;
begin
 perform private.lock_ai_state();select * into v from private.source_revisions where source_table=p_table and source_id=p_source;
 if uid is null or not found or exists(select 1 from public.deletion_requests where user_id=uid) or
  (v.owner_id<>uid and not (p_table in ('relationship_wish_cards','lightweight_agreements','proposals') and private.is_member(v.relationship_id))) then raise exception 'FORBIDDEN';end if;
 delete from private.memory_suppressions where owner_id=uid and source_table=p_table and source_id=p_source;
 update private.source_revisions set forget_epoch=forget_epoch+1 where source_table=p_table and source_id=p_source;
end $$;
create function private.shared_alias_forget_changed() returns trigger language plpgsql security definer set search_path='' as $$
declare alias_id uuid;alias_table text;mid uuid;
begin
 if new.forget_epoch=old.forget_epoch then return null;end if;
 if new.source_table='relationship_wish_cards' then
  alias_table:='lightweight_agreements';select id into alias_id from public.lightweight_agreements where card_id=new.source_id;
 elsif new.source_table='lightweight_agreements' then
  alias_table:='relationship_wish_cards';select card_id into alias_id from public.lightweight_agreements where id=new.source_id;
 else return null;end if;
 if alias_id is not null then
  for mid in select memory_id from private.memory_sources where source_table=alias_table and source_id=alias_id loop perform private.invalidate_memory(mid);end loop;
  perform private.enqueue_memory_source(alias_table,alias_id);
 end if;return null;
end $$;
create trigger shared_alias_forget_changed after update on private.source_revisions for each row execute function private.shared_alias_forget_changed();

-- Preserve P2 confirmed questionnaires; add only confirmed, valid inferred inputs
-- in their exact source scope, and jointly authorised shared memory for chat.
alter function private.capture_personal_memory(uuid,uuid,text,timestamptz) rename to capture_personal_memory_p2;
create function private.capture_personal_memory(p_owner uuid,p_relationship uuid,p_scene text,p_expires timestamptz) returns jsonb language plpgsql security definer set search_path='' as $$
declare original jsonb;extra jsonb;shared jsonb:='[]';sid uuid;refs jsonb;
begin
 original:=private.capture_personal_memory_p2(p_owner,p_relationship,p_scene,p_expires);
 extra:='[]';
 if exists(select 1 from private.memory_consents where owner_id=p_owner and purpose='source_memory' and enabled) then
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field','inferred','content',m.content)),'[]') into extra from
   (select * from private.memory_units m where m.owner_id=p_owner and m.scope_type='personal' and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id)
    and not exists(select 1 from private.memory_sources where memory_id=m.id and source_table='profile_entries')
    and ((p_scene='memo_review' and m.relationship_id is null and exists(select 1 from private.memory_sources where memory_id=m.id and source_table='personal_items'))
      or (p_scene='emotion_review' and exists(select 1 from private.memory_sources where memory_id=m.id and source_table='private_notes'))
      or (p_scene='personal_chat' and m.relationship_id=p_relationship))
    order by (updated_at<now()-interval '90 days'),updated_at desc,id limit 3) m;
 end if;
 if p_scene='personal_chat' and (select count(*) from private.memory_consents c join private.membership_epochs e on e.relationship_id=c.relationship_id
   where c.relationship_id=p_relationship and purpose='space_memory' and enabled and c.membership_epoch=e.epoch)=2 then
  select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field','shared','content',private.shared_memory_text(m.id))),'[]') into shared from
   (select * from private.memory_units m where scope_type='shared' and relationship_id=p_relationship and confirmation_state='confirmed' and private.memory_unit_valid(id) order by updated_at desc,id limit 3) m;
 end if;
 if jsonb_array_length(extra||shared)=0 then return original;end if;
 sid:=(original->>'snapshot_id')::uuid;
 select jsonb_agg(jsonb_build_object('id',x->>'id','version',x->'version')) into refs from jsonb_array_elements((original->'memories')||extra||shared) x;
 if sid is null then insert into private.memory_context_snapshots(owner_id,relationship_id,scene,items,expires_at) values(p_owner,p_relationship,p_scene,refs,p_expires) returning id into sid;
 else update private.memory_context_snapshots set items=refs where id=sid;end if;
 return jsonb_build_object('snapshot_id',sid,'memories',(original->'memories')||extra||shared);
end $$;
create or replace function private.memory_context_valid(p_snapshot uuid,p_owner uuid) returns boolean language sql security definer set search_path='' stable as $$
 select p_snapshot is null or exists(select 1 from private.memory_context_snapshots s where id=p_snapshot and owner_id=p_owner and expires_at>clock_timestamp()
  and not exists(select 1 from public.deletion_requests where user_id=p_owner)
  and not exists(select 1 from jsonb_array_elements(s.items) x where not exists(select 1 from private.memory_units m where m.id=(x->>'id')::uuid and m.version=(x->>'version')::bigint and m.confirmation_state='confirmed' and private.memory_unit_valid(m.id)
   and ((m.scope_type='personal' and m.owner_id=p_owner) or (m.scope_type='shared' and m.relationship_id=s.relationship_id and exists(select 1 from public.relationship_members where relationship_id=m.relationship_id and user_id=p_owner))))));
$$;
-- P2 context read reconstructs fields with a profile join. Replace that projection
-- in a new wrapper so inferred/shared snapshot entries cannot silently disappear.
alter function public.chat_request_context(uuid,uuid,uuid) rename to chat_request_context_p2;
alter function public.chat_request_context_p2(uuid,uuid,uuid) set schema private;
create function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb language plpgsql security definer set search_path='' as $$
declare data jsonb;memories jsonb;
begin
 perform private.lock_ai_state();data:=private.chat_request_context_p2(p_owner,p_request,p_token);
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.chat_requests r join private.chat_input_snapshots c on c.id=r.snapshot_id join private.memory_context_snapshots s on s.id=c.memory_snapshot
 cross join jsonb_array_elements(s.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where r.owner_id=p_owner and r.request_id=p_request;
 return data||jsonb_build_object('confirmed_memories',memories);
end $$;
revoke all on function private.get_personal_memory_p2(),private.manage_memory_p2(uuid,text),private.capture_personal_memory_p2(uuid,uuid,text,timestamptz),private.capture_personal_memory(uuid,uuid,text,timestamptz),private.chat_request_context_p2(uuid,uuid,uuid),private.shared_alias_forget_changed(),private.shared_memory_text(uuid) from public,anon,authenticated,service_role;
revoke all on function public.get_personal_memory(),public.shared_memory_state(uuid),public.manage_shared_memory(uuid,uuid,text,bigint),public.manage_memory(uuid,text),public.correct_memory(uuid,bigint,text),public.memory_suppressed_sources(uuid) from public,anon,service_role;
grant execute on function public.get_personal_memory(),public.shared_memory_state(uuid),public.manage_shared_memory(uuid,uuid,text,bigint),public.manage_memory(uuid,text),public.correct_memory(uuid,bigint,text),public.memory_suppressed_sources(uuid) to authenticated;
revoke all on function public.chat_request_context(uuid,uuid,uuid) from public,anon,authenticated;
grant execute on function public.chat_request_context(uuid,uuid,uuid) to service_role;
commit;
