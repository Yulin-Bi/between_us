-- Carry a verified subject across a verbatim correction without putting the
-- superseded fact, or the subject itself, back into the chat context.
begin;
set local lock_timeout='5s';
select private.lock_ai_state();

create table private.chat_memory_links (
  memory_id uuid primary key references private.memory_units on delete cascade,
  memory_version bigint not null,
  anchor_id uuid not null references private.memory_units on delete cascade,
  anchor_version bigint not null,
  subject_key bytea not null check (octet_length(subject_key)=32),
  check (memory_id<>anchor_id)
);
create index chat_memory_link_anchor on private.chat_memory_links(anchor_id);
alter table private.chat_memory_links enable row level security;
revoke all on private.chat_memory_links from public,anon,authenticated,service_role;

-- A superseded quote is no longer recallable. Its *source* must still have
-- exactly the original revision, grant, membership and processing epochs.
create function private.chat_link_valid(l private.chat_memory_links,uid uuid,rid uuid)
returns boolean language sql stable strict security definer set search_path='' as $$
 select exists(
   select from private.memory_units m
   join private.memory_sources s on s.memory_id=m.id and s.source_table='agent_messages'
   join private.source_revisions v using(source_table,source_id)
   where m.id=l.anchor_id and m.version=l.anchor_version and m.scope_type='personal'
     and m.owner_id=uid and m.relationship_id=rid and m.context_tag='chat'
     and m.lifecycle_state='archived' and m.operation='SUPERSEDE' and m.content is not null
     and (m.valid_until is null or m.valid_until>now())
     and v.owner_id=uid and v.relationship_id=rid and not v.deleted and v.revision=s.source_version
     and s.source_authorization=private.chat_source_authorization(s.source_id)
 );
$$;

-- Deleting or rewriting a message invalidates its memory via memory_source_changed.
-- Retire its lookup key too. In-flight answers that used the old association
-- must retry, while the new, independently authorized quote remains available.
create function private.retire_chat_links() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 delete from private.chat_memory_links where memory_id=old.id or anchor_id=old.id;
 return null;
end $$;
create trigger retire_chat_links after update on private.memory_units
 for each row when (old.context_tag='chat' and
   (old.version,old.lifecycle_state,old.content) is distinct from
   (new.version,new.lifecycle_state,new.content))
 execute function private.retire_chat_links();

-- Also covers a direct cascade from a physically purged anchor. A normal
-- correction/forget has already changed the linked version and does no work.
create function private.invalidate_chat_link_version() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 update private.memory_units set version=version+1
   where id=old.memory_id and version=old.memory_version and lifecycle_state='active';
 if found then perform private.invalidate_context('memory','memory_units',old.memory_id); end if;
 return null;
end $$;
create trigger invalidate_chat_link_version after delete on private.chat_memory_links
 for each row execute function private.invalidate_chat_link_version();

-- Called only after the target and its current version passed the existing
-- request-snapshot checks. Point directly to the original source on repeat
-- corrections so neither lookup nor revocation needs to traverse a chain.
create function private.prepare_chat_link(uid uuid,rid uuid,target uuid,ver bigint,action jsonb)
returns private.chat_memory_links language plpgsql security definer set search_path='' as $$
declare
 link private.chat_memory_links;
 subject text:=btrim(action->>'subject');
begin
 select * into link from private.chat_memory_links l
   where l.memory_id=target and l.memory_version=ver and private.chat_link_valid(l,uid,rid);
 if not (action ? 'subject') then return link; end if;
 if jsonb_typeof(action->'subject') is distinct from 'string'
    or length(subject) not between 2 and 20 or subject !~ '[^[:space:]]' or subject ~ '[[:cntrl:]]'
 then raise exception 'INVALID_INPUT'; end if;
 if link.subject_key=private.chat_fingerprint(uid,rid,subject) then return link; end if;
 if not exists(select from private.memory_units m where m.id=target and m.version=ver
      and m.owner_id=uid and m.relationship_id=rid and strpos(m.content,subject)>0)
 then raise exception 'INVALID_INPUT'; end if;
 link.subject_key:=private.chat_fingerprint(uid,rid,subject);
 link.anchor_id:=target;
 link.anchor_version:=ver+1; -- retire_chat_memory increments once on SUPERSEDE.
 return link;
end $$;

-- Only the two service projections already marked 'chat' by
-- chat_memory_allowed reach this lookup. Do not add metadata to the
-- snapshot, public portrait, generic ledger, persisted reply or transcript.
create function private.with_chat_links(item jsonb)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare extra jsonb;
begin
 if item->>'field' is distinct from 'chat' then return item; end if;
 select jsonb_strip_nulls(jsonb_build_object('origin_thread',a.thread_id,
     'subject_key',case when l.memory_id is not null and private.chat_link_valid(l,a.owner_id,a.relationship_id)
                        then encode(l.subject_key,'hex') end))
 into extra
 from private.memory_sources s
 join public.agent_messages a on a.id=s.source_id and a.role='user'
 left join private.chat_memory_links l on l.memory_id=s.memory_id and l.memory_version=(item->>'version')::bigint
 where s.memory_id=(item->>'id')::uuid and s.source_table='agent_messages'
   and a.owner_id=(item->>'owner_id')::uuid and a.relationship_id=(item->>'relationship_id')::uuid;
 return item||coalesce(extra,'{}'::jsonb);
end $$;

revoke all on function private.chat_link_valid(private.chat_memory_links,uuid,uuid),
 private.retire_chat_links(),private.invalidate_chat_link_version(),
 private.prepare_chat_link(uuid,uuid,uuid,bigint,jsonb),private.with_chat_links(jsonb)
 from public,anon,authenticated,service_role;

-- Patch only the small projection / extension points from 175. Require each
-- anchor exactly once and abort atomically if those definitions have drifted.
do $patch$
declare fn regprocedure; edits text[]; pair text[]; def text;
begin
 for fn,edits in select * from (values
 ('private.apply_chat_memory(private.chat_input_snapshots,text,jsonb)'::regprocedure,array[
   ['matching uuid;','matching uuid; link private.chat_memory_links;'],
   [$old$p_action-array['op','quote','target','version','grantVersion']$old$,
    $new$p_action-array['op','quote','target','version','grantVersion','subject']$new$],
   [$old$if op<>'forget' and private.chat_memory_duplicate$old$,
    $new$if op='update' then
   link:=private.prepare_chat_link(s.owner_id,s.relationship_id,target,prior_version,p_action);
 elsif p_action ? 'subject' then raise exception 'INVALID_INPUT'; end if;
 if op<>'forget' and private.chat_memory_duplicate$new$],
   -- A duplicate already belongs to another source. Never relabel it.
   [$old$or private.memory_unit_valid(matching) is not true then raise exception 'STALE_CONTEXT'; end if;$old$,
    $new$or private.memory_unit_valid(matching) is not true then raise exception 'STALE_CONTEXT'; end if;
   if link.subject_key is not null and private.chat_link_valid(link,s.owner_id,s.relationship_id) then
     insert into private.chat_memory_links(memory_id,memory_version,anchor_id,anchor_version,subject_key)
       select id,version,link.anchor_id,link.anchor_version,link.subject_key
       from private.memory_units where id=matching;
   end if;$new$]
 ]),
 ('public.chat_request_context(uuid,uuid,uuid)'::regprocedure,array[
   [$old$jsonb_agg(jsonb_build_object('id',m.id$old$,
    $new$jsonb_agg(private.with_chat_links(jsonb_build_object('id',m.id$new$],
   [$old$else m.content end)),'[]') into memories$old$,
    $new$else m.content end))),'[]') into memories$new$]
 ]),
 ('public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb)'::regprocedure,array[
   ['result := result || jsonb_build_array(jsonb_build_object(',
    'result := result || jsonb_build_array(private.with_chat_links(jsonb_build_object('],
   [$old$else 'inferred' end$old$,$new$else 'inferred' end)$new$]
 ]),
 ('public.find_chat_memory(uuid,uuid,uuid,uuid,text[])'::regprocedure,array[
   ['min(pos) pos from unnest(p_terms)',
    'min(pos) pos,private.chat_fingerprint(p_owner,p_relationship,lower(btrim(term))) key from unnest(p_terms)'],
   ['from private.memory_units m',
    'from private.memory_units m
    left join private.chat_memory_links l on l.memory_id=m.id and l.memory_version=m.version'],
   ['where strpos(lower(m.content),keyword)>0',
    'where strpos(lower(m.content),keyword)>0
         or (l.subject_key=terms.key and private.chat_link_valid(l,p_owner,p_relationship))']
 ])
 ) as changes(signature,substitutions)
 loop
   def:=pg_get_functiondef(fn);
   foreach pair slice 1 in array edits loop
     if cardinality(string_to_array(def,pair[1]))<>2 then raise exception 'Unexpected definition: %',fn; end if;
     def:=replace(def,pair[1],pair[2]);
   end loop;
   execute def;
 end loop;
end $patch$;
commit;
