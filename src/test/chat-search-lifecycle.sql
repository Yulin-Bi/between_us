-- Synthetic accounts only. Run in a transaction that always rolls back.
do $life$
declare
  a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); space uuid:=gen_random_uuid();
  req uuid:=gen_random_uuid(); ticket uuid; reply jsonb; p jsonb;
  tid uuid; aid uuid; nr uuid; nt uuid; rec uuid; sid uuid;
begin
  insert into auth.users(id) values(a),(b);
  insert into public.relationships(id,created_by,name,type) values(space,a,'paging','friend');
  insert into public.relationship_members(relationship_id,user_id) values(space,a),(space,b);
  insert into public.personal_items(owner_id,kind,content,created_at)
    select a,'todo','book '||i,now()-make_interval(days=>i) from generate_series(1,5)i;
  insert into public.personal_items(owner_id,kind,content) values(a,'memo','book secret');
  perform set_config('request.jwt.claim.sub',a::text,true);
  ticket:=(public.begin_chat_request(req,space,null,'page one')->>'token')::uuid;
  p:=public.chat_search_sources(req,ticket,'personal_items_todo','{"q":"book"}',2);
  if p->'rows'->0->>'content' is distinct from 'book 1' or p->>'has_more'<>'true' then raise exception 'first page';end if;
  reply:=public.finish_chat_request(a,req,ticket,'page one','two books',null);
  tid:=(reply->>'threadId')::uuid;
  nr:=gen_random_uuid();
  nt:=(public.begin_chat_request(nr,space,tid,'next')->>'token')::uuid;
  p:=public.chat_search_resume(a,nr,nt);
  if p is distinct from '{"tool":"read_my_memos","limit":2,"filters":{"q":"book","kind":"todo","page":2},"has_more":true}'::jsonb
    then raise exception 'wrong continuation';end if;
  begin
    perform public.chat_search_resume(b,nr,nt);
    raise exception 'peer resumed page';
  exception when raise_exception then if sqlerrm<>'FORBIDDEN' then raise;end if;end;
  begin
    insert into public.personal_items(owner_id,kind,content) values(a,'todo','book new');
    begin
      perform public.chat_search_sources(nr,nt,'personal_items',p->'filters',2);
      raise exception 'unstable page accepted';
    exception when raise_exception then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
    raise sqlstate 'Z0027';
  exception when sqlstate 'Z0027' then null;end;
  p:=public.chat_search_sources(nr,nt,'personal_items',p->'filters',2);
  if p->'rows'->0->>'content' is distinct from 'book 3' then raise exception 'second page';end if;
  perform public.finish_chat_request(a,nr,nt,'next','two more',null);
  insert into public.personal_items(owner_id,kind,content) values(a,'todo','changed ordering');
  req:=gen_random_uuid();
  ticket:=(public.begin_chat_request(req,space,tid,'count')->>'token')::uuid;
  if public.chat_search_resume(a,req,ticket)<>'{}'::jsonb then raise exception 'stale pagination';end if;
  p:=public.chat_search_sources(req,ticket,'private_notes','{"mode":"days"}',6);
  if p->>'total' is distinct from '0' then raise exception 'empty stats';end if;
  insert into public.private_notes(owner_id,relationship_id,content) values(b,space,'other account') returning id into rec;
  perform private.checked_chat_input(a,req,ticket);
  begin
    insert into public.private_notes(owner_id,relationship_id,content) values(a,space,'late arrival');
    begin
      perform public.finish_chat_request(a,req,ticket,'count','zero',null);
      raise exception 'stale count saved';
    exception when raise_exception then if sqlerrm<>'STALE_CONTEXT' then raise;end if;end;
    raise sqlstate 'Z0027';
  exception when sqlstate 'Z0027' then null;end;
  reply:=public.finish_chat_request(a,req,ticket,'count','zero',null);
  aid:=(reply->>'assistantMessageId')::uuid;
  update public.private_notes set content='peer update' where id=rec;
  if not private.chat_history_valid(array[aid],a,space) then raise exception 'unrelated change';end if;
  insert into public.private_notes(owner_id,relationship_id,content) values(a,space,'own data');
  if private.chat_history_valid(array[aid],a,space) then raise exception 'stale aggregate reused';end if;
end $life$;
