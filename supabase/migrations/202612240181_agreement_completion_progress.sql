-- Expose viewer-relative per-party completion metadata (my_done, partner_done, progress)
-- on lightweight_agreements returned by chat_search_sources / chat_read_sources so the
-- assistant can distinguish "one party completed" from "neither completed" without ever
-- leaking internal member UUIDs.
begin;
set local lock_timeout='4s';

create or replace function public.chat_search_sources(
  p_request uuid, p_token uuid, p_tool text, p_filters jsonb, p_limit integer
) returns jsonb
language plpgsql security definer set search_path='' set plan_cache_mode=force_custom_plan as $$
declare
  uid uuid := auth.uid();
  r private.chat_requests;
  source_table text := p_tool;
  lim int := greatest(1,least(coalesce(p_limit,8),15));
  keyword text;
  item_kind text;
  state_filter text;
  mood_filter text;
  date_field text;
  start_day date;
  end_day date;
  start_at timestamptz;
  end_before timestamptz;
  today date := (statement_timestamp() at time zone 'Asia/Shanghai')::date;
  search_mode text;
  page_num integer;
  records jsonb;
  refs jsonb;
  has_more boolean;
  total bigint;
  result jsonb;
begin
  if uid is null or p_request is null or p_token is null then raise exception 'FORBIDDEN'; end if;
  perform private.checked_chat_input(uid,p_request,p_token);
  select * into strict r from private.chat_requests
   where owner_id=uid and request_id=p_request and token=p_token and status='running';

  -- Reject unrecognized shapes and incompatible filters rather than silently
  -- broadening a query. A blank option is the same as an omitted option.
  p_filters := coalesce(nullif(p_filters,'null'::jsonb),'{}'::jsonb);
  if jsonb_typeof(p_filters)<>'object' or octet_length(p_filters::text)>4096 then
    raise exception 'INVALID_INPUT';
  end if;
  if exists(
    select from jsonb_each(p_filters) f where
      f.key not in ('q','kind','status','mood','start_date','end_date','date_field','mode','page')
      or (nullif(btrim(f.value#>>'{}'),'') is not null and case when f.key='page' then
        jsonb_typeof(f.value)<>'number' or f.value::text !~ '^[1-9][0-9]{0,4}$'
      else jsonb_typeof(f.value)<>'string' end)
  ) then raise exception 'INVALID_INPUT'; end if;
  -- Save the same normalized options the SQL uses for subsequent pages.
  select coalesce(jsonb_object_agg(f.key,case when f.key='page' then to_jsonb(f.value::integer)
                                              else to_jsonb(btrim(f.value)) end),'{}')
    into p_filters from jsonb_each_text(p_filters) f where nullif(btrim(f.value),'') is not null;
  keyword := lower(p_filters->>'q');
  item_kind := p_filters->>'kind';
  state_filter := p_filters->>'status';
  mood_filter := p_filters->>'mood';
  date_field := coalesce(p_filters->>'date_field','created');
  search_mode := coalesce(p_filters->>'mode','list');
  page_num := coalesce((p_filters->>'page')::integer,1);
  if length(keyword)>200 or length(mood_filter)>48
     or item_kind not in ('memo','todo') or state_filter not in ('open','done','overdue')
     or date_field not in ('created','due','completed') or search_mode not in ('list','count','days')
     or page_num>10000 or (page_num<>1 and search_mode<>'list')
     or exists(select from jsonb_each_text(p_filters) d where d.key in ('start_date','end_date')
       and d.value !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
  then raise exception 'INVALID_INPUT'; end if;
  begin
    start_day := (p_filters->>'start_date')::date;
    end_day := (p_filters->>'end_date')::date;
  exception when datetime_field_overflow or invalid_datetime_format then
    raise exception 'INVALID_INPUT';
  end;
  if start_day>end_day then raise exception 'INVALID_INPUT'; end if;
  start_at := start_day::timestamp at time zone 'Asia/Shanghai';
  end_before := (end_day+1)::timestamp at time zone 'Asia/Shanghai';

  if p_tool in ('personal_items','personal_items_memo','personal_items_todo') then
    source_table := 'personal_items';
    if mood_filter is not null or (p_tool='personal_items_memo' and item_kind='todo')
       or (p_tool='personal_items_todo' and item_kind='memo') then raise exception 'INVALID_INPUT'; end if;
    if p_tool='personal_items_memo' then item_kind:='memo'; end if;
    if p_tool='personal_items_todo' then item_kind:='todo'; end if;
    if state_filter is not null or date_field<>'created' then
      if item_kind='memo' or (date_field='completed' and state_filter in ('open','overdue'))
      then raise exception 'INVALID_INPUT'; end if;
      item_kind:='todo';
    end if;
  elsif p_tool='private_notes' then
    if item_kind is not null or state_filter is not null or date_field<>'created'
    then raise exception 'INVALID_INPUT'; end if;
    lim:=least(lim,12);
  elsif p_tool='lightweight_agreements' then
    if item_kind is not null or mood_filter is not null or state_filter='overdue' or date_field<>'created'
    then raise exception 'INVALID_INPUT'; end if;
  else
    raise exception 'INVALID_INPUT';
  end if;

  with matches as not materialized (
    select i.id,i.revision,i.created_at,
           case date_field when 'due' then i.due_at
                when 'completed' then (i.completed_at at time zone 'Asia/Shanghai')::date
                else (i.created_at at time zone 'Asia/Shanghai')::date end as local_day,
           jsonb_build_object('kind',i.kind,'content',i.content,'created_at',i.created_at,
             'due_at',i.due_at,'completed_at',i.completed_at) as body
      from public.personal_items i
     where source_table='personal_items' and i.owner_id=uid
       and (item_kind is null or i.kind=item_kind)
       and (keyword is null or strpos(lower(i.content),keyword)>0)
       and (state_filter is null
         or (state_filter='open' and i.completed_at is null)
         or (state_filter='done' and i.completed_at is not null)
         or (state_filter='overdue' and i.completed_at is null and i.due_at<today))
       and case date_field
         when 'due' then i.due_at is not null
           and (start_day is null or i.due_at>=start_day) and (end_day is null or i.due_at<=end_day)
         when 'completed' then i.completed_at is not null
           and (start_at is null or i.completed_at>=start_at) and (end_before is null or i.completed_at<end_before)
         else (start_at is null or i.created_at>=start_at) and (end_before is null or i.created_at<end_before)
       end
    union all
    select n.id,n.revision,n.created_at,(n.created_at at time zone 'Asia/Shanghai')::date,
           jsonb_build_object('content',n.content,'mood',n.mood,'created_at',n.created_at)
      from public.private_notes n
     where source_table='private_notes' and n.owner_id=uid and n.relationship_id=r.relationship_id
       and (keyword is null or strpos(lower(n.content),keyword)>0)
       and (mood_filter is null or case when mood_filter='distress'
         then n.mood in ('疲倦','哭泣','纠结','生气','愤怒','CPU烧了','做错事') else n.mood=mood_filter end)
       and (start_at is null or n.created_at>=start_at) and (end_before is null or n.created_at<end_before)
    union all
    select a.id,a.revision,a.created_at,(a.created_at at time zone 'Asia/Shanghai')::date,
           jsonb_build_object(
             'title',a.title,
             'created_at',a.created_at,
             'status',case when a.sender_done and a.recipient_done then 'done' else 'open' end,
             'my_done',case when c.sender_id=uid then a.sender_done
                            when c.recipient_id=uid then a.recipient_done
                            else null end,
             'partner_done',case when c.sender_id=uid then a.recipient_done
                                 when c.recipient_id=uid then a.sender_done
                                 else null end,
             'progress',case
               when a.sender_done and a.recipient_done then '双方已完成'
               when (c.sender_id=uid and a.sender_done) or (c.recipient_id=uid and a.recipient_done) then '本人已完成，对方未完成'
               when (c.sender_id=uid and a.recipient_done) or (c.recipient_id=uid and a.sender_done) then '对方已完成，本人未完成'
               when a.sender_done or a.recipient_done then '一方已完成'
               else '双方均未完成' end
           )
      from public.lightweight_agreements a
      left join public.relationship_wish_cards c
        on c.id=a.card_id and c.relationship_id=a.relationship_id
     where source_table='lightweight_agreements' and a.relationship_id=r.relationship_id
       and (keyword is null or strpos(lower(a.title),keyword)>0)
       and (state_filter is null or (state_filter='done')=(a.sender_done and a.recipient_done))
       and (start_at is null or a.created_at>=start_at) and (end_before is null or a.created_at<end_before)
  ), page_rows as (
    select p.*,row_number() over(order by p.created_at desc,p.id desc) as pos
      from (select id,revision,created_at,body from matches where search_mode='list'
             order by created_at desc,id desc limit lim+1 offset (page_num-1)*lim) p
  )
  select coalesce(jsonb_agg(body order by pos) filter(where pos<=lim),'[]'),
         coalesce(jsonb_agg(jsonb_build_object('table',source_table,'id',id,'revision',revision))
           filter(where pos<=lim),'[]'),count(*)>lim,
         case search_mode when 'count' then (select count(*) from matches)
                          when 'days' then (select count(distinct local_day) from matches) end
    into records,refs,has_more,total from page_rows;

  result := jsonb_build_object('rows',records,'has_more',has_more,'page',page_num,'limit',lim,'mode',search_mode);
  if search_mode='list' then
    if records<>'[]'::jsonb then
      update private.chat_input_snapshots set tool_sources=tool_sources || refs
       where id=r.snapshot_id and jsonb_array_length(tool_sources)+jsonb_array_length(refs)<=240;
      if not found then raise exception 'RATE_LIMITED'; end if;
    end if;
    if date_field='created' then p_filters:=p_filters-'date_field'; end if;
    perform private.track_chat_page(r.snapshot_id,p_tool,p_filters,lim,has_more);
  else
    perform private.track_chat_stat(r.snapshot_id,source_table);
    result := result || jsonb_build_object('total',total);
  end if;
  update private.chat_requests set mode='buffered' where owner_id=uid and request_id=p_request;
  return result;
end $$;

revoke all on function public.chat_search_sources(uuid,uuid,text,jsonb,integer) from public,anon,service_role;
grant execute on function public.chat_search_sources(uuid,uuid,text,jsonb,integer) to authenticated;
commit;
