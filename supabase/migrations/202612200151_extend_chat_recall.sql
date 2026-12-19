-- 151. Expand only a requested recall. A vector hit is an untrusted ID/version
-- hint, never authorization or a source of text. Keep the initial ledger small.
begin;
set local lock_timeout = '4s';

create function public.extend_chat_recall(
  p_owner uuid, p_relationship uuid, p_request uuid, p_token uuid, p_candidates jsonb
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  s private.chat_input_snapshots;
  m private.memory_units;
  prior jsonb;
  additions jsonb := '[]';
  result jsonb := '[]';
  personal_enabled boolean;
  shared_enabled boolean;
  seen_personal int := 0;
  seen_shared int := 0;
  kept_personal int := 0;
  kept_shared int := 0;
  body text;
  ref jsonb;
begin
  if p_owner is null or p_relationship is null or (p_request is null) <> (p_token is null)
    then raise exception 'FORBIDDEN'; end if;
  if jsonb_typeof(p_candidates) is distinct from 'array' or jsonb_array_length(p_candidates) > 24
    then raise exception 'INVALID_INPUT'; end if;

  if p_request is null then
    -- The standalone recall endpoint does not persist an assistant answer.
    perform private.lock_chat_owner(p_owner);
    if exists (select from public.deletion_requests where user_id = p_owner)
      or not exists (select from public.relationships r join public.relationship_members rm on rm.relationship_id = r.id
                     where r.id = p_relationship and r.status = 'active' and rm.user_id = p_owner)
      then raise exception 'FORBIDDEN'; end if;
  else
    -- Serializes parallel recalls and commits for this account. Recheck every
    -- existing source, epoch, history entry, lease and version before extending.
    s := private.checked_chat_input(p_owner, p_request, p_token);
    if s.relationship_id is distinct from p_relationship or s.owner_id is distinct from p_owner
      then raise exception 'FORBIDDEN'; end if;
    if s.memory_snapshot is null then return result; end if;
    select items into prior from private.memory_context_snapshots
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and scene = 'personal_chat' and expires_at > clock_timestamp()
      for update;
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;

  personal_enabled := exists (select from private.memory_consents
    where owner_id = p_owner and relationship_id is null and purpose = 'source_memory' and enabled);
  shared_enabled := (select count(*) = 2
    from private.memory_consents c
    join private.membership_epochs e on e.relationship_id = c.relationship_id and e.epoch = c.membership_epoch
    join public.relationship_members rm on rm.relationship_id = c.relationship_id and rm.user_id = c.owner_id
    where c.relationship_id = p_relationship and c.purpose = 'space_memory' and c.enabled
      and not exists (select from public.deletion_requests d where d.user_id = c.owner_id));

  for m in
    with hints as materialized (
      select (x->>'id')::uuid as id, (x->>'version')::bigint as ver, min(ord) as pos
      from jsonb_array_elements(p_candidates) with ordinality h(x, ord)
      group by 1, 2
    )
    select u.* from hints h join private.memory_units u on u.id = h.id and u.version = h.ver
    where u.confirmation_state = 'confirmed' and u.lifecycle_state = 'active' and u.content is not null
      and (p_request is null or (u.created_at <= s.created_at and u.updated_at <= s.created_at))
      and ((u.scope_type = 'personal' and personal_enabled and u.owner_id = p_owner
            and (u.relationship_id is null or u.relationship_id = p_relationship))
        or (u.scope_type = 'shared' and shared_enabled and u.relationship_id = p_relationship))
    order by h.pos
  loop
    if m.scope_type = 'personal' then
      seen_personal := seen_personal + 1;
      continue when seen_personal > 12 or kept_personal >= 6;
    else
      seen_shared := seen_shared + 1;
      continue when seen_shared > 12 or kept_shared >= 6;
    end if;
    ref := jsonb_build_object('id',m.id,'version',m.version);
    if p_request is not null and not prior @> jsonb_build_array(ref)
       and jsonb_array_length(prior) + jsonb_array_length(additions) >= 117 then continue; end if;

    -- Match chat_recall_ledger, including indirect source scopes. Explicit
    -- profile answers are carried separately and cannot enter via a vector.
    continue when exists (select from private.memory_sources ms where ms.memory_id = m.id and ms.source_table = 'profile_entries');
    continue when private.memory_unit_valid(m.id) is not true;
    if m.scope_type = 'personal' then
      continue when private.portrait_in_scope(m.id,p_owner,p_relationship,'personal_chat') is not true;
      body := m.content;
      kept_personal := kept_personal + 1;
    else
      body := private.format_validated_shared_memory(m);
      continue when body is null;
      kept_shared := kept_shared + 1;
    end if;
    if p_request is not null and not prior @> jsonb_build_array(ref) then
      additions := additions || jsonb_build_array(ref);
    end if;
    result := result || jsonb_build_array(jsonb_build_object(
      'id',m.id, 'version',m.version, 'updated_at',m.updated_at, 'scope_type',m.scope_type,
      'owner_id',m.owner_id, 'relationship_id',m.relationship_id, 'content',body,
      'field',case when m.scope_type = 'shared' then 'shared' else 'inferred' end
    ));
  end loop;

  if p_request is not null and additions <> '[]'::jsonb then
    update private.memory_context_snapshots set items = prior || additions
      where id = s.memory_snapshot and owner_id = p_owner and relationship_id = p_relationship
        and items = prior and expires_at > clock_timestamp();
    if not found then raise exception 'STALE_CONTEXT'; end if;
  end if;
  return result;
end $$;

revoke all on function public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb) from public, anon, authenticated;
grant execute on function public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb) to service_role;
notify pgrst, 'reload schema';
commit;
