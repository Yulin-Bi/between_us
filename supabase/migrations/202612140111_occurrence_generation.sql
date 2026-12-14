-- 111. One issuance per todo. Removing a future item must not reset its parent.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();
alter table public.personal_items drop constraint personal_items_next_occurrence_id_fkey;
alter table public.personal_items rename column next_occurrence_id to next_occurrence_generated;
alter table public.personal_items
  alter column next_occurrence_generated type boolean using (next_occurrence_generated is not null),
  alter column next_occurrence_generated set default false,
  alter column next_occurrence_generated set not null;
comment on column public.personal_items.next_occurrence_generated is
  'The next occurrence was issued once, even if the user subsequently deleted it.';

create or replace function public.toggle_personal_todo(p_item_id uuid,p_done boolean)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uid uuid := auth.uid();
  cur public.personal_items;
  child public.personal_items;
  done boolean := coalesce(p_done,false);
  spawn boolean := false;
  today date := (now() at time zone 'Asia/Shanghai')::date;
begin
  if uid is null then raise exception 'UNAUTHORIZED'; end if;
  if p_item_id is null then raise exception 'INVALID_ITEM'; end if;
  perform private.lock_ai_state();
  select * into cur from public.personal_items
    where id=p_item_id and owner_id=uid and kind='todo' for update;
  if not found then raise exception 'NOT_FOUND'; end if;

  -- Identical retries must not touch updated_at or invalidate model sources.
  if done <> (cur.completed_at is not null) then
    spawn := done and cur.repeat_rule is not null and not cur.next_occurrence_generated;
    update public.personal_items
       set completed_at=case when done then now() end,
           next_occurrence_generated=cur.next_occurrence_generated or spawn
     where id=p_item_id returning * into cur;
    if spawn then
      insert into public.personal_items(owner_id,kind,content,due_at,repeat_rule,ai_opt_in)
      values(uid,'todo',cur.content,greatest(cur.due_at,today)
             + case when cur.repeat_rule='daily' then 1 else 7 end, cur.repeat_rule,false)
      returning * into child;
    end if;
  end if;
  return jsonb_build_object(
    'item',jsonb_build_object(
      'id',cur.id,'kind',cur.kind,'content',cur.content,'due_at',cur.due_at,
      'completed_at',cur.completed_at,'repeat_rule',cur.repeat_rule,'ai_opt_in',cur.ai_opt_in,
      'created_at',cur.created_at,'updated_at',cur.updated_at),
    'spawned',case when spawn then jsonb_build_object(
      'id',child.id,'kind',child.kind,'content',child.content,'due_at',child.due_at,
      'completed_at',child.completed_at,'repeat_rule',child.repeat_rule,'ai_opt_in',child.ai_opt_in,
      'created_at',child.created_at,'updated_at',child.updated_at) end
  );
end $$;
notify pgrst,'reload schema';
commit;
