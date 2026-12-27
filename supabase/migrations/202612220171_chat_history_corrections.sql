-- Keep short history intact and retain the most recent explicit correction
-- in a selected old message. This does not widen the authorized history set.
begin;
set local lock_timeout='4s';
create function private.chat_history_excerpt(body text) returns text
language plpgsql immutable strict set search_path='' as $$
declare correction text;
begin
  if char_length(body)<=320 then return body; end if;
  correction:=substring(body from '^.*(更正|纠正|改为|改成|改到|以此为准|最终决定|取消原计划)');
  if correction is null then return left(body,200)||'……'||right(body,118); end if;
  correction:=right(body, strpos(reverse(body),reverse(correction))+length(correction)-1);
  if length(correction)<=118 then return left(body,200)||'……'||right(body,118); end if;
  if length(correction)>=length(body)-100 then return left(body,200)||'……'||right(body,118); end if;
  if length(correction)<=218 then return left(body,100)||'……'||correction; end if;
  return left(body,100)||'……'||left(correction,120)||'……'||right(body,96);
end $$;
revoke all on function private.chat_history_excerpt(text) from public,anon,authenticated,service_role;

create or replace function public.chat_request_context(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare r private.chat_requests; s private.chat_input_snapshots; history jsonb; memories jsonb;
begin
 s:=private.checked_chat_input(p_owner,p_request,p_token);
 select * into strict r from private.chat_requests where owner_id=p_owner and request_id=p_request;
 select coalesce(jsonb_agg(case when id=any(s.digest_ids)
     then jsonb_build_object('role',role,'content',private.chat_history_excerpt(content),'earlier',true)
     else jsonb_build_object('role',role,'content',content) end order by created_at,id),'[]') into history
 from public.agent_messages where id=any(s.history_ids) and owner_id=p_owner and relationship_id=r.relationship_id and thread_id=s.thread_id;
 memories:='[]';
 if s.memory_snapshot is not null then
 select coalesce(jsonb_agg(jsonb_build_object('id',m.id,'version',m.version,'updated_at',m.updated_at,'scope_type',m.scope_type,'owner_id',m.owner_id,'relationship_id',m.relationship_id,'field',coalesce(e.field,case when m.scope_type='shared' then 'shared' else 'inferred' end),'content',case when m.scope_type='shared' then private.shared_memory_text(m.id) else m.content end)),'[]') into memories
 from private.memory_context_snapshots snap cross join jsonb_array_elements(snap.items) x join private.memory_units m on m.id=(x->>'id')::uuid
 left join private.memory_sources ms on ms.memory_id=m.id and ms.source_table='profile_entries' left join private.profile_entries e on e.id=ms.source_id
 where snap.id=s.memory_snapshot and snap.owner_id=p_owner;
 end if;
 return jsonb_build_object('history',history,'expanded_history',s.expanded_history,'confirmed_memories',memories,'mode',r.mode);
end $$;
alter function public.chat_request_context(uuid,uuid,uuid) set plan_cache_mode=force_generic_plan;
commit;
