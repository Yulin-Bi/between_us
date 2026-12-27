begin;
set local lock_timeout = '3s';

create or replace function public.drift_pick_bottle()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz;
  today_d date;
  st public.drift_user_state;
  chosen_id uuid;
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;

  st := private.reconcile_drift_user(uid, clock_timestamp());
  -- A deletion request may have committed while waiting for the user row.
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;
  -- The per-user lock can be acquired on a different Shanghai day.
  now_ts := clock_timestamp();
  today_d := private.shanghai_today(now_ts);
  if st.cooldown_until is not null and st.cooldown_until > now_ts then
    raise exception 'COOLDOWN_ACTIVE';
  end if;

  if exists (
    select 1 from public.drift_bottles where picker_id = uid and status = 'pending'
  ) then
    raise exception 'PENDING_BOTTLE_EXISTS';
  end if;

  if st.last_pick_date is not null and st.last_pick_date >= today_d then
    raise exception 'DAILY_PICK_LIMIT';
  end if;

  -- Read the deletion queue once per draw, including when the queue is empty.
  -- Keep the random draw over every eligible row. Only the ID needs sorting.
  with deleting as materialized (
    select user_id from public.deletion_requests
  )
  select id into chosen_id
  from public.drift_bottles
  where status = 'floating'
    and sender_id <> uid
    and not exists (select 1 from deleting dr where dr.user_id = sender_id)
  order by random()
  limit 1
  for update skip locked;

  if not found then
    raise exception 'SEA_EMPTY';
  end if;

  update public.drift_bottles
  set status = 'pending',
      picker_id = uid,
      pick_id = gen_random_uuid(),
      picker_alias = private.random_drift_alias(),
      picked_at = now_ts,
      deadline_at = now_ts + interval '24 hours'
  where id = chosen_id
  returning * into b;

  update public.drift_user_state
  set last_pick_date = today_d,
      updated_at = now_ts
  where user_id = uid;

  return jsonb_build_object(
    'id', b.id, 'pickId', b.pick_id,
    'mood', b.mood,
    'body', b.body,
    'createdAt', (extract(epoch from b.created_at) * 1000)::bigint,
    'pickedAt', (extract(epoch from b.picked_at) * 1000)::bigint,
    'deadlineAt', (extract(epoch from b.deadline_at) * 1000)::bigint,
    'status', b.status,
    'alias', b.sender_alias
  );
end;
$$;

commit;
