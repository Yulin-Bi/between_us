-- Calendar queries keep the caller's RLS policies, including current space
-- membership and the per-scope review permission. No caller-supplied owner.
begin;
set local lock_timeout = '3s';

-- Life calendar spans spaces. The existing (owner_id, relationship_id,
-- created_at) index only bounds a month when a space is specified.
create index if not exists private_notes_owner_calendar
  on public.private_notes(owner_id, created_at);

create or replace function public.life_calendar_month(p_month date)
returns table(day date, total bigint, kinds text[])
language plpgsql stable security invoker set search_path = '' as $$
declare
  uid uuid := auth.uid();
  next_month date := (p_month + interval '1 month')::date;
  starts timestamptz := p_month::timestamp at time zone 'Asia/Shanghai';
  ends timestamptz := next_month::timestamp at time zone 'Asia/Shanghai';
begin
  if extract(day from p_month) is distinct from 1 then
    raise exception 'INVALID_MONTH' using errcode = '22023';
  end if;
  -- Split due and undated items so both ranges can use their own indexes.
  -- Never project content, review titles or source IDs into the month view.
  return query
    select e.event_day, count(*), array_agg(distinct e.kind order by e.kind)
    from (
      select i.due_at as event_day, i.kind
      from public.personal_items i
      where i.owner_id = uid and i.due_at >= p_month and i.due_at < next_month
      union all
      select (i.created_at at time zone 'Asia/Shanghai')::date, i.kind
      from public.personal_items i
      where i.owner_id = uid and i.due_at is null
        and i.created_at >= starts and i.created_at < ends
      union all
      select (n.created_at at time zone 'Asia/Shanghai')::date, 'emotion'
      from public.private_notes n
      where n.owner_id = uid and n.created_at >= starts and n.created_at < ends
      union all
      select (r.created_at at time zone 'Asia/Shanghai')::date, r.scope || '-review'
      from public.personal_reviews r
      where r.owner_id = uid and r.created_at >= starts and r.created_at < ends
    ) e
    group by e.event_day order by e.event_day;
end $$;

create or replace function public.life_calendar_day(
  p_day date, p_after jsonb default null, p_limit integer default 21
)
returns table(id uuid, kind text, title text, detail text, completed_at timestamptz)
language plpgsql stable security invoker set search_path = '' as $$
declare
  uid uuid := auth.uid();
  starts timestamptz := p_day::timestamp at time zone 'Asia/Shanghai';
  ends timestamptz := (p_day + 1)::timestamp at time zone 'Asia/Shanghai';
  after_id uuid := (p_after ->> 'id')::uuid;
  after_group integer := case p_after ->> 'kind'
    when 'todo' then 0 when 'memo-review' then 1 when 'emotion-review' then 1
    when 'memo' then 2 when 'emotion' then 3 end;
begin
  if p_after is not null and (after_group is null or after_id is null) then
    raise exception 'INVALID_CURSOR' using errcode = '22023';
  end if;
  -- Match the existing agenda order: todos, reviews, memos and notes.
  -- UUIDs are unique within each group (both review kinds share a table).
  return query
    select e.id, e.kind, e.title, e.detail, e.completed_at
    from (
      select 0 as grp, i.id, i.kind, i.content as title, null::text as detail, i.completed_at
      from public.personal_items i
      where i.owner_id = uid and i.due_at = p_day
      union all
      select case when i.kind = 'todo' then 0 else 2 end, i.id, i.kind, i.content, null, i.completed_at
      from public.personal_items i
      where i.owner_id = uid and i.due_at is null
        and i.created_at >= starts and i.created_at < ends
      union all
      select 1, r.id, r.scope || '-review', r.title, r.advice, null
      from public.personal_reviews r
      where r.owner_id = uid and r.created_at >= starts and r.created_at < ends
      union all
      select 3, n.id, 'emotion', n.content, null, null
      from public.private_notes n
      where n.owner_id = uid and n.created_at >= starts and n.created_at < ends
    ) e
    where p_after is null or (e.grp, e.id) > (after_group, after_id)
    order by e.grp, e.id
    limit greatest(1, least(coalesce(p_limit, 21), 21));
end $$;

create or replace function public.calendar_active_days(
  p_source text, p_month date, p_relationship_id uuid default null, p_filter text default null
)
returns table(day date)
language plpgsql stable security invoker set search_path = '' as $$
declare
  uid uuid := auth.uid();
  next_month date := (p_month + interval '1 month')::date;
  starts timestamptz := p_month::timestamp at time zone 'Asia/Shanghai';
  ends timestamptz := next_month::timestamp at time zone 'Asia/Shanghai';
begin
  if extract(day from p_month) is distinct from 1 then
    raise exception 'INVALID_MONTH' using errcode = '22023';
  end if;
  if p_source in ('memo', 'todo') then
    -- The memo page filters todos by creation OR due date. Unlike the life
    -- calendar, it deliberately marks both days, including across months.
    return query
      select (i.created_at at time zone 'Asia/Shanghai')::date
      from public.personal_items i
      where i.owner_id = uid and i.kind = p_source
        and i.created_at >= starts and i.created_at < ends
      union
      select i.due_at from public.personal_items i
      where p_source = 'todo' and i.owner_id = uid and i.kind = 'todo'
        and i.due_at >= p_month and i.due_at < next_month
      order by 1;
  elsif p_source = 'notes' and p_relationship_id is not null then
    return query
      select distinct (n.created_at at time zone 'Asia/Shanghai')::date
      from public.private_notes n
      where n.owner_id = uid and n.relationship_id = p_relationship_id
        and n.created_at >= starts and n.created_at < ends
      order by 1;
  elsif p_source = 'cards' and p_relationship_id is not null
        and p_filter in ('sent', 'received', 'all') then
    return query
      select distinct (c.created_at at time zone 'Asia/Shanghai')::date
      from public.relationship_wish_cards c
      where c.relationship_id = p_relationship_id and c.created_at >= starts and c.created_at < ends
        and ((p_filter in ('all', 'sent') and c.sender_id = uid)
          or (p_filter in ('all', 'received') and c.recipient_id = uid))
      order by 1;
  elsif p_source = 'advice' then
    return query
      select distinct (a.created_at at time zone 'Asia/Shanghai')::date
      from public.relationship_advice a
      where a.target_user_id = uid and a.accepted
        and a.created_at >= starts and a.created_at < ends
      order by 1;
  else
    raise exception 'INVALID_CALENDAR_FILTER' using errcode = '22023';
  end if;
end $$;

revoke all on function public.life_calendar_month(date),
  public.life_calendar_day(date,jsonb,integer),
  public.calendar_active_days(text,date,uuid,text) from public, anon, authenticated, service_role;
grant execute on function public.life_calendar_month(date),
  public.life_calendar_day(date,jsonb,integer),
  public.calendar_active_days(text,date,uuid,text) to authenticated;
notify pgrst, 'reload schema';
commit;
