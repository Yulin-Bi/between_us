-- 117. Proposals keep their suggested steps in tasks_json. Since 018 a
-- confirmed negotiation is itself the agreement and creates no checkboxes.
begin;
set local lock_timeout='5s';
set local row_security=off;
select private.lock_ai_state();
lock table public.shared_tasks in access exclusive mode;

-- Preserve the existing action implementation and its grants. Fail closed if
-- the recorded 019 body (renamed in 047) or existing data differs from expected.
do $guard$
declare
  target regprocedure := 'private.negotiation_action_pre_p3(text,jsonb)'::regprocedure;
  ddl text;
  old_branch constant text := replace($old$  if action='task' then
    select relationship_id into rid from public.shared_tasks where id=(payload->>'taskId')::uuid;
    if not private.is_member(rid) then raise exception 'FORBIDDEN'; end if;
    update public.shared_tasks set status=payload->>'status' where id=(payload->>'taskId')::uuid;
    return '{}'::jsonb;
  end if;$old$,chr(13),'');
begin
  if exists (select from public.shared_tasks) then
    raise exception 'RETIRED_TABLE_HAS_DATA: preserve and review public.shared_tasks before proceeding';
  end if;
  ddl := replace(pg_get_functiondef(target),chr(13),'');
  if strpos(ddl,old_branch)=0 then
    raise exception 'Unexpected definition for %', target;
  end if;
  execute replace(ddl,old_branch,$new$  if action not in ('join','draft','approve','revoke','cancel','vote') then
    raise exception 'INVALID_ACTION';
  end if;$new$);
end $guard$;

-- Explicit names keep the JSON keys stable after removal of the first union arm.
create or replace function public.list_relationship_agreements(
  p_relationship uuid, p_filter text default 'ongoing', p_before_at timestamptz default null,
  p_before_origin text default null, p_before_id uuid default null, p_limit integer default 31
) returns jsonb language sql stable security invoker set search_path='' as $$
  with agreements(id,title,origin,created_at,done,mine,peer,card_id,negotiation_id) as not materialized (
    select a.id,a.title,'card',a.created_at,a.sender_done and a.recipient_done,
      case when c.sender_id=auth.uid() then a.sender_done when c.recipient_id=auth.uid() then a.recipient_done end,
      case when c.sender_id=auth.uid() then a.recipient_done when c.recipient_id=auth.uid() then a.sender_done end,
      a.card_id,null::uuid
    from public.lightweight_agreements a join public.relationship_wish_cards c
      on c.id=a.card_id and c.relationship_id=a.relationship_id where a.relationship_id=p_relationship
    union all
    select n.id,'完成了关于「'||n.topic||'」的协商','negotiation',n.created_at,true,null::boolean,null::boolean,null::uuid,n.id
    from public.negotiations n where n.relationship_id=p_relationship and n.status='AGREED'
  ), page as (
    select * from agreements
    where (p_filter='all' or (p_filter='negotiation' and origin='negotiation')
      or (p_filter='done' and done and origin<>'negotiation') or (p_filter='ongoing' and not done))
      and (p_before_at is null or (created_at,origin,id)<(p_before_at,p_before_origin,p_before_id))
    order by created_at desc,origin desc,id desc
    limit greatest(1,least(coalesce(p_limit,31),101))
  )
  select jsonb_build_object(
    'clock',case when p_before_at is null then public.agenda_clock(p_relationship) end,
    'items',coalesce((select jsonb_agg(to_jsonb(page) order by created_at desc,origin desc,id desc) from page),'[]'::jsonb),
    'counts',case when p_before_at is null then (
      select jsonb_build_object('ongoing',count(*) filter(where not done),
        'done',count(*) filter(where done and origin<>'negotiation'),
        'negotiation',count(*) filter(where origin='negotiation')) from agreements
    ) end
  );
$$;

do $check$
begin
  if exists (select from pg_proc
              where pronamespace in ('public'::regnamespace,'private'::regnamespace)
                and prosrc ~* '\mshared_tasks\M') then
    raise exception 'Retired table is still used by a database function';
  end if;
end $check$;
drop table public.shared_tasks restrict;
notify pgrst,'reload schema';
commit;
