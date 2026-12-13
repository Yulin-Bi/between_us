-- =============================================================================
-- Migration 088: Personal Memo Search Support & Lightweight Recurring Todos
-- -----------------------------------------------------------------------------
-- 1. Adds `repeat_rule` ('daily' | 'weekly') and `next_occurrence_id` to
--    `public.personal_items` (only valid on `kind = 'todo'`).
-- 2. Grants column-level `insert(repeat_rule)` and `update(repeat_rule)` to
--    `authenticated` while keeping `next_occurrence_id` server-managed only.
-- 3. Adds `public.toggle_personal_todo(p_item_id uuid, p_done boolean)` RPC:
--    atomically marks a todo done/undone under `private.lock_ai_state()` + row
--    lock and, when completing a recurring todo for the first time
--    (`next_occurrence_id is null`), creates the next scheduled occurrence
--    (+1 day for daily, +7 days for weekly) and links `next_occurrence_id` so
--    re-toggling never spawns duplicates.
-- =============================================================================

begin;

alter table public.personal_items
  add column if not exists repeat_rule text
    check (repeat_rule is null or repeat_rule in ('daily', 'weekly'));

alter table public.personal_items
  add column if not exists next_occurrence_id uuid
    references public.personal_items(id) on delete set null;

do $$
begin
  if not exists (
    select 1
    from pg_constraint
    where conname = 'personal_items_memo_no_repeat'
      and conrelid = 'public.personal_items'::regclass
  ) then
    alter table public.personal_items
      add constraint personal_items_memo_no_repeat
      check (kind = 'todo' or repeat_rule is null);
  end if;
end;
$$;

grant insert(repeat_rule) on public.personal_items to authenticated;
grant update(repeat_rule) on public.personal_items to authenticated;

create or replace function public.toggle_personal_todo(
  p_item_id uuid,
  p_done boolean
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid := auth.uid();
  cur public.personal_items;
  updated_row public.personal_items;
  spawned_row public.personal_items;
  has_spawned boolean := false;
  shanghai_today date := (now() at time zone 'Asia/Shanghai')::date;
  base_date date;
  next_due date;
begin
  if uid is null then
    raise exception 'UNAUTHORIZED';
  end if;
  if p_item_id is null then
    raise exception 'INVALID_ITEM';
  end if;

  -- Preserve global AI write-gate lock ordering before taking row locks.
  perform private.lock_ai_state();

  select * into cur
  from public.personal_items
  where id = p_item_id
    and owner_id = uid
    and kind = 'todo'
  for update;

  if not found then
    raise exception 'NOT_FOUND';
  end if;

  if coalesce(p_done, false) = false then
    update public.personal_items
    set completed_at = null
    where id = cur.id
    returning * into updated_row;

    return jsonb_build_object(
      'item', jsonb_build_object(
        'id', updated_row.id,
        'kind', updated_row.kind,
        'content', updated_row.content,
        'due_at', updated_row.due_at,
        'completed_at', updated_row.completed_at,
        'repeat_rule', updated_row.repeat_rule,
        'ai_opt_in', updated_row.ai_opt_in,
        'created_at', updated_row.created_at,
        'updated_at', updated_row.updated_at
      ),
      'spawned', null
    );
  end if;

  -- Mark done
  update public.personal_items
  set completed_at = coalesce(completed_at, now())
  where id = cur.id
  returning * into updated_row;

  -- Spawn next occurrence once if recurring and not previously spawned
  if cur.repeat_rule in ('daily', 'weekly') and cur.next_occurrence_id is null then
    base_date := greatest(coalesce(cur.due_at, shanghai_today), shanghai_today);
    next_due := case
      when cur.repeat_rule = 'daily' then base_date + 1
      else base_date + 7
    end;

    insert into public.personal_items (
      owner_id,
      kind,
      content,
      due_at,
      completed_at,
      repeat_rule,
      ai_opt_in
    ) values (
      uid,
      'todo',
      cur.content,
      next_due,
      null,
      cur.repeat_rule,
      false
    )
    returning * into spawned_row;

    update public.personal_items
    set next_occurrence_id = spawned_row.id
    where id = cur.id
    returning * into updated_row;

    has_spawned := true;
  end if;

  return jsonb_build_object(
    'item', jsonb_build_object(
      'id', updated_row.id,
      'kind', updated_row.kind,
      'content', updated_row.content,
      'due_at', updated_row.due_at,
      'completed_at', updated_row.completed_at,
      'repeat_rule', updated_row.repeat_rule,
      'ai_opt_in', updated_row.ai_opt_in,
      'created_at', updated_row.created_at,
      'updated_at', updated_row.updated_at
    ),
    'spawned', case when has_spawned then jsonb_build_object(
      'id', spawned_row.id,
      'kind', spawned_row.kind,
      'content', spawned_row.content,
      'due_at', spawned_row.due_at,
      'completed_at', spawned_row.completed_at,
      'repeat_rule', spawned_row.repeat_rule,
      'ai_opt_in', spawned_row.ai_opt_in,
      'created_at', spawned_row.created_at,
      'updated_at', spawned_row.updated_at
    ) else null end
  );
end;
$$;

revoke all on function public.toggle_personal_todo(uuid, boolean) from public, anon;
grant execute on function public.toggle_personal_todo(uuid, boolean) to authenticated;

commit;
