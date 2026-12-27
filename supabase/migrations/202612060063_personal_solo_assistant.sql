-- Pure personal solo assistant: completely isolated from relationship spaces.
-- No relationship_id column; owner-only RLS; audited RPC lifecycle matching P2 chat recovery.
begin;

create table public.personal_chat_threads (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users on delete cascade,
  created_at timestamptz not null default clock_timestamp()
);

create index personal_chat_threads_owner_created_idx
  on public.personal_chat_threads(owner_id, created_at desc);

alter table public.personal_chat_threads enable row level security;
revoke all on public.personal_chat_threads from public, anon, authenticated;
grant select on public.personal_chat_threads to authenticated;

create policy personal_chat_threads_owner_select
  on public.personal_chat_threads
  for select
  to authenticated
  using (owner_id = auth.uid());

create table public.personal_chat_messages (
  id uuid primary key default gen_random_uuid(),
  thread_id uuid not null references public.personal_chat_threads(id) on delete cascade,
  owner_id uuid not null references auth.users on delete cascade,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  created_at timestamptz not null default clock_timestamp()
);

create index personal_chat_messages_owner_thread_created_idx
  on public.personal_chat_messages(owner_id, thread_id, created_at desc);

alter table public.personal_chat_messages enable row level security;
revoke all on public.personal_chat_messages from public, anon, authenticated;
grant select on public.personal_chat_messages to authenticated;

create policy personal_chat_messages_owner_select
  on public.personal_chat_messages
  for select
  to authenticated
  using (owner_id = auth.uid());

create table private.solo_chat_requests (
  owner_id uuid not null references auth.users on delete cascade,
  request_id uuid not null,
  input_thread uuid,
  input_hash text,
  status text not null default 'running'
    check (status in ('running', 'completed', 'failed', 'cancelled')),
  mode text not null default 'stream'
    check (mode in ('stream', 'buffered')),
  token uuid,
  lease_until timestamptz not null,
  result_thread uuid references public.personal_chat_threads on delete set null deferrable initially deferred,
  result_user uuid references public.personal_chat_messages on delete set null deferrable initially deferred,
  result_assistant uuid references public.personal_chat_messages on delete set null deferrable initially deferred,
  error_code text,
  created_at timestamptz not null default clock_timestamp(),
  primary key (owner_id, request_id)
);

alter table private.solo_chat_requests enable row level security;
revoke all on private.solo_chat_requests from public, anon, authenticated, service_role;

create function private.solo_chat_input_hash(p_thread uuid, p_message text)
returns text
language sql
immutable
set search_path = ''
as $$
  select encode(sha256(convert_to(jsonb_build_array(p_thread, p_message)::text, 'UTF8')), 'hex');
$$;

create function private.solo_chat_request_result(p_owner uuid, p_request uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
stable
as $$
declare
  r private.solo_chat_requests;
  answer text;
  message text;
begin
  select * into r
  from private.solo_chat_requests
  where owner_id = p_owner and request_id = p_request;
  if not found then
    return jsonb_build_object('status', 'missing');
  end if;
  if r.status = 'completed' then
    select content into answer
    from public.personal_chat_messages
    where id = r.result_assistant and owner_id = p_owner and role = 'assistant';
    select content into message
    from public.personal_chat_messages
    where id = r.result_user and owner_id = p_owner and role = 'user';
    if answer is null or message is null or r.result_thread is null then
      return jsonb_build_object('status', 'unavailable', 'mode', r.mode);
    end if;
    return jsonb_build_object(
      'status', 'completed',
      'mode', r.mode,
      'threadId', r.result_thread,
      'answer', answer,
      'message', message,
      'userMessageId', r.result_user,
      'assistantMessageId', r.result_assistant
    );
  end if;
  return jsonb_build_object('status', r.status, 'mode', r.mode, 'code', r.error_code);
end;
$$;

create function public.solo_chat_threads_overview()
returns table (
  thread_id uuid,
  created_at timestamptz,
  message_count bigint,
  title text,
  last_message text
)
language sql
stable
security definer
set search_path = ''
as $$
  select
    t.id as thread_id,
    t.created_at,
    count(m.id) as message_count,
    left((array_agg(m.content order by m.created_at asc) filter (where m.role = 'user'))[1], 80) as title,
    left((array_agg(m.content order by m.created_at desc))[1], 80) as last_message
  from public.personal_chat_threads t
  left join public.personal_chat_messages m
    on m.thread_id = t.id
   and m.owner_id = t.owner_id
  where t.owner_id = auth.uid()
  group by t.id, t.created_at
  order by t.created_at desc
  limit 30;
$$;

create function public.delete_solo_chat_thread(p_thread uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  if auth.uid() is null then
    raise exception 'FORBIDDEN';
  end if;
  delete from public.personal_chat_threads
  where id = p_thread and owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed > 0;
end;
$$;

create function public.delete_all_solo_chat_threads()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  removed integer;
begin
  if auth.uid() is null then
    raise exception 'FORBIDDEN';
  end if;
  delete from public.personal_chat_threads
  where owner_id = auth.uid();
  get diagnostics removed = row_count;
  return removed;
end;
$$;

create function public.solo_chat_request_status(p_request uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
begin
  perform private.lock_ai_state();
  if uid is null or exists(select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  update private.solo_chat_requests
  set status = 'failed', token = null, error_code = 'REQUEST_EXPIRED'
  where owner_id = uid
    and request_id = p_request
    and status = 'running'
    and lease_until <= clock_timestamp();
  return private.solo_chat_request_result(uid, p_request);
end;
$$;

create function public.begin_solo_chat_request(
  p_request uuid,
  p_thread uuid,
  p_message text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  r private.solo_chat_requests;
  until_at timestamptz := clock_timestamp() + interval '2 minutes';
begin
  perform private.lock_ai_state();
  if uid is null
     or p_request is null
     or p_message is null
     or length(btrim(p_message)) not between 1 and 2000
     or exists(select 1 from public.deletion_requests where user_id = uid) then
    raise exception 'FORBIDDEN';
  end if;
  if p_thread is not null and not exists(
    select 1 from public.personal_chat_threads
    where id = p_thread and owner_id = uid
  ) then
    raise exception 'FORBIDDEN';
  end if;

  select * into r
  from private.solo_chat_requests
  where owner_id = uid and request_id = p_request;
  if found then
    if r.input_hash is not null and (
      r.input_thread is distinct from p_thread
      or r.input_hash <> private.solo_chat_input_hash(p_thread, p_message)
    ) then
      raise exception 'REQUEST_MISMATCH';
    end if;
    return public.solo_chat_request_status(p_request) || jsonb_build_object('claimed', false);
  end if;

  perform private.charge_ai();
  insert into private.solo_chat_requests(
    owner_id, request_id, input_thread, input_hash, mode, token, lease_until
  )
  values (
    uid,
    p_request,
    p_thread,
    private.solo_chat_input_hash(p_thread, p_message),
    'stream',
    gen_random_uuid(),
    until_at
  )
  returning * into r;

  return jsonb_build_object(
    'status', 'running',
    'claimed', true,
    'mode', r.mode,
    'token', r.token
  );
end;
$$;

create function public.solo_chat_request_context(
  p_owner uuid,
  p_request uuid,
  p_token uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r private.solo_chat_requests;
  history jsonb := '[]';
  pref_memories jsonb := '[]';
  inferred_memories jsonb := '[]';
begin
  perform private.lock_ai_state();
  select * into r
  from private.solo_chat_requests
  where owner_id = p_owner
    and request_id = p_request
    and token = p_token
    and status = 'running'
    and lease_until > clock_timestamp();
  if not found then
    raise exception 'FORBIDDEN';
  end if;
  if exists(select 1 from public.deletion_requests where user_id = p_owner) then
    raise exception 'STALE_CONTEXT';
  end if;

  if r.input_thread is not null then
    select coalesce(
      jsonb_agg(jsonb_build_object('role', m.role, 'content', m.content) order by m.created_at, m.id),
      '[]'
    )
    into history
    from (
      select id, role, content, created_at
      from public.personal_chat_messages
      where thread_id = r.input_thread and owner_id = p_owner
      order by created_at desc, id desc
      limit 24
    ) m;
  end if;

  -- Strictly pure personal memories: scope_type = 'personal' AND relationship_id IS NULL.
  -- Never reads shared space memories or relationship-scoped emotion memories.
  if exists(
    select 1 from private.memory_consents
    where owner_id = p_owner and purpose = 'profile_memory' and relationship_id is null and enabled
  ) then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', m.id,
          'version', m.version,
          'field', e.field,
          'kind', 'preference',
          'content', m.content,
          'updated_at', m.updated_at
        ) order by e.field
      ),
      '[]'
    )
    into pref_memories
    from private.memory_units m
    join private.memory_sources ms
      on ms.memory_id = m.id and ms.source_table = 'profile_entries'
    join private.profile_entries e
      on e.id = ms.source_id
    where m.owner_id = p_owner
      and m.scope_type = 'personal'
      and m.relationship_id is null
      and m.confirmation_state = 'confirmed'
      and private.memory_unit_valid(m.id);
  end if;

  if exists(
    select 1 from private.memory_consents
    where owner_id = p_owner and purpose = 'source_memory' and enabled
  ) then
    select coalesce(
      jsonb_agg(
        jsonb_build_object(
          'id', m.id,
          'version', m.version,
          'field', 'inferred',
          'kind', m.memory_type,
          'content', m.content,
          'updated_at', m.updated_at
        )
      ),
      '[]'
    )
    into inferred_memories
    from (
      select m.id, m.version, m.memory_type, m.content, m.updated_at
      from private.memory_units m
      where m.owner_id = p_owner
        and m.scope_type = 'personal'
        and m.relationship_id is null
        and m.confirmation_state = 'confirmed'
        and private.memory_unit_valid(m.id)
        and not exists(
          select 1 from private.memory_sources ms
          where ms.memory_id = m.id and ms.source_table = 'profile_entries'
        )
      order by m.updated_at desc, m.id
      limit 12
    ) m;
  end if;

  return jsonb_build_object(
    'history', history,
    'confirmed_memories', pref_memories || inferred_memories,
    'mode', r.mode
  );
end;
$$;

create function public.finish_solo_chat_request(
  p_owner uuid,
  p_request uuid,
  p_token uuid,
  p_message text,
  p_answer text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  r private.solo_chat_requests;
  tid uuid;
  uid_msg uuid;
  aid_msg uuid;
begin
  perform private.lock_ai_state();
  select * into r
  from private.solo_chat_requests
  where owner_id = p_owner and request_id = p_request
  for update;
  if not found or r.token is distinct from p_token then
    raise exception 'FORBIDDEN';
  end if;
  if r.status = 'completed' then
    return private.solo_chat_request_result(p_owner, p_request);
  end if;
  if r.status <> 'running'
     or r.lease_until <= clock_timestamp()
     or r.input_hash <> private.solo_chat_input_hash(r.input_thread, p_message) then
    raise exception 'STALE_CONTEXT';
  end if;

  tid := r.input_thread;
  if tid is null then
    insert into public.personal_chat_threads(owner_id)
    values (p_owner)
    returning id into tid;
  end if;

  insert into public.personal_chat_messages(thread_id, owner_id, role, content)
  values (tid, p_owner, 'user', btrim(p_message))
  returning id into uid_msg;

  insert into public.personal_chat_messages(thread_id, owner_id, role, content)
  values (tid, p_owner, 'assistant', btrim(p_answer))
  returning id into aid_msg;

  update private.solo_chat_requests
  set status = 'completed',
      result_thread = tid,
      result_user = uid_msg,
      result_assistant = aid_msg
  where owner_id = p_owner and request_id = p_request;

  return private.solo_chat_request_result(p_owner, p_request);
end;
$$;

create function public.fail_solo_chat_request(
  p_owner uuid,
  p_request uuid,
  p_token uuid,
  p_code text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();
  update private.solo_chat_requests
  set status = case when p_code = 'CANCELLED' then 'cancelled' else 'failed' end,
      token = null,
      error_code = case
        when p_code in ('CANCELLED', 'STALE_CONTEXT', 'MODEL_UNAVAILABLE', 'MODEL_NOT_CONFIGURED', 'RATE_LIMITED', 'FORBIDDEN')
        then p_code
        else 'MODEL_UNAVAILABLE'
      end
  where owner_id = p_owner
    and request_id = p_request
    and token = p_token
    and status = 'running';
end;
$$;

create function public.cancel_solo_chat_request(p_request uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();
  perform public.solo_chat_request_status(p_request);
  insert into private.solo_chat_requests(owner_id, request_id, status, mode, lease_until, error_code)
  values (auth.uid(), p_request, 'cancelled', 'stream', clock_timestamp(), 'CANCELLED')
  on conflict (owner_id, request_id) do nothing;
  update private.solo_chat_requests
  set status = 'cancelled', token = null, error_code = 'CANCELLED'
  where owner_id = auth.uid() and request_id = p_request and status = 'running';
  return private.solo_chat_request_result(auth.uid(), p_request);
end;
$$;

create function private.cancel_processing_solo_chats()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update private.solo_chat_requests
  set status = 'cancelled', token = null, error_code = 'STALE_CONTEXT'
  where owner_id = new.user_id and status = 'running';
  return null;
end;
$$;

create trigger cancel_processing_solo_chats
  after insert or update on private.processing_epochs
  for each row execute function private.cancel_processing_solo_chats();

alter function public.execute_account_deletion(uuid)
  rename to execute_account_deletion_before_solo;
alter function public.execute_account_deletion_before_solo(uuid)
  set schema private;

create function public.execute_account_deletion(p_user uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  perform private.lock_ai_state();
  delete from public.personal_chat_threads where owner_id = p_user;
  delete from private.solo_chat_requests where owner_id = p_user;
  perform private.execute_account_deletion_before_solo(p_user);
end;
$$;

revoke all on function
  private.solo_chat_input_hash(uuid, text),
  private.solo_chat_request_result(uuid, uuid),
  private.cancel_processing_solo_chats(),
  private.execute_account_deletion_before_solo(uuid)
from public, anon, authenticated, service_role;

revoke all on function
  public.solo_chat_threads_overview(),
  public.delete_solo_chat_thread(uuid),
  public.delete_all_solo_chat_threads(),
  public.solo_chat_request_status(uuid),
  public.begin_solo_chat_request(uuid, uuid, text),
  public.cancel_solo_chat_request(uuid)
from public, anon, service_role;

grant execute on function
  public.solo_chat_threads_overview(),
  public.delete_solo_chat_thread(uuid),
  public.delete_all_solo_chat_threads(),
  public.solo_chat_request_status(uuid),
  public.begin_solo_chat_request(uuid, uuid, text),
  public.cancel_solo_chat_request(uuid)
to authenticated;

revoke all on function
  public.solo_chat_request_context(uuid, uuid, uuid),
  public.finish_solo_chat_request(uuid, uuid, uuid, text, text),
  public.fail_solo_chat_request(uuid, uuid, uuid, text),
  public.execute_account_deletion(uuid)
from public, anon, authenticated;

grant execute on function
  public.solo_chat_request_context(uuid, uuid, uuid),
  public.finish_solo_chat_request(uuid, uuid, uuid, text, text),
  public.fail_solo_chat_request(uuid, uuid, uuid, text),
  public.execute_account_deletion(uuid)
to service_role;

commit;
