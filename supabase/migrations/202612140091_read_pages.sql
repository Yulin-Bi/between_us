-- Keep startup, preference editing and portrait reads independent.
begin;
set local lock_timeout='3s';
create index memory_portrait_cursor on private.memory_units(owner_id,lifecycle_state,updated_at desc,id desc)
 where scope_type='personal' and content is not null;
create function public.personal_memory_state(p_preferences boolean default false, p_count boolean default false)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); st private.preference_state; answers jsonb:='[]'; total bigint;
begin
 if uid is null then raise exception 'FORBIDDEN';end if;
 select * into st from private.preference_state where owner_id=uid;
 if p_preferences or st.onboarding_status='pending' then
  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'id', e.id,
        'field', e.field,
        'value', e.value,
        'version', e.revision,
        'suppressed', exists (
          select 1
            from private.memory_suppressions s
           where s.owner_id = uid
             and s.source_table = 'profile_entries'
             and s.source_id = e.id
        )
      )
      order by e.field
    ),
    '[]'::jsonb
  )
    into answers
    from private.profile_entries e
   where e.owner_id = uid;

 end if;
 if p_count then
  select count(*) into total from private.memory_units m
   where m.owner_id=uid and m.scope_type='personal' and m.lifecycle_state='active' and m.content is not null
   and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
   and private.memory_unit_valid(m.id);
 end if;
 return jsonb_build_object(
   'version',coalesce(st.version,0),'onboarding_status',coalesce(st.onboarding_status,'existing'),
   'analysis_enabled',exists(select from private.memory_consents c where c.owner_id=uid
      and c.purpose='profile_memory' and c.relationship_id is null and c.enabled and 'profile_entries'=any(c.source_tables)),
   'paused',exists(select from public.deletion_requests d where d.user_id=uid),
   'entries',answers,'portrait_count',total);
end $$;

-- Apply the same source/version/consent checks as the archive RPC in 061.
-- Source references and evidence are fetched only for a single detail view.
create function public.personal_portraits(p_archived boolean, p_before timestamptz, p_id uuid, p_detail uuid)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare uid uuid:=auth.uid(); paused boolean; items jsonb;
begin
 select exists(select from public.deletion_requests where user_id=uid) into paused;
 if uid is null or (p_archived and paused) then raise exception 'FORBIDDEN';end if;
 with page as materialized (
  select m.* from private.memory_units m
   where m.owner_id=uid and m.scope_type='personal' and m.content is not null
   and m.lifecycle_state=case when p_archived then 'archived' else 'active' end
   and (p_detail is null or m.id=p_detail)
   and (p_before is null or (m.updated_at,m.id)<(p_before,p_id))
   and not exists(select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
   and case when not p_archived then private.memory_unit_valid(m.id) else true
  and (m.relationship_id is null or private.is_member(m.relationship_id))
  and exists(select 1 from private.memory_sources where memory_id=m.id)
  and not exists(select 1 from private.memory_sources s where s.memory_id=m.id and (
   not exists(select 1 from private.source_revisions v where v.source_table=s.source_table and v.source_id=s.source_id and v.revision=s.source_version and not v.deleted)
   or private.memory_source_authorization(s.source_table,s.source_id) is distinct from m.authorization_snapshot))
  and not exists(
   with recursive inputs(id,version) as (
    select input_memory_id,input_version from private.memory_comparison_dependencies where memory_id=m.id
    union select d.input_memory_id,d.input_version from private.memory_comparison_dependencies d join inputs i on d.memory_id=i.id
   ) select 1 from inputs i where i.id=m.id or not exists(select 1 from private.memory_units parent where parent.id=i.id and parent.version=i.version and private.memory_unit_valid(parent.id))
  )
   end
   order by m.updated_at desc,m.id desc limit 20
 )
 select coalesce(jsonb_agg(jsonb_build_object(
   'id',m.id,'content',m.content,'type',m.memory_type,'version',m.version,
   'relationship_id',m.relationship_id,'confirmation_state',m.confirmation_state,
   'lifecycle_state',m.lifecycle_state,'updated_at',m.updated_at,'source_kind','inferred',
   'context_tag',m.context_tag,'confidence',m.confidence,'valid_until',m.valid_until,
   'operation',m.operation,'related_memory',m.related_memory,'related_memory_version',m.related_memory_version,
   'factual_basis',case when p_detail is not null then m.factual_basis end,
   'source_refs',case when p_detail is null then '[]'::jsonb else coalesce((select jsonb_agg(
       jsonb_build_object('table',s.source_table,'id',s.source_id,'version',s.source_version))
       from private.memory_sources s where s.memory_id=m.id),'[]') end
 ) order by m.updated_at desc,m.id desc),'[]') into items from page m;
 return jsonb_build_object('paused',paused,'memories',items);
end $$;

create function public.chat_threads_page(p_relationship uuid, p_before timestamptz, p_id uuid)
returns table(
  thread_id uuid,
  created_at timestamptz,
  message_count bigint,
  title text,
  last_message text
)
language sql
stable
security definer
set search_path = ''
as $$
 with threads as materialized (
  select * from public.agent_threads t where t.owner_id=(select auth.uid()) and t.relationship_id=p_relationship
   and (select private.is_member(p_relationship))
   and (p_before is null or (t.created_at,t.id)<(p_before,p_id))
  order by created_at desc,id desc limit 30
 )
 select t.id,t.created_at,
 (select count(*) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id),
 (select left(m.content,80) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id
   and m.role='user' order by m.created_at,m.id limit 1),
 (select left(m.content,80) from public.agent_messages m where m.thread_id=t.id and m.owner_id=t.owner_id and m.relationship_id=t.relationship_id
   order by m.created_at desc,m.id desc limit 1)
 from threads t order by t.created_at desc,t.id desc;
$$;

-- Invoker access keeps membership, profile and vote RLS in force.
create function public.space_cards(p_ids uuid[]) returns jsonb
language sql stable security invoker set search_path='' as $$
 select coalesce(jsonb_object_agg(r.id,public.get_space_summary(r.id) || jsonb_build_object(
   'peerAvatar',(select coalesce(p.avatar,0) from public.relationship_members rm
      left join public.profiles p on p.id=rm.user_id where rm.relationship_id=r.id
      and rm.user_id<>(select auth.uid()) limit 1),
   'alerts',(select count(*) from (
     select n.id,n.created_by,n.status,n.current_version from public.negotiations n
      where n.relationship_id=r.id and n.status in ('INVITED','COLLECTING','READY','GENERATING','PROPOSAL_PENDING')
      order by n.created_at desc,n.id desc limit 20
   ) t where (t.status='INVITED' and t.created_by<>(select auth.uid()))
      or (t.status in ('COLLECTING','READY') and not exists(
        select from public.negotiation_contributions c where c.negotiation_id=t.id
        and c.user_id=(select auth.uid()) and c.approved_at is not null and c.revoked_at is null))
      or (t.status='PROPOSAL_PENDING' and exists(
        select from public.proposals p where p.negotiation_id=t.id and p.version=t.current_version
          and not exists(select from public.proposal_votes v where v.proposal_id=p.id and v.user_id=(select auth.uid())))))
  )), '{}')
 from public.relationships r where r.id=any(p_ids) and r.status='active'
 and exists(select from public.relationship_members rm where rm.relationship_id=r.id and rm.user_id=(select auth.uid()));
$$;
revoke all on function public.personal_memory_state(boolean,boolean),public.personal_portraits(boolean,timestamptz,uuid,uuid),
 public.chat_threads_page(uuid,timestamptz,uuid),public.space_cards(uuid[]) from public,anon,service_role;
grant execute on function public.personal_memory_state(boolean,boolean),public.personal_portraits(boolean,timestamptz,uuid,uuid),
 public.chat_threads_page(uuid,timestamptz,uuid),public.space_cards(uuid[]) to authenticated;
notify pgrst,'reload schema';
commit;
