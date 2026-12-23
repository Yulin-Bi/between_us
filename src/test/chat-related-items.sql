-- Synthetic users only. Execute after 173 in a transaction that rolls back.
do $related$
declare
  a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); space uuid:=gen_random_uuid();
  req uuid:=gen_random_uuid(); ticket uuid; reply jsonb; result jsonb;
  linked uuid:=gen_random_uuid(); sid uuid; aid uuid; terms text[];
  endpoint text:='public.chat_related_items(uuid,uuid,text,text[],integer)';
  matcher text:='private.related_item_candidates(uuid,text[],text,integer)';
begin
  if has_function_privilege('anon',endpoint,'execute')
     or has_function_privilege('service_role',endpoint,'execute')
     or not has_function_privilege('authenticated',endpoint,'execute')
     or has_function_privilege('anon',matcher,'execute')
     or has_function_privilege('authenticated',matcher,'execute')
     or has_function_privilege('service_role',matcher,'execute')
  then raise exception 'unexpected related search permissions'; end if;
  if cardinality(private.item_search_fragments('樱花樱花 AB-7c'))<>3
     or not private.item_search_fragments('樱花樱花 AB-7c') @> array['樱花','花樱','ab-7c']
     or private.item_search_fragments('樱，花') && array['樱花']
  then raise exception 'identifier or adjacent pair tokenization'; end if;

  insert into auth.users(id) values(a),(b);
  insert into public.relationships(id,created_by,name,type) values(space,a,'related','friend');
  insert into public.relationship_members(relationship_id,user_id) values(space,a),(space,b);
  insert into public.personal_items(owner_id,kind,content,created_at)
    select a,'memo','投影幕旧款 '||n,now()-make_interval(days=>n) from generate_series(1,15) n;
  insert into public.personal_items(owner_id,kind,content) values
    (b,'memo','投影幕 ZXR-901S 另一账号'),(b,'memo','zxr-901s 另一账号'),
    (a,'todo','ZXR-901S 待办标记'),(a,'memo','楼下寄件，交到藤篮里。'),
    (a,'memo','从藤篮移至木架。'),(a,'memo','木架在走廊。');
  insert into public.personal_items(id,owner_id,kind,content,created_at)
    values(linked,a,'memo','zxr-901s 余款已退。',now()-interval '30 days');

  -- A shared subject must not turn a longer code into an exact hit.
  insert into public.personal_items(owner_id,kind,content,created_at) values
    (a,'memo','保养单 ABC123',now()-interval '4 days'),
    (a,'memo','保养单 ABC1234',now()),
    (a,'memo','保养单 ABC123-4',now()),
    (a,'memo','保养单 X_ABC123',now());
  if (select body->>'content' from private.related_item_candidates(
        a,array['保养单','abc123'],'memo',1)) is distinct from '保养单 ABC123'
  then raise exception 'partial code boosted by a second topic'; end if;

  -- Exercise index maintenance as the real writer, including long text.
  perform set_config('request.jwt.claim.sub',a::text,true);
  set local role authenticated;
  insert into public.personal_items(kind,content) values ('memo',repeat('x',520)),('memo','投影幕 编号 ZXR-901S');
  ticket:=(public.begin_chat_request(req,space,null,'fixture')->>'token')::uuid;
  result:=public.chat_search_sources(req,ticket,'personal_items_memo','{"q":"投影幕"}',1);
  if result->>'has_more' is distinct from 'true' then raise exception 'fixture needs a cursor'; end if;
  result:=public.chat_related_items(req,ticket,'personal_items_memo',array['投影幕'],2);
  if (result-'rows') is distinct from '{"mode":"list","page":1,"limit":2,"has_more":false}'::jsonb
     or jsonb_array_length(result->'rows')<>2
     or result#>>'{rows,0,content}' is distinct from '投影幕 编号 ZXR-901S'
     or result#>>'{rows,1,content}' is distinct from 'zxr-901s 余款已退。'
     or exists(select from jsonb_array_elements(result->'rows') r
               where (r-array['kind','content','created_at','due_at','completed_at'])<>'{}')
  then raise exception 'unexpected public rows or identifier ranking'; end if;
  result:=public.chat_related_items(req,ticket,'personal_items_todo',array['zxr-901s'],8);
  if jsonb_array_length(result->'rows')<>1 or result#>>'{rows,0,kind}' is distinct from 'todo'
  then raise exception 'todo scope leaked'; end if;
  result:=public.chat_related_items(req,ticket,'personal_items',array['寄件'],8);
  if jsonb_array_length(result->'rows')<>2 or result#>>'{rows,1,content}' is distinct from '从藤篮移至木架。'
  then raise exception 'one hop only'; end if;
  result:=public.chat_related_items(req,ticket,'personal_items_memo',array['三角形'],8);
  if result->'rows' is distinct from '[]'::jsonb then raise exception 'unrelated fallback'; end if;
  reset role;

  -- A second, narrower expression can bring an older record above
  -- numerous recent matches on the first term; the response stays bounded.
  select jsonb_agg(body order by pos) into result
    from private.related_item_candidates(a,array['投影幕','旧款 14'],'memo',100)
      with ordinality as x(id,revision,body,pos);
  if result#>>'{0,content}' is distinct from '投影幕旧款 14' or jsonb_array_length(result)<>12
  then raise exception 'multi-term coverage or top-k limit'; end if;
  if not exists(select from private.related_item_candidates(a,array['寄件人'],'memo',2)
                where body->>'content'='楼下寄件，交到藤篮里。')
  then raise exception 'partial adjacent match'; end if;
  if exists(select from private.related_item_candidates(a,array['zxr-901'],'memo',8))
  then raise exception 'identifier prefix treated as a whole identifier'; end if;

  select snapshot_id into strict sid from private.chat_requests
    where owner_id=a and request_id=req and mode='buffered';
  if not exists(select from private.chat_input_snapshots s where s.id=sid
     and s.search_page->>'has_more'='false' and s.search_page->'filters'='{}'
     and jsonb_array_length(s.tool_sources)=6 and s.tool_sources @>
       jsonb_build_array(jsonb_build_object('table','personal_items','id',linked,'revision',1)))
  then raise exception 'wrong cursor or missing revision'; end if;

  for terms in select v from (values (null::text[]),('{}'),(array['a']),(array[null::text]),
      (array[repeat('x',33)]),(array_fill('绑定'::text,array[6])),(array[['绑定','复核']])) s(v)
  loop
    begin
      perform public.chat_related_items(req,ticket,'personal_items',terms,8);
      raise exception 'invalid terms accepted';
    exception when raise_exception then if sqlerrm<>'INVALID_INPUT' then raise; end if; end;
  end loop;
  begin
    perform public.chat_related_items(req,ticket,'private_notes',array['投影幕'],8);
    raise exception 'invalid tool accepted';
  exception when raise_exception then if sqlerrm<>'INVALID_INPUT' then raise; end if; end;
  begin
    perform set_config('request.jwt.claim.sub',b::text,true);
    perform public.chat_related_items(req,ticket,'personal_items',array['投影幕'],8);
    raise exception 'peer used another lease';
  exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise; end if; end;
  begin
    update private.chat_requests set lease_until=now()-interval '1 second' where snapshot_id=sid;
    perform public.chat_related_items(req,ticket,'personal_items',array['投影幕'],8);
    raise exception 'expired lease';
  exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise; end if; end;
  begin
    update private.membership_epochs set epoch=epoch+1 where relationship_id=space;
    perform public.chat_related_items(req,ticket,'personal_items',array['投影幕'],8);
    raise exception 'revoked membership accepted';
  exception when raise_exception then if sqlerrm<>'STALE_CONTEXT' then raise; end if; end;
  begin
    update private.chat_input_snapshots s set tool_sources=
      to_jsonb(array_fill(s.tool_sources->0,array[239])) where id=sid;
    perform public.chat_related_items(req,ticket,'personal_items',array['投影幕'],8);
    raise exception 'source limit exceeded';
  exception when raise_exception then if sqlerrm<>'RATE_LIMITED' then raise; end if; end;
  begin
    update public.personal_items set content='补录另一笔' where id=linked;
    perform public.finish_chat_request(a,req,ticket,'fixture','answer',null);
    raise exception 'edited indirect evidence accepted';
  exception when raise_exception then if sqlerrm<>'STALE_CONTEXT' then raise; end if; end;

  reply:=public.finish_chat_request(a,req,ticket,'fixture','answer',null);
  aid:=(reply->>'assistantMessageId')::uuid;
  delete from public.personal_items where owner_id=b;
  if not private.chat_history_valid(array[aid],a,space) then raise exception 'unrelated revocation'; end if;
  delete from public.personal_items where id=linked;
  if private.chat_history_valid(array[aid],a,space) then raise exception 'deleted evidence reused'; end if;
end $related$;