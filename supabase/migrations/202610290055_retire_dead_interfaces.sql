-- Cleanup: retire superseded RPCs and the legacy no-requestId chat path.
-- Historical contracts remain covered by ai-governance.test.ts (pinned pre-054).
begin;
drop function public.save_personal_preferences(jsonb,boolean,bigint);
drop function public.pending_advice_sources(integer);
drop function private.pending_advice_sources_before_p4(integer);
drop function public.claim_memory_event();
drop function public.commit_memory_event(uuid,uuid,text,text,jsonb);
drop function public.fail_memory_event(uuid,uuid);
drop function public.recall_memory(uuid,uuid,text,integer);
drop function private.recall_memory_before_p4(uuid,uuid,text,integer);
drop function public.list_own_memories();
drop function public.set_cross_user_advice(uuid,boolean,text);
drop function public.save_chat_admin(uuid,uuid,uuid,text,text);
drop function private.save_chat_admin(uuid,uuid,uuid,text,text);
drop function public.legacy_chat_context_history(uuid,uuid);
-- Old clients are no longer supported; only begin_chat_request reads history now.
revoke execute on function public.chat_context_history(uuid,uuid) from authenticated;

-- Keep the cross_user_advice routing of the generic consent RPC meaningful.
create or replace function public.set_memory_consent(p_purpose text,p_enabled boolean,p_relationship uuid default null,p_sources text[] default '{}',p_since timestamptz default null) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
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
