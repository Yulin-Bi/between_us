begin;
set local statement_timeout='15s';
set local lock_timeout='3s';
do $qa$
declare
  a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); r uuid:=gen_random_uuid(); r2 uuid:=gen_random_uuid();
  j uuid; t uuid; v jsonb; w jsonb; x jsonb; y jsonb; end_at timestamptz:=now()-interval '1 day';
  primary_scope text; secret text:='peer-record';
begin
  if has_function_privilege('authenticated','public.review_job_context(uuid,uuid)','execute')
     or has_function_privilege('anon','public.review_job_cross_domain_enrichment(uuid,uuid)','execute')
     or not has_function_privilege('service_role','public.review_job_context(uuid,uuid)','execute')
     or not has_function_privilege('service_role','public.review_job_cross_domain_enrichment(uuid,uuid)','execute') then
    raise exception 'unexpected review privileges';
  end if;
  insert into auth.users(id) values(a),(b);
  insert into public.relationships(id,created_by,name,type) values(r,a,'qa29a','friend'),(r2,a,'qa29b','friend');
  insert into public.relationship_members(relationship_id,user_id) values(r,a),(r,b),(r2,a);
  update public.ai_permissions set enabled=true,auto_enabled=true,processing_since=end_at-interval '28 days'
    where owner_id=a and scope in ('memo','emotion');
  if (select count(*) from public.ai_permissions where owner_id=a and auto_enabled)<>2
    then raise exception 'missing grants'; end if;
  insert into public.personal_items(owner_id,kind,content,created_at,updated_at,completed_at,due_at)
    values(a,'todo',repeat('m',160)||'corrected memo'||repeat('m',160),end_at-interval '20 days',end_at-interval '1 minute',
           end_at-interval '1 minute',end_at::date);
  insert into public.personal_items(owner_id,kind,content,created_at,updated_at)
    select a,'memo',repeat('memo',8)||i,end_at-interval '7 days',end_at-interval '3 days'
      from generate_series(1,3)i;
  insert into public.private_notes(owner_id,relationship_id,content,mood,created_at,updated_at) values
    (a,r,repeat('e',250)||'corrected emotion'||repeat('e',253),'平静',end_at-interval '18 days',end_at-interval '1 minute'),
    (a,r2,'space two emotion','疲倦',end_at-interval '2 days',end_at-interval '2 days'),
    (a,r,'space one emotion','疲倦',end_at-interval '3 days',end_at-interval '3 days'),
    (a,r,'space one another','疲倦',end_at-interval '4 days',end_at-interval '4 days'),
    (a,r,'outside window','平静',end_at,end_at),
    (a,r,'prior grant','平静',end_at-interval '29 days',end_at-interval '2 minutes'),
    (b,r,secret,'平静',end_at-interval '2 minutes',end_at-interval '2 minutes');
  foreach primary_scope in array array['memo','emotion'] loop
    insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until)
      select a,primary_scope,version,end_at-interval '14 days',end_at,'running',gen_random_uuid(),now()+interval '5 minutes'
      from public.ai_permissions where owner_id=a and scope=primary_scope returning id,lease_token into j,t;
    v:=public.review_job_context(j,t);
    w:=public.review_job_cross_domain_enrichment(j,t);
    if (v->'gate'->>'eligible')::boolean is not true or jsonb_array_length(v->'records')<>4
       or jsonb_array_length(w->'companion_records')<>4 or (v::text||w::text) ~ '(outside window|prior grant|peer-record)'
       or strpos(w::text,r::text)>0 or strpos(w::text,r2::text)>0 then
      raise exception 'incorrect access scope';
    end if;
    x:=v->'records'->3;
    y:=w->'companion_records'->0;
    if (x->>'updated_at')::timestamptz is distinct from end_at-interval '1 minute'
       or (y->>'updated_at')::timestamptz is distinct from end_at-interval '1 minute' then
      raise exception 'wrong update timestamp';
    end if;
    if length(y->>'content')>520 or y->>'content' not like '%corrected %'
       or (primary_scope='memo' and y->>'content' is distinct from (repeat('e',250)||'corrected emotion'||repeat('e',253)))
       or (primary_scope='emotion' and y->>'content' is distinct from (repeat('m',160)||'corrected memo'||repeat('m',160))) then
      raise exception 'truncated correction';
    end if;
    if primary_scope='memo' then
      if y->>'space' is null or y->>'space' is distinct from w->'companion_records'->2->>'space'
         or y->>'space' is not distinct from w->'companion_records'->1->>'space' then
        raise exception 'missing space labels';
      end if;
    else
      x:=y;
    end if;
    if (x->>'completed_at')::timestamptz is distinct from end_at-interval '1 minute'
       or (x->>'due_at')::date is distinct from end_at::date then
      raise exception 'missing task dates';
    end if;
  end loop;
  update public.personal_items set content='late edit' where owner_id=a and kind='todo';
  begin
    perform public.review_job_cross_domain_enrichment(j,t);
    raise exception 'stale review accepted';
  exception when raise_exception then
    if sqlerrm <> 'STALE_CONTEXT' then raise; end if;
  end;
end $qa$;
rollback;
select '29 review dates, spaces, excerpts, grants and stale snapshots OK';
