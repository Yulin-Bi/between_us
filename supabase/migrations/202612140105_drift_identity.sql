-- Bind a pending operation to a single pickup, including releases and re-picks
-- of the same physical bottle by the same user in one transaction.
begin;

alter table public.drift_bottles add column pick_id uuid;
update public.drift_bottles set pick_id = gen_random_uuid() where status = 'pending';

drop function public.drift_reply_bottle(uuid,text,text),
  public.drift_release_bottle(uuid), public.drift_report_bottle(uuid);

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
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if exists (select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'ACCOUNT_DELETING';
  end if;

  st := private.reconcile_drift_user(uid, clock_timestamp());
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

  select * into b
  from public.drift_bottles
  where status = 'floating'
    and sender_id <> uid
    and not exists (select 1 from public.deletion_requests dr where dr.user_id = sender_id)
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
  where id = b.id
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

create or replace function public.drift_reply_bottle(
  p_bottle_id uuid,
  p_pick_id uuid,
  p_body text,
  p_seal text default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := clock_timestamp();
  cleaned text := trim(coalesce(p_body, ''));
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if char_length(cleaned) < 1 or char_length(cleaned) > 500 then
    raise exception 'INVALID_REPLY_BODY';
  end if;

  perform private.reconcile_drift_user(uid, now_ts);

  select * into b
  from public.drift_bottles
  where id = p_bottle_id and picker_id = uid and pick_id = p_pick_id and status = 'pending'
  for update;

  if not found then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;

  now_ts := clock_timestamp();
  if b.deadline_at is null or b.deadline_at <= now_ts then
    perform private.reconcile_drift_user(uid, now_ts);
    raise exception 'BOTTLE_EXPIRED';
  end if;

  update public.drift_bottles
  set status = 'replied',
      reply_seal = nullif(trim(coalesce(p_seal, '')), ''),
      reply_body = cleaned,
      replied_at = now_ts,
      echo_read_at = null
  where id = b.id
  returning * into b;

  return jsonb_build_object(
    'id', b.id,
    'status', b.status,
    'replySeal', b.reply_seal,
    'replyBody', b.reply_body,
    'repliedAt', (extract(epoch from b.replied_at) * 1000)::bigint
  );
end;
$$;

create or replace function public.drift_release_bottle(p_bottle_id uuid, p_pick_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  now_ts timestamptz := clock_timestamp();
  today_d date;
  b public.drift_bottles;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  perform private.reconcile_drift_user(uid, now_ts);

  select * into b
  from public.drift_bottles
  where id = p_bottle_id and picker_id = uid and pick_id = p_pick_id and status = 'pending'
  for update;

  if not found then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;

  now_ts := clock_timestamp();
  today_d := private.shanghai_today(now_ts);
  if b.picked_at is null or now_ts - b.picked_at >= interval '5 minutes' then
    raise exception 'RELEASE_WINDOW_CLOSED';
  end if;

  update public.drift_bottles
  set status = 'floating',
      picker_id = null,
      pick_id = null,
      picker_alias = null,
      picked_at = null,
      deadline_at = null
  where id = b.id;

  update public.drift_user_state
  set last_pick_date = case when last_pick_date = today_d then null else last_pick_date end,
      updated_at = now_ts
  where user_id = uid;
end;
$$;

create or replace function public.drift_report_bottle(p_bottle_id uuid, p_pick_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  affected int;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;

  perform private.reconcile_drift_user(uid, clock_timestamp());
  update public.drift_bottles
  set status = 'reported'
  where id = p_bottle_id
    and picker_id = uid and pick_id = p_pick_id
    and status = 'pending' and deadline_at > clock_timestamp();

  get diagnostics affected = row_count;
  if affected = 0 then
    raise exception 'BOTTLE_NOT_PENDING';
  end if;
end;
$$;

-- The state RPC reconciles and locks this user's pending pickup first.
alter function public.drift_get_state() rename to drift_state_with_history;
alter function public.drift_state_with_history() set schema private;
revoke all on function private.drift_state_with_history() from public,anon,authenticated,service_role;

create function public.drift_get_state() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  result jsonb := private.drift_state_with_history();
  pickup uuid;
begin
  if result #>> '{activeBottle,id}' is not null then
    select pick_id into strict pickup from public.drift_bottles
    where picker_id = auth.uid() and status = 'pending'
      and id = (result #>> '{activeBottle,id}')::uuid;
    result := jsonb_set(result, '{activeBottle,pickId}', to_jsonb(pickup));
  end if;
  return result;
end;
$$;

revoke all on function public.drift_get_state(), public.drift_reply_bottle(uuid,uuid,text,text),
  public.drift_release_bottle(uuid,uuid), public.drift_report_bottle(uuid,uuid)
  from public,anon,authenticated,service_role;
grant execute on function public.drift_get_state(), public.drift_reply_bottle(uuid,uuid,text,text),
  public.drift_release_bottle(uuid,uuid), public.drift_report_bottle(uuid,uuid) to authenticated;

commit;
