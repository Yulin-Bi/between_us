-- Bind each batch to its initiating account. Lock before reading versions,
-- including first-write cases where SELECT FOR UPDATE cannot lock a row.
begin;
set local lock_timeout = '5s';
alter table public.relationship_advice_settings add column version bigint not null default 1;
-- The worker's last_analyzed_at updates are not a change of consent.
create function private.advice_setting_version() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.version := old.version + (old.enabled is distinct from new.enabled)::integer;
  return new;
end $$;
revoke all on function private.advice_setting_version() from public,anon,authenticated,service_role;
create trigger advice_setting_version before update on public.relationship_advice_settings
for each row execute function private.advice_setting_version();

create function private.check_settings_batch(p_owner uuid,p_changes jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform private.lock_ai_state();
  if private.check_request_identity() is distinct from p_owner then
    raise exception 'ACCOUNT_CHANGED';
  end if;
  if jsonb_typeof(p_changes) is distinct from 'array' or jsonb_array_length(p_changes) = 0 then
    raise exception 'INVALID_SETTINGS';
  end if;
  if exists (
    select from jsonb_array_elements(p_changes) j
    where jsonb_typeof(j->'expected_version') is distinct from 'number'
       or (j->>'expected_version')::bigint < 0
  ) or exists (
    select from jsonb_array_elements(p_changes) j
    group by (j->>'relationship_id')::uuid having count(*) > 1
  ) then raise exception 'INVALID_SETTINGS'; end if;
end $$;
revoke all on function private.check_settings_batch(uuid,jsonb) from public,anon,authenticated,service_role;

create function public.apply_memory_consents(p_owner uuid,p_changes jsonb) returns void
language plpgsql security definer set search_path = '' as $$
declare
  item jsonb;
  rel uuid;
  scope text;
  c private.memory_consents;
  sources text[];
  changes jsonb;
  enabled_now boolean;
begin
  perform private.check_settings_batch(p_owner,p_changes);
  for item in select value from jsonb_array_elements(p_changes) loop
    rel := (item->>'relationship_id')::uuid;
    scope := item->>'scope';
    select * into c from private.memory_consents
      where owner_id=p_owner and purpose=scope and relationship_id is not distinct from rel
      for update;
    if coalesce(c.version,0) <> (item->>'expected_version')::bigint then
      raise exception 'SETTINGS_CONFLICT';
    end if;
    if scope='source_memory' and rel is null then
      changes := item->'sources';
      if jsonb_typeof(changes) is distinct from 'object' or changes='{}'
         or exists (select from jsonb_each(changes) where key not in ('private_notes','personal_items')
                    or jsonb_typeof(value) <> 'boolean') then
        raise exception 'INVALID_SETTINGS';
      end if;
      -- Only named sources may change. The existing setter preserves the start
      -- time for retained sources and starts newly enabled sources at now().
      sources := array(
        select s from unnest(array['personal_items','private_notes']) s
        where coalesce((changes->>s)::boolean,c.enabled and s=any(c.source_tables),false)
      );
      enabled_now := cardinality(sources)>0;
    elsif scope='space_memory' and rel is not null and jsonb_typeof(item->'enabled')='boolean' then
      enabled_now := (item->>'enabled')::boolean;
      sources := array['relationship_wish_cards','lightweight_agreements','proposals'];
    else
      raise exception 'INVALID_SETTINGS';
    end if;
    perform private.set_memory_consent_before_p4(scope,enabled_now,rel,sources,null);
  end loop;
end $$;

create function public.apply_advice_settings(p_owner uuid,p_changes jsonb) returns void
language plpgsql security definer set search_path = '' as $$
declare
  item jsonb;
  rel uuid;
  prev bigint;
begin
  perform private.check_settings_batch(p_owner,p_changes);
  for item in select value from jsonb_array_elements(p_changes) loop
    rel := (item->>'relationship_id')::uuid;
    if rel is null or jsonb_typeof(item->'enabled') is distinct from 'boolean'
       or not private.is_member(rel) then raise exception 'FORBIDDEN'; end if;
    select version into prev from public.relationship_advice_settings
      where owner_id=p_owner and relationship_id=rel for update;
    if coalesce(prev,0) <> (item->>'expected_version')::bigint then
      raise exception 'SETTINGS_CONFLICT';
    end if;
    perform private.set_advice_setting(p_owner,rel,(item->>'enabled')::boolean);
  end loop;
end $$;

-- No unchecked single-setting or replace-all path remains callable by clients.
revoke all on function public.set_memory_consent(text,boolean,uuid,text[],timestamptz),
  private.set_memory_consent_before_p4(text,boolean,uuid,text[],timestamptz),
  public.set_advice_settings(jsonb),private.set_advice_settings(uuid,jsonb),
  public.set_advice_setting(uuid,boolean),private.set_advice_setting(uuid,uuid,boolean)
from public,anon,authenticated,service_role;
revoke all on function public.apply_memory_consents(uuid,jsonb),public.apply_advice_settings(uuid,jsonb)
  from public,anon,service_role;
grant execute on function public.apply_memory_consents(uuid,jsonb),public.apply_advice_settings(uuid,jsonb)
  to authenticated;
notify pgrst, 'reload schema';
commit;
