-- A statistic depends on a scope, even if it matched no rows. Never store
-- all matching IDs or relax the 240-row cap for ordinary tool reads.
begin;
set local lock_timeout='4s';
select private.lock_ai_state();

alter table private.chat_input_snapshots
  add column stat_sources text[],
  add column search_page jsonb;
alter table private.context_artifacts add column stat_sources text[];

-- Limit invalidation to outstanding scoped reads and eligible answers. The
-- personal scope is per owner, notes additionally require the relationship,
-- and both members can change a shared agreement.
create index chat_search_owner on private.chat_input_snapshots(owner_id)
  where stat_sources is not null or search_page is not null;
create index chat_search_space on private.chat_input_snapshots(relationship_id)
  where stat_sources is not null or search_page is not null;
create index chat_stat_owner on private.context_artifacts(owner_id)
  where context_allowed and stat_sources is not null;
create index chat_stat_space on private.context_artifacts(relationship_id)
  where context_allowed and stat_sources is not null;

create function private.track_chat_stat(p_snapshot uuid,p_source text) returns void
language sql security definer set search_path='' as $$
  update private.chat_input_snapshots set
    stat_sources=case when p_source=any(stat_sources) then stat_sources
                      else array_append(stat_sources,p_source) end,
    search_page=null
  where id=p_snapshot;
$$;

create function private.track_chat_page(p_snapshot uuid,p_tool text,p_filters jsonb,p_limit integer,p_more boolean)
returns void language plpgsql security definer set search_path='' as $$
declare
  src text:=case when p_tool in ('personal_items_todo','personal_items_memo')
                 then 'personal_items' else p_tool end;
  tool text:=case src when 'personal_items' then 'read_my_memos'
                     when 'private_notes' then 'read_my_emotions'
                     when 'lightweight_agreements' then 'read_shared_agreements' end;
  next_page integer:=coalesce(nullif(p_filters->>'page','')::integer,1)+1;
begin
  if p_tool in ('personal_items_todo','personal_items_memo') then
    p_filters:=p_filters||jsonb_build_object('kind',split_part(p_tool,'_',3));
  end if;
  -- Only the last list can be continued, and only from this private snapshot.
  update private.chat_input_snapshots
     set search_page=jsonb_build_object('scope',src,'tool',tool,'limit',p_limit,
       'has_more',p_more and next_page<=10000,
       'filters',case when p_more then p_filters||jsonb_build_object('page',next_page) else '{}'::jsonb end)
   where id=p_snapshot;
end $$;

-- Existing callers retain the array shape, source checks and limits.
create or replace function public.chat_read_sources(p_request uuid,p_token uuid,p_tool text,p_limit integer)
returns jsonb language sql security definer set search_path='' as $$
  select public.chat_search_sources(p_request,p_token,p_tool,'{}'::jsonb,p_limit)->'rows';
$$;

-- Track the aggregate on the *answer* for as long as it can be used in chat
-- history, independently of temporary chat snapshot retention.
create function private.commit_chat_stat() returns trigger
language plpgsql security definer set search_path='' as $$
begin
  update private.context_artifacts set stat_sources=new.stat_sources
   where artifact_kind='agent_message' and artifact_id=new.result_assistant
     and owner_id=new.owner_id and relationship_id=new.relationship_id;
  if not found then raise exception 'STALE_CONTEXT';end if;
  new.stat_sources:=null;
  return new;
end $$;
create trigger chat_stat_commit before update of result_assistant on private.chat_input_snapshots
  for each row when (new.result_assistant is not null and new.stat_sources is not null)
  execute function private.commit_chat_stat();

-- Source writers and leased chats already share the owner or exclusive AI
-- gate. A write before finish invalidates the lease. A later write excludes
-- the answer (and descendants through the existing dependency traversal).
create function private.invalidate_chat_search() returns trigger
language plpgsql security definer set search_path='' as $$
declare
  src text:=new.source_table;
begin
  update private.chat_input_snapshots s
     set expires_at=case when src=any(s.stat_sources) or s.search_page ? 'resuming'
                         then least(s.expires_at,clock_timestamp()) else s.expires_at end,
         stat_sources=case when src=any(s.stat_sources) then null else s.stat_sources end,
         search_page=case when src=s.search_page->>'scope' then null else s.search_page end
   where (s.stat_sources is not null or s.search_page is not null)
     and (src=any(s.stat_sources) or src=s.search_page->>'scope')
     and ((src='personal_items' and s.owner_id=new.owner_id)
       or (src='private_notes' and s.owner_id=new.owner_id and s.relationship_id=new.relationship_id)
       or (src='lightweight_agreements' and s.relationship_id=new.relationship_id));
  update private.context_artifacts c set context_allowed=false
   where c.context_allowed and c.stat_sources is not null and src=any(c.stat_sources)
     and ((src='personal_items' and c.owner_id=new.owner_id)
       or (src='private_notes' and c.owner_id=new.owner_id and c.relationship_id=new.relationship_id)
       or (src='lightweight_agreements' and c.relationship_id=new.relationship_id));
  return null;
end $$;
create trigger chat_search_changed after insert or update of revision,deleted on private.source_revisions
  for each row when (new.source_table in ('personal_items','private_notes','lightweight_agreements'))
  execute function private.invalidate_chat_search();

-- Resolve only an explicit next-page request. Never derive authority or a
-- filter from rendered chat text, a model output or another thread.
create function public.chat_search_resume(p_owner uuid,p_request uuid,p_token uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare s private.chat_input_snapshots; page jsonb; tail uuid;
begin
  s:=private.checked_chat_input(p_owner,p_request,p_token);
  if s.thread_id is null then return '{}'::jsonb; end if;
  select id into tail from public.agent_messages
    where thread_id=s.thread_id and owner_id=p_owner and relationship_id=s.relationship_id
    order by created_at desc,id desc limit 1;
  if tail is null or not (tail=any(s.history_ids)) then return '{}'::jsonb;end if;
  select p.search_page into page from private.chat_input_snapshots p
   where p.owner_id=p_owner and p.relationship_id=s.relationship_id
     and p.result_thread=s.thread_id and p.result_assistant=tail and p.search_page is not null
     and p.membership_epoch=s.membership_epoch and p.processing_epoch=s.processing_epoch
     and p.created_at>statement_timestamp()-interval '24 hours'
     and (p.search_page->'filters'->>'status' is distinct from 'overdue'
       or (p.created_at at time zone 'Asia/Shanghai')::date=(statement_timestamp() at time zone 'Asia/Shanghai')::date);
  if page is null then return '{}'::jsonb;end if;
  if page->>'has_more'='true' then
    update private.chat_input_snapshots set search_page=page||'{"resuming":true}'::jsonb where id=s.id;
  end if;
  return page-'scope';
end $$;

revoke all on function private.track_chat_stat(uuid,text),
  private.track_chat_page(uuid,text,jsonb,integer,boolean),private.commit_chat_stat(),
  private.invalidate_chat_search() from public,anon,authenticated,service_role;
revoke all on function public.chat_read_sources(uuid,uuid,text,integer) from public,anon,service_role;
grant execute on function public.chat_read_sources(uuid,uuid,text,integer) to authenticated;
revoke all on function public.chat_search_resume(uuid,uuid,uuid) from public,anon,authenticated;
grant execute on function public.chat_search_resume(uuid,uuid,uuid) to service_role;

commit;
