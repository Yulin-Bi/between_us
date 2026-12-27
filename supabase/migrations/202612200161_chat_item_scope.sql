-- Allow the agent to narrow a read to one kind without disclosing the other.
begin;
set local lock_timeout='4s';

CREATE OR REPLACE FUNCTION public.chat_read_sources(p_request uuid, p_token uuid, p_tool text, p_limit integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  uid uuid := auth.uid();
  r private.chat_requests;
  selected jsonb;
  records jsonb;
  refs jsonb;
  source_table text := p_tool;
  lim int := greatest(1, least(coalesce(p_limit, 8), 15));
begin
  if uid is null or p_request is null or p_token is null then raise exception 'FORBIDDEN'; end if;
  -- Includes lease, processing, deletion, membership, history and memory checks.
  perform private.checked_chat_input(uid,p_request,p_token);
  select * into strict r from private.chat_requests
   where owner_id=uid and request_id=p_request and token=p_token and status='running';

  if p_tool in ('personal_items','personal_items_memo','personal_items_todo') then
    -- Match the requested kind before limiting. Store the canonical table
    -- name so revoke, edit and delete still invalidate this turn.
    source_table := 'personal_items';
    select jsonb_agg(to_jsonb(i) order by i.created_at desc,i.id desc) into selected
    from (select id,revision,kind,content,due_at,completed_at,created_at
          from public.personal_items where owner_id=uid
            and (p_tool = 'personal_items' or kind = case p_tool
              when 'personal_items_memo' then 'memo' else 'todo' end)
          order by created_at desc,id desc limit lim) i;
  elsif p_tool = 'private_notes' then
    select jsonb_agg(to_jsonb(n) order by n.created_at desc,n.id desc) into selected
    from (select id,revision,content,mood,created_at from public.private_notes
          where owner_id=uid and relationship_id=r.relationship_id
          order by created_at desc,id desc limit least(lim,12)) n;
  elsif p_tool = 'lightweight_agreements' then
    select jsonb_agg(to_jsonb(a) order by a.created_at desc,a.id desc) into selected
    from (select id,revision,title,created_at,
                 case when sender_done and recipient_done then 'done' else 'open' end as status
          from public.lightweight_agreements where relationship_id=r.relationship_id
          order by created_at desc,id desc limit lim) a;
  else
    raise exception 'INVALID_INPUT';
  end if;

  if selected is null then return '[]'; end if;
  select jsonb_agg(x - 'id' - 'revision' order by pos),
         jsonb_agg(jsonb_build_object('table',source_table,'id',x->'id','revision',x->'revision'))
    into records,refs from jsonb_array_elements(selected) with ordinality t(x,pos);
  -- Keep the working set bounded even on repeated calls.
  update private.chat_input_snapshots set tool_sources=tool_sources || refs
    where id=r.snapshot_id and jsonb_array_length(tool_sources)+jsonb_array_length(refs)<=240;
  if not found then raise exception 'RATE_LIMITED'; end if;
  update private.chat_requests set mode='buffered' where owner_id=uid and request_id=p_request;
  return records;
end $function$;
revoke all on function public.chat_read_sources(uuid,uuid,text,integer) from public,anon,service_role;
grant execute on function public.chat_read_sources(uuid,uuid,text,integer) to authenticated;
commit;
