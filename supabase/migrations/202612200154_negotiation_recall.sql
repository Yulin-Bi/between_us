-- Use only the public topic of a paid, live claim to find older shared facts.
-- The vector store is a hint source, never an authority for proposal text.
begin;
set local lock_timeout = '4s';

create function public.extend_negotiation_recall(
  p_actor uuid, p_nid uuid, p_version integer, p_request_id uuid, p_candidates jsonb
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  n public.negotiations;
  s private.negotiation_memory_snapshots;
  m private.memory_units;
  hit jsonb;
  excluded text[];
  body text;
  additions jsonb := '[]';
  result jsonb := '[]';
begin
  if p_candidates is not null and (jsonb_typeof(p_candidates) <> 'array' or jsonb_array_length(p_candidates)>12)
    then raise exception 'INVALID_INPUT'; end if;

  perform private.lock_ai_state();
  select * into n from public.negotiations where id=p_nid;
  if p_actor is null or p_request_id is null or not found or not exists (
    select from public.relationships r join public.relationship_members rm on rm.relationship_id=r.id
    where r.id=n.relationship_id and r.status='active' and rm.user_id=p_actor
  ) then raise exception 'FORBIDDEN'; end if;
  select * into s from private.negotiation_memory_snapshots where request_id=p_request_id for update;
  if not found or s.owner_id<>p_actor or s.negotiation_id<>n.id or s.version is distinct from p_version
    or s.result_id is not null or s.expires_at<=clock_timestamp() or n.expires_at<=clock_timestamp()
    or n.current_version<>s.version or n.status<>'GENERATING' or n.generation_id is distinct from p_request_id
    or s.membership_epoch is distinct from (select epoch from private.membership_epochs where relationship_id=n.relationship_id)
    or not exists(select from private.negotiation_charges q where q.owner_id=p_actor and q.request_id=p_request_id
                  and q.negotiation_id=n.id and q.version=s.version)
    or exists(select from jsonb_each_text(s.processing_epochs) p where p.value::bigint is distinct from
      coalesce((select epoch from private.processing_epochs where user_id=p.key::uuid),0))
    or exists(select from jsonb_array_elements(s.briefs) b where not exists(
      select from public.negotiation_contributions c where c.negotiation_id=n.id and c.user_id=(b->>'user_id')::uuid
        and c.consent_version=s.version and c.approved_at is not null and c.revoked_at is null
        and encode(sha256(convert_to(c.approved_brief,'UTF8')),'hex')=b->>'hash'))
    or exists(select from jsonb_array_elements(s.memories) r where not exists(
      select from private.memory_units u where u.id=(r->>'id')::uuid and u.version=(r->>'version')::bigint
        and u.confirmation_state='confirmed' and private.memory_unit_valid(u.id)))
    then raise exception 'STALE_CONTEXT'; end if;

  if (select count(*) from private.memory_consents c
      join public.relationship_members rm on rm.relationship_id=c.relationship_id and rm.user_id=c.owner_id
      where c.relationship_id=n.relationship_id and c.membership_epoch=s.membership_epoch
        and c.purpose='space_memory' and c.enabled
        and not exists(select from public.deletion_requests d where d.user_id=c.owner_id))<>2
    then raise exception 'STALE_CONTEXT'; end if;

  select array_agg('ledger:'||u.id::text) into excluded
    from jsonb_array_elements(s.memories) r join private.memory_units u on u.id=(r->>'id')::uuid
    where u.scope_type='shared' and u.relationship_id=n.relationship_id;
  -- NULL preflight avoids an external query if no older shared vector exists.
  if p_candidates is null then
    if cardinality(excluded) is distinct from 3 or to_regclass('private.openjiuwen_memory_vectors') is null
      then return null; end if;
    if not exists(select from private.openjiuwen_memory_vectors v
      where v.collection_name='zhijian_semantic_memories' and v.scope_id='shared:'||n.relationship_id::text
        and v.doc_id like 'ledger:%' and v.doc_id<>all(excluded)
        and v.metadata->>'ledger_version' ~ '^[1-9][0-9]{0,18}$')
      then return null; end if;
    return jsonb_build_object('relationship_id',n.relationship_id,'exclude',excluded);
  end if;
  if cardinality(excluded) is distinct from 3 then return result; end if;
  for hit in select value from jsonb_array_elements(p_candidates) loop
    select * into m from private.memory_units u
      where u.id=(hit->>'id')::uuid and u.version=(hit->>'version')::bigint
        and u.relationship_id=n.relationship_id and u.scope_type='shared'
        and u.created_at<=s.created_at and u.updated_at<=s.created_at
        and u.confirmation_state='confirmed' and u.lifecycle_state='active' and u.content is not null;
    continue when not found or ('ledger:'||m.id::text)=any(excluded);
    continue when private.memory_unit_valid(m.id) is not true;
    body := btrim(private.format_validated_shared_memory(m));
    continue when nullif(body,'') is null or encode(sha256(convert_to(body,'UTF8')),'hex')
      is distinct from (hit->>'content_sha256');
    additions := additions || jsonb_build_array(jsonb_build_object('id',m.id,'version',m.version));
    result := result || jsonb_build_array(jsonb_build_object('content',body));
    excluded := array_append(excluded,'ledger:'||m.id::text);
    exit when cardinality(excluded)>=6;
  end loop;
  if additions<>'[]'::jsonb then
    update private.negotiation_memory_snapshots set memories=s.memories||additions
      where request_id=p_request_id and memories=s.memories and expires_at>clock_timestamp();
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;
  return result;
end $$;

revoke all on function public.extend_negotiation_recall(uuid,uuid,integer,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.extend_negotiation_recall(uuid,uuid,integer,uuid,jsonb) to service_role;
notify pgrst,'reload schema';
commit;
