-- 084 (Stage 4): Isolate OpenJiuwen SDK tables out of `public` into dedicated `openjiuwen` schema,
-- drop retired `shared_tasks` index, and add single-RTT `public.get_negotiation_detail` bundle RPC.

-- 1. Dedicated `openjiuwen` schema: completely removes SDK internal tables from PostgREST `public` surface.
create schema if not exists openjiuwen;
revoke all on schema openjiuwen from public, anon, authenticated;

do $$
declare
  tbl text;
begin
  foreach tbl in array array['kv_store', 'memory_meta', 'scope_user_mapping', 'user_message'] loop
    if to_regclass('public.' || tbl) is not null and to_regclass('openjiuwen.' || tbl) is null then
      execute format('alter table public.%I set schema openjiuwen', tbl);
    end if;
    if to_regclass('openjiuwen.' || tbl) is not null then
      execute format('revoke all on table openjiuwen.%I from public, anon, authenticated', tbl);
      execute format('alter table openjiuwen.%I enable row level security', tbl);
    end if;
  end loop;
end;
$$;

-- 2. Drop unused cursor index on retired `public.shared_tasks` (0 rows, no longer queried by frontend).
drop index if exists public.shared_tasks_relationship_cursor;

-- 3. Single-RTT Negotiation Detail Bundle RPC (replaces 6 PostgREST queries across 2 sequential roundtrips).
create or replace function public.get_negotiation_detail(p_negotiation_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_neg public.negotiations;
  v_contrib jsonb := null;
  v_proposals jsonb := '[]'::jsonb;
  v_versions jsonb := '[]'::jsonb;
  v_votes jsonb := '[]'::jsonb;
  v_peer_brief jsonb;
begin
  if v_uid is null then
    raise exception 'FORBIDDEN';
  end if;

  select * into v_neg
    from public.negotiations
   where id = p_negotiation_id;

  if not found or not private.is_member(v_neg.relationship_id) then
    raise exception 'FORBIDDEN';
  end if;

  select jsonb_build_object(
    'private_draft', nc.private_draft,
    'approved_at', nc.approved_at,
    'revoked_at', nc.revoked_at,
    'consent_version', nc.consent_version,
    'share_with_peer', nc.share_with_peer
  )
    into v_contrib
    from public.negotiation_contributions nc
   where nc.negotiation_id = p_negotiation_id
     and nc.user_id = v_uid;

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', p.id,
        'version', p.version,
        'title', p.title,
        'description', p.description,
        'rationale_public', p.rationale_public,
        'tasks_json', p.tasks_json,
        'status', p.status
      )
      order by p.version asc
    ),
    '[]'::jsonb
  )
    into v_proposals
    from public.proposals p
   where p.negotiation_id = p_negotiation_id;

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'version', cv.version,
        'brief', cv.brief,
        'created_at', cv.created_at
      )
      order by cv.version asc
    ),
    '[]'::jsonb
  )
    into v_versions
    from public.contribution_versions cv
   where cv.negotiation_id = p_negotiation_id
     and cv.user_id = v_uid;

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'proposal_id', pv.proposal_id,
        'user_id', pv.user_id,
        'decision', pv.decision
      )
    ),
    '[]'::jsonb
  )
    into v_votes
    from public.proposal_votes pv
    join public.proposals p on p.id = pv.proposal_id
   where p.negotiation_id = p_negotiation_id;

  v_peer_brief := public.get_peer_shared_brief(p_negotiation_id);

  return jsonb_build_object(
    'n', jsonb_build_object(
      'id', v_neg.id,
      'relationship_id', v_neg.relationship_id,
      'created_by', v_neg.created_by,
      'topic', v_neg.topic,
      'status', v_neg.status,
      'current_version', v_neg.current_version
    ),
    'c', v_contrib,
    'proposals', v_proposals,
    'contributionVersions', v_versions,
    'votes', v_votes,
    'peerBrief', v_peer_brief
  );
end;
$$;

revoke all on function public.get_negotiation_detail(uuid) from public, anon;
grant execute on function public.get_negotiation_detail(uuid) to authenticated;
