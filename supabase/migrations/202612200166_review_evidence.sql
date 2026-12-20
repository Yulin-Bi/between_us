-- The existing window uses updated_at. Keep selection, grants and snapshots
-- untouched, and include the timestamps needed to interpret an older edit.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();

do $upgrade$
declare
  ddl text:=pg_get_functiondef('public.review_job_context(uuid,uuid)'::regprocedure);
  memo text:=$s$'created_at',p.created_at) body$s$;
  emotion text:=$s$'created_at',n.created_at)$s$;
begin
  if strpos(ddl,memo)=0 or strpos(ddl,emotion)=0 then
    raise exception 'Unexpected review record definitions';
  end if;
  ddl:=replace(ddl,memo,$s$'created_at',p.created_at,'updated_at',p.updated_at,'completed_at',p.completed_at) body$s$);
  ddl:=replace(ddl,emotion,$s$'created_at',n.created_at,'updated_at',n.updated_at)$s$);
  execute ddl;
end $upgrade$;

create or replace function public.review_job_cross_domain_enrichment(p_job uuid,p_token uuid)
returns jsonb language plpgsql volatile security definer set search_path='' as $$
declare j public.review_jobs; s private.review_input_snapshots; companion text; records jsonb; previous jsonb;
begin
  perform private.lock_ai_state();
  select * into j from public.review_jobs where id=p_job;
  select * into s from private.review_input_snapshots where job_id=p_job and token=p_token;
  if not found or private.review_snapshot_valid(j,s) is not true then raise exception 'STALE_CONTEXT';end if;
  companion:=case when j.scope='memo' then 'emotion' else 'memo' end;
  -- Keep the same 240-character cap, including late corrections. Companion
  -- space labels are local to this snapshot. Never return the relationship ID.
  select coalesce(jsonb_agg(case when companion='memo' then jsonb_build_object('kind',p.kind,
        'content',case when length(p.content)>240 then left(p.content,119)||'…'||right(p.content,120) else p.content end,
        'completed',p.completed_at is not null,'completed_at',p.completed_at,'due_at',p.due_at,
        'created_at',p.created_at,'updated_at',p.updated_at)
      else jsonb_build_object('mood',n.mood,
        'content',case when length(n.content)>240 then left(n.content,119)||'…'||right(n.content,120) else n.content end,
        'space',array_position(array(select jsonb_object_keys(s.memberships)),n.relationship_id::text)::text,
        'created_at',n.created_at,'updated_at',n.updated_at) end order by ord),'[]')
  into records from jsonb_array_elements(s.sources) with ordinality q(x,ord)
    left join public.private_notes n on x->>'table'='private_notes' and n.id=(x->>'id')::uuid and n.owner_id=j.owner_id
    left join public.personal_items p on x->>'table'='personal_items' and p.id=(x->>'id')::uuid and p.owner_id=j.owner_id
    where (companion='memo' and p.id is not null) or (companion='emotion' and n.id is not null);
  select coalesce(jsonb_agg(jsonb_build_object('title',r.title,'summary',left(r.summary,320),'advice',r.advice,
    'scope',r.scope,'period_start',r.period_start,'period_end',r.period_end) order by q.ord),'[]')
    into previous from unnest(s.previous_ids) with ordinality q(id,ord) join public.personal_reviews r on r.id=q.id;
  return jsonb_build_object('companion_scope',companion,'companion_allowed',s.permissions ? companion,
    'companion_records',records,'previous_reviews',previous);
end $$;
commit;
