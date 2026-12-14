-- A new personal source has no earlier derivatives. Give its owner the
-- same ordering as a chat turn, with the shared side of the revocation gate.
-- Edits, deletes, membership and consent mutations still take it exclusively.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

create function private.personal_insert_gate() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if current_setting('role', true) = 'authenticated' or session_user = 'authenticated' then
    -- Always acquire the global gate before the per-user deletion fence.
    -- An upsert's BEFORE UPDATE statement gate has already taken the
    -- exclusive side before this row trigger. No lock promotion is needed.
    perform private.lock_chat_owner(auth.uid());
    if private.check_request_identity() is distinct from new.owner_id then
      raise exception 'ACCOUNT_CHANGED';
    end if;
    -- The outer INSERT's RLS snapshot can predate a wait on a member
    -- removal. Read again inside this volatile trigger after the wait.
    if tg_table_name = 'private_notes' then
      if private.is_member(new.relationship_id) is not true then
        raise exception 'FORBIDDEN';
      end if;
    end if;
  else
    -- Bulk imports and maintenance may write across multiple owners.
    perform private.lock_ai_state();
  end if;
  return new;
end $$;
revoke all on function private.personal_insert_gate() from public, anon, authenticated, service_role;

do $gates$
declare
  item record;
begin
  for item in select * from (values
      ('public.private_notes'::regclass, 'ai_state_gate'),
      ('public.personal_items'::regclass, 'item_gate')
    ) names(target, gate_name)
  loop
    if (select count(*) from pg_trigger where tgrelid=item.target
          and tgtype=30 and tgenabled='O' and not tgisinternal
          and ((tgname=item.gate_name and tgfoid='private.ai_write_gate()'::regprocedure)
            or (tgname='zz_guard_account_write' and tgfoid='private.guard_account_write()'::regprocedure))) <> 2
    then raise exception 'Unexpected personal gate configuration on %', item.target;
    end if;
    execute format('drop trigger %I on %s', item.gate_name, item.target);
    execute format('drop trigger zz_guard_account_write on %s', item.target);
    execute format('create trigger %I before update or delete on %s
                    for each statement execute function private.ai_write_gate()', item.gate_name, item.target);
    execute format('create trigger zz_guard_account_write before update or delete on %s
                    for each statement execute function private.guard_account_write()', item.target);
    -- Precedes the source revision check. Also runs on INSERT ... DO NOTHING.
    execute format('create trigger aa_personal_insert_gate before insert on %s
                    for each row execute function private.personal_insert_gate()', item.target);
  end loop;
end $gates$;

-- These two operations only validate / read existing memory. Writers that
-- can change its validity always use the exclusive side. Preserve the prior
-- validation bodies, signatures, security configuration and grants.
do $readers$
declare
  fn regprocedure;
  body text;
begin
  foreach fn in array array['public.get_memory_sources(uuid)'::regprocedure,
                            'public.verify_confirmed_memory_versions(jsonb)'::regprocedure]
  loop
    body := pg_get_functiondef(fn);
    if strpos(body,'perform private.lock_ai_state();')=0 then
      raise exception 'Expected memory gate in %',fn;
    end if;
    execute replace(body, 'perform private.lock_ai_state();',
       'perform pg_catalog.pg_advisory_xact_lock_shared(1429627981,0);');
  end loop;
end $readers$;

notify pgrst,'reload schema';
commit;
