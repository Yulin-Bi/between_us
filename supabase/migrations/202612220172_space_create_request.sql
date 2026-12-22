-- Same authenticated owner and same request replay one create. Space names
-- remain non-unique. No request metadata is stored on peer-visible rows.
begin;
set local lock_timeout='4s';

create table private.space_create_requests (
  owner_id uuid not null references auth.users(id) on delete cascade,
  request_id uuid not null,
  input_hash bytea not null,
  relationship_id uuid references public.relationships(id) on delete set null,
  created_at timestamptz not null default clock_timestamp(),
  primary key(owner_id, request_id)
);
create index space_create_requests_by_space on private.space_create_requests(relationship_id);
create index space_create_requests_expiry on private.space_create_requests(owner_id,created_at);
revoke all on private.space_create_requests from public, anon, authenticated, service_role;

alter function private.relationship_action(text,jsonb) rename to relationship_action_171;
revoke all on function private.relationship_action_171(text,jsonb) from public,anon,authenticated,service_role;

create function private.relationship_action(action text,payload jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
  uid uuid:=auth.uid();
  req uuid;
  fingerprint bytea;
  prior private.space_create_requests;
  result jsonb;
begin
  if action is distinct from 'create' or payload->>'requestId' is null then
    return private.relationship_action_171(action,payload);
  end if;
  if uid is null or exists(select from public.deletion_requests where user_id=uid) then
    raise exception 'FORBIDDEN';
  end if;
  req:=(payload->>'requestId')::uuid;
  fingerprint:=sha256(convert_to(jsonb_build_array(btrim(payload->>'name'),payload->>'type')::text,'UTF8'));
  perform pg_advisory_xact_lock(hashtextextended('space-create:'||uid::text||':'||req::text,0));
  select * into prior from private.space_create_requests where owner_id=uid and request_id=req;
  if found then
    if prior.input_hash<>fingerprint then raise exception 'REQUEST_MISMATCH'; end if;
    -- A retry after leaving or deletion must never restore membership or
    -- silently recreate the space. Only the initiator can recover the ID.
    if prior.relationship_id is null or not private.is_member(prior.relationship_id) then
      raise exception 'FORBIDDEN';
    end if;
    return jsonb_build_object('id',prior.relationship_id);
  end if;
  result:=private.relationship_action_171(action,payload-'requestId');
  insert into private.space_create_requests(owner_id,request_id,input_hash,relationship_id)
    values(uid,req,fingerprint,(result->>'id')::uuid);
  -- Keep tombstones beyond the tab's retry window. Bound retention for
  -- frequently active owners without a global sweep in the request path.
  delete from private.space_create_requests where owner_id=uid and relationship_id is null
    and created_at < now()-interval '7 days';
  return result;
end $$;
revoke all on function private.relationship_action(text,jsonb) from public,anon,service_role;
grant execute on function private.relationship_action(text,jsonb) to authenticated;
-- Rebind the invoker wrapper, including on installations with cached plans.
create or replace function public.relationship_action(action text,payload jsonb) returns jsonb
language sql security invoker set search_path='' as $$select private.relationship_action(action,payload);$$;
commit;
