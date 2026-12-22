-- AI reference and sharing with a partner are independent. Previous editions
-- were collected for owner history only. Never infer permission retroactively.
begin;
set local lock_timeout = '5s';
select private.lock_ai_state();

alter table public.contribution_versions
  add column reference_original boolean not null default false;

create or replace function private.record_contribution_version() returns trigger
language plpgsql security definer set search_path='' as $$
declare v integer;
begin
  select current_version into v from public.negotiations where id=new.negotiation_id;
  insert into public.contribution_versions(negotiation_id,user_id,version,brief)
    values(new.negotiation_id,new.user_id,v,new.private_draft)
    on conflict(negotiation_id,user_id,version) do update set
      brief=excluded.brief, original_brief=null, reference_original=false, created_at=excluded.created_at;
  return new;
end $$;

alter function private.negotiation_action(text,jsonb) rename to negotiation_action_168;
revoke all on function private.negotiation_action_168(text,jsonb) from public,anon,authenticated,service_role;

create function private.negotiation_action(action text,payload jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare result jsonb;
begin
  result := private.negotiation_action_168(action,payload-'referenceOriginal');
  if action='approve' and payload->'referenceOriginal'='true'::jsonb then
    update public.contribution_versions h set reference_original=true
      where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id=auth.uid()
        and h.version=(payload->>'version')::integer and h.brief=payload->>'brief'
        and h.original_brief=payload->>'originalBrief' and payload->'consent'='true'::jsonb;
    if not found then raise exception 'CONFLICT'; end if;
  elsif action='vote' and payload->>'decision'='revise' then
    -- 167 explicitly carries only the other member's still-approved pair.
    update public.contribution_versions h set reference_original=true
      from public.contribution_versions prev
      where h.negotiation_id=(payload->>'negotiationId')::uuid and h.user_id<>auth.uid()
        and h.version=(payload->>'version')::integer+1
        and prev.negotiation_id=h.negotiation_id and prev.user_id=h.user_id and prev.version=h.version-1
        and prev.brief=h.brief and prev.original_brief=h.original_brief and prev.reference_original;
  end if;
  return result;
end $$;
revoke all on function private.negotiation_action(text,jsonb) from public,anon,service_role;
grant execute on function private.negotiation_action(text,jsonb) to authenticated;

-- Keep existing membership, expiry, memory, quota and consent checks. The
-- service-only claim and its private snapshot are created in one transaction.
alter function private.generation_action(text,uuid,uuid,integer,uuid,jsonb) rename to generation_action_168;
revoke all on function private.generation_action_168(text,uuid,uuid,integer,uuid,jsonb)
  from public,anon,authenticated,service_role;

create function private.generation_action(action text,actor uuid,nid uuid,version integer,request_id uuid,result jsonb default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  data jsonb;
  refs jsonb;
  pair record;
  idx integer;
begin
  perform private.lock_ai_state();
  if action='finish' and exists (
    select from private.negotiation_memory_snapshots s
      cross join lateral jsonb_array_elements(s.briefs) ref
    where s.request_id=$5 and s.owner_id=$2 and s.negotiation_id=$3 and s.version=$4
      and ref ? 'original_hash' and not exists (
        select from public.contribution_versions h where h.negotiation_id=$3
          and h.user_id=(ref->>'user_id')::uuid and h.version=$4 and h.reference_original
          and encode(sha256(convert_to(h.brief,'UTF8')),'hex')=ref->>'hash'
          and encode(sha256(convert_to(h.original_brief,'UTF8')),'hex')=ref->>'original_hash'
      )
  ) then raise exception 'STALE_CONTEXT'; end if;

  data := private.generation_action_168(action,actor,nid,version,request_id,result);
  if action='claim' and not coalesce((data->>'existing')::boolean,false) then
    select s.briefs into strict refs from private.negotiation_memory_snapshots s
      where s.request_id=$5 and s.owner_id=$2 and s.negotiation_id=$3 and s.version=$4;
    -- 050 builds the parallel arrays in the same loop. Match the snapshot's
    -- owner even when both people submitted exactly the same confirmed text.
    for pair in
      select r.pos, h.original_brief, h.brief
      from jsonb_array_elements(refs) with ordinality r(item,pos)
      join public.contribution_versions h on h.user_id=(r.item->>'user_id')::uuid
        and h.negotiation_id=$3 and h.version=$4 and h.reference_original
        and h.original_brief is not null
        and encode(sha256(convert_to(h.brief,'UTF8')),'hex')=r.item->>'hash'
    loop
      idx := pair.pos-1;
      if data->'briefs'->idx->>'approved_brief' is distinct from pair.brief then
        raise exception 'STALE_CONTEXT';
      end if;
      data := jsonb_set(data,array['briefs',idx::text,'original_brief'],to_jsonb(pair.original_brief));
      refs := jsonb_set(refs,array[idx::text,'original_hash'],
        to_jsonb(encode(sha256(convert_to(pair.original_brief,'UTF8')),'hex')));
    end loop;
    update private.negotiation_memory_snapshots s set briefs=refs where s.request_id=$5;
  end if;
  return data;
end $$;
revoke all on function private.generation_action(text,uuid,uuid,integer,uuid,jsonb) from public,anon,authenticated;
grant execute on function private.generation_action(text,uuid,uuid,integer,uuid,jsonb) to service_role;
commit;
