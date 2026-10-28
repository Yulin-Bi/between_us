-- Independent consent controls and incremental questionnaire saving. 043 remains compatible.
begin;
create function public.set_personal_preference_analysis(p_enabled boolean) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); c private.memory_consents;
begin
 perform private.lock_ai_state();
 if uid is null or p_enabled is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 select * into c from private.memory_consents where owner_id=uid and purpose='profile_memory' and relationship_id is null;
 if not found then
  insert into private.memory_consents(owner_id,purpose,enabled,source_tables) values(uid,'profile_memory',p_enabled,array['profile_entries']);
 elsif c.enabled is distinct from p_enabled or not ('profile_entries'=any(c.source_tables)) then
  update private.memory_consents set enabled=p_enabled,
   source_tables=array(select distinct unnest(c.source_tables||array['profile_entries'])) where id=c.id;
 end if;
 insert into private.memory_audit(actor_id,operation,purpose,status) values(uid,'preference_consent','profile_memory','updated');
 return public.get_personal_memory();
end $$;
create function public.save_personal_preference_answers(p_answers jsonb,p_version bigint,p_complete boolean default true) returns jsonb
language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); st private.preference_state; x record;
begin
 perform private.lock_ai_state();
 if uid is null or p_version is null or p_complete is null or exists(select 1 from public.deletion_requests where user_id=uid) then raise exception 'FORBIDDEN'; end if;
 if p_answers is null or jsonb_typeof(p_answers)<>'object' then raise exception 'INVALID_PREFERENCES'; end if;
 for x in select * from jsonb_each(p_answers) loop
  if x.key not in ('care','conflict','tone','avoid','focus') or jsonb_typeof(x.value)<>'string' or length(btrim(x.value#>>'{}'))>200 then raise exception 'INVALID_PREFERENCES'; end if;
 end loop;
 insert into private.preference_state(owner_id,onboarding_status) values(uid,'existing') on conflict do nothing;
 select * into st from private.preference_state where owner_id=uid for update;
 if st.version<>p_version then raise exception 'PREFERENCES_CONFLICT'; end if;
 delete from private.profile_entries where owner_id=uid and coalesce(btrim(p_answers->>field),'')='';
 for x in select key,btrim(value#>>'{}') val from jsonb_each(p_answers) where btrim(value#>>'{}')<>'' loop
  insert into private.profile_entries(owner_id,field,value) values(uid,x.key,x.val)
  on conflict(owner_id,field) do update set value=excluded.value,updated_at=clock_timestamp() where profile_entries.value<>excluded.value;
 end loop;
 update private.preference_state set version=version+1,
  onboarding_status=case when p_complete then 'completed' else onboarding_status end where owner_id=uid;
 return public.get_personal_memory();
end $$;
revoke all on function public.set_personal_preference_analysis(boolean),public.save_personal_preference_answers(jsonb,bigint,boolean) from public,anon,service_role;
grant execute on function public.set_personal_preference_analysis(boolean),public.save_personal_preference_answers(jsonb,bigint,boolean) to authenticated;
commit;
