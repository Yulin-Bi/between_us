-- Synthetic users only. Run inside BEGIN ... ROLLBACK after 162 and 163.
do $search$
declare
  owner_uid uuid:=gen_random_uuid();
  peer_uid uuid:=gen_random_uuid();
  rid uuid:=gen_random_uuid();
  other_rid uuid:=gen_random_uuid();
  req uuid:=gen_random_uuid();
  lease uuid;
  card uuid;
  space_id uuid;
  got jsonb;
  previous_page jsonb;
  f jsonb;
  tool text;
  page_filter jsonb;
  today date:=(statement_timestamp() at time zone 'Asia/Shanghai')::date;
  ref_count integer;
begin
  insert into auth.users(id) values(owner_uid),(peer_uid);
  insert into public.relationships(id,created_by,name,type)
    values(rid,owner_uid,'search','friend'),(other_rid,owner_uid,'other scope','friend');
  insert into public.relationship_members(relationship_id,user_id) values
    (rid,owner_uid),(rid,peer_uid),(other_rid,owner_uid),(other_rid,peer_uid);
  insert into public.personal_items(owner_id,kind,content,created_at,due_at,completed_at) values
    (owner_uid,'todo','3月旅游 B%_C','2025-03-31 15:59:59.999999+00',today-1,null),
    (owner_uid,'todo','4月旅游 b%_c','2025-03-31 16:00:00+00',today,null),
    (owner_uid,'todo','最后完成 bxxc','2025-03-31 16:00:00+00',today-2,'2025-04-30 16:00:00+00'),
    (owner_uid,'memo','3月旅游 b%_c','2025-03-31 15:59:59+00',null,null),
    (peer_uid,'todo','3月旅游 b%_c','2025-03-31 15:59:59+00',today-1,null);
  insert into public.personal_items(owner_id,kind,content,created_at,completed_at)
    select owner_uid,'todo','same timestamp '||i,'2025-04-20 03:00:00+00','2025-04-20 04:00:00+00'
      from generate_series(1,270) i;
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at) values
    (owner_uid,rid,'晚间记录','疲倦','2025-03-31 15:59:59+00'),
    (owner_uid,rid,'午夜记录','疲倦','2025-03-31 16:00:00+00'),
    (owner_uid,rid,'后来记录','纠结','2025-03-31 17:00:00+00'),
    (owner_uid,rid,'普通记录','平静','2025-03-31 18:00:00+00'),
    (peer_uid,rid,'他人记录','疲倦','2025-04-01 16:00:00+00'),
    (owner_uid,other_rid,'其他空间','疲倦','2025-04-02 16:00:00+00');
  foreach space_id in array array[rid,other_rid] loop
    card:=gen_random_uuid();
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
      values(card,space_id,owner_uid,peer_uid,'散步计划','accepted','invitation');
    insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done,recipient_done,created_at)
      values(card,space_id,'一起去公园散步',true,true,'2025-04-01 16:00:00+00');
  end loop;
  card:=gen_random_uuid();
  insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
    values(card,rid,owner_uid,peer_uid,'散步计划','accepted','invitation');
  insert into public.lightweight_agreements(card_id,relationship_id,title,sender_done,recipient_done)
    values(card,rid,'另一次散步',true,false);

  perform set_config('request.jwt.claim.sub',owner_uid::text,true);
  lease:=(public.begin_chat_request(req,rid,null,'search')->>'token')::uuid;
  if lease is null then raise exception 'missing lease'; end if;
  begin
    perform set_config('request.jwt.claim.sub',peer_uid::text,true);
    perform public.chat_search_sources(req,lease,'personal_items','{"mode":"count"}',8);
    raise exception 'wrong owner accepted';
  exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise; end if; end;

  -- Database counts can exceed both the page and the 240 direct source limit.
  got:=public.chat_search_sources(req,lease,'personal_items','{"mode":"count","status":"done"}',8);
  if got is distinct from '{"rows":[],"total":271,"mode":"count","page":1,"limit":8,"has_more":false}'::jsonb
  then raise exception 'all done count'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items_todo',
    '{"mode":"days","date_field":"completed","start_date":"2025-05-01","end_date":"2025-05-01"}',8);
  if got->>'total' is distinct from '1' then raise exception 'completion day'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items','{"mode":"count","status":"overdue"}',8);
  if got->>'total' is distinct from '1' then raise exception 'overdue boundary'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items',
    jsonb_build_object('mode','count','status','open','date_field','due','start_date',today),8);
  if got->>'total' is distinct from '1' then raise exception 'due date'; end if;
  got:=public.chat_search_sources(req,lease,'private_notes','{"mode":"days","mood":"distress"}',8);
  if got->>'total' is distinct from '2' then raise exception 'distress local days'; end if;
  got:=public.chat_search_sources(req,lease,'private_notes','{"mode":"count","mood":"distress"}',8);
  if got->>'total' is distinct from '3' then raise exception 'distress notes'; end if;
  got:=public.chat_search_sources(req,lease,'lightweight_agreements',
    '{"mode":"count","q":"公园","status":"done","start_date":"2025-04-02","end_date":"2025-04-02"}',8);
  if got->>'total' is distinct from '1' then raise exception 'shared scope'; end if;
  select jsonb_array_length(s.tool_sources) into ref_count
    from private.chat_requests r join private.chat_input_snapshots s on s.id=r.snapshot_id where r.request_id=req;
  if ref_count is distinct from 0 then raise exception 'unbounded per-row references'; end if;

  got:=public.chat_search_sources(req,lease,'personal_items_todo',
    '{"q":"旅游","status":"open","start_date":"2025-03-31","end_date":"2025-03-31"}',15);
  if jsonb_array_length(got->'rows') is distinct from 1 or got->'rows'->0->>'content' is distinct from '3月旅游 B%_C'
     or (got->'rows'->0) ?| array['id','revision','owner_id','relationship_id']
  then raise exception 'single kind or local midnight'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items','{"kind":"todo","q":"b%_C"}',100);
  if jsonb_array_length(got->'rows') is distinct from 2 or got->>'limit' is distinct from '15'
  then raise exception 'case or literal matching'; end if;
  got:=public.chat_search_sources(req,lease,'private_notes',
    '{"q":"记录","mood":"疲倦","start_date":"2025-04-01","end_date":"2025-04-01"}',100);
  if jsonb_array_length(got->'rows') is distinct from 1 or got->'rows'->0->>'content' is distinct from '午夜记录'
     or got->>'limit' is distinct from '12' then raise exception 'mood, space or owner'; end if;
  got:=public.chat_search_sources(req,lease,'lightweight_agreements','{"q":"散步","status":"open"}',8);
  if jsonb_array_length(got->'rows') is distinct from 1 or got->'rows'->0->>'title' is distinct from '另一次散步'
  then raise exception 'agreement status'; end if;

  page_filter:='{"q":"same timestamp","page":17}';
  previous_page:=public.chat_search_sources(req,lease,'personal_items_todo',page_filter,15);
  got:=public.chat_search_sources(req,lease,'personal_items_todo',page_filter||'{"page":18}',15);
  if previous_page->>'has_more' is distinct from 'true' or got->>'has_more' is distinct from 'false'
    or jsonb_array_length(previous_page->'rows') is distinct from 15 or jsonb_array_length(got->'rows') is distinct from 15
    or exists(select from jsonb_array_elements(previous_page->'rows') p
                 join jsonb_array_elements(got->'rows') n on p->>'content'=n->>'content')
  then raise exception 'unstable ties or page boundary'; end if;
  select jsonb_array_length(s.tool_sources) into ref_count
    from private.chat_requests r join private.chat_input_snapshots s on s.id=r.snapshot_id where r.request_id=req;
  if ref_count is distinct from 35 then raise exception 'page references include unreturned rows'; end if;

  -- A typed request with optional blank filters must stay typed on resume,
  -- even though both kinds contain the same keyword.
  got:=public.chat_search_sources(req,lease,'personal_items_todo',
    '{"q":" 旅游 ","mode":null,"status":"","page":" ","kind":null,"start_date":"","end_date":null}',1);
  select s.search_page->'filters' into page_filter from private.chat_requests r
    join private.chat_input_snapshots s on s.id=r.snapshot_id where r.request_id=req;
  if page_filter is distinct from '{"q":"旅游","kind":"todo","page":2}'::jsonb
     or got->'rows'->0->>'content' is distinct from '4月旅游 b%_c'
  then raise exception 'blank options or typed continuation'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items',page_filter,1);
  if got->'rows'->0->>'content' is distinct from '3月旅游 B%_C' or got->>'has_more' is distinct from 'false'
  then raise exception 'wrong continuation kind'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items',
    '{"start_date":"2024-02-29","end_date":"2024-02-29","mode":"count"}',8);
  if got->>'total' is distinct from '0' then raise exception 'leap day'; end if;
  got:=public.chat_search_sources(req,lease,'personal_items',
    '{"start_date":"0001-01-01","end_date":"9999-12-31","mode":"count"}',8);
  if got->>'total' is distinct from '274' then raise exception 'date bounds'; end if;

  for tool,f in select * from (values
    ('personal_items_memo','{"kind":"todo"}'::jsonb),
    ('personal_items_memo','{"status":"done"}'),('personal_items_todo','{"date_field":"completed","status":"open"}'),
    ('private_notes','{"status":"open"}'),('lightweight_agreements','{"date_field":"completed"}'),
    ('personal_items','{"start_date":"2025-02-29"}'),('personal_items','{"end_date":"03-01-2025"}'),
    ('personal_items','{"start_date":"0000-01-01"}'),('personal_items','{"mode":"days","page":2}'),
    ('personal_items','{"start_date":"2025-04-01","end_date":"2025-03-01"}'),
    ('personal_items','{"page":0}'),('personal_items','{"page":"2"}'),('personal_items','{"page":10001}'),
    ('private_notes','{"q":false}'),('private_notes','{"owner_id":"other"}'),('private_notes','[]')
  ) as invalid_cases(k,v) loop
    begin
      perform public.chat_search_sources(req,lease,tool,f,8);
      raise exception 'invalid filters accepted % %',tool,f;
    exception when raise_exception then if sqlerrm<>'INVALID_INPUT' then raise; end if; end;
  end loop;
end $search$;
