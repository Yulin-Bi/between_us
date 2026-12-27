-- Cleanup follow-up: null guard for the cross_user_advice consent routing, and the
-- innermost orphan of the recall_memory rename chain.
-- Note: ai-governance / account-deletion / advice-settings test files are pinned to
-- the pre-054 migration set on purpose; they keep calling pending_advice_sources and
-- the historical memory-event RPCs against that snapshot. Do not "fix" them to the
-- current schema and do not drop the pinned-era semantics without reworking them.
begin;
drop function if exists private.recall_memory_p0(uuid,uuid,text,integer);
-- public.charge_ai is retained: its only remaining caller is the rate-limit
-- regression in workflow.test.ts (self-debit only, no cross-user surface).
create or replace function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
  if p_enabled is null then raise exception 'FORBIDDEN'; end if;
  if p_purpose='cross_user_advice' then
    if not private.is_member(p_relationship) then raise exception 'FORBIDDEN'; end if;
    perform public.set_advice_setting(p_relationship,p_enabled);
    return jsonb_build_object('enabled',p_enabled);
  end if;
  return private.set_memory_consent_before_p4(p_purpose,p_enabled,p_relationship,p_sources,p_since);
end $$;
revoke all on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz) from public,anon,service_role;
grant execute on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz) to authenticated;
commit;
