begin;
set local lock_timeout='4s';

-- The statement-level joint_gate already holds the exclusive AI write lock.
-- Keep the previous vector only in this transaction, never as a second cache.
-- The source revision upsert still invalidates all old dependencies and vectors.
create or replace function private.joint_source_after() returns trigger
language plpgsql security definer set search_path='' as $$
declare
  d jsonb;
  uid uuid;
  scope text;
  previous record;
  snapshot jsonb;
  e private.memory_outbox;
  mid uuid;
  body text;
  ver bigint;
  stamp timestamptz;
begin
  d:=case when TG_OP='DELETE' then to_jsonb(old) else to_jsonb(new) end;
  if TG_TABLE_NAME='proposals' then
    select created_by into uid from public.negotiations where id=(d->>'negotiation_id')::uuid;
  else
    select sender_id into uid from public.relationship_wish_cards where id=(d->>'card_id')::uuid;
  end if;
  uid:=coalesce(uid,(select owner_id from private.source_revisions
    where source_table=TG_TABLE_NAME::text collate "default" and source_id=(d->>'id')::uuid));

  if TG_TABLE_NAME='lightweight_agreements' and TG_OP='UPDATE' then
    if (new.sender_done,new.recipient_done) is distinct from (old.sender_done,old.recipient_done)
       and (d - array['sender_done','recipient_done','revision']) =
           (to_jsonb(old) - array['sender_done','recipient_done','revision'])
       and to_regclass('private.openjiuwen_memory_vectors') is not null
       and to_regclass('private.openjiuwen_vector_collections') is not null then
      scope:='shared:'||old.relationship_id;
      body:='共同约定（'||case when old.sender_done and old.recipient_done then '双方已完成'
        when old.sender_done or old.recipient_done then '一方已完成' else '待完成' end||'）：'||old.title;
      -- pgvector is optional. A legacy row or a different embedding deployment
      -- must take the normal asynchronous path, even for an identical title.
      begin
        select m.authorization_snapshot, v.embedding, v.metadata->'agreement_projection' as projection,
               v.metadata->>'embedding_hash' as embedding_hash
          into previous
        from private.memory_sources s
        join private.memory_units m on m.id=s.memory_id
        join private.openjiuwen_memory_vectors v on v.doc_id='ledger:'||m.id
          and v.collection_name='zhijian_semantic_memories'
        join private.openjiuwen_vector_collections c on c.collection_name=v.collection_name
        where s.source_table='lightweight_agreements' and s.source_id=old.id and s.source_version=old.revision
          and m.scope_type='shared' and m.relationship_id=old.relationship_id and m.memory_type='shared_fact'
          and m.lifecycle_state='active' and m.confirmation_state='confirmed' and m.content=old.title
          and m.factual_basis->0->>'source_id'=old.id::text
          and not exists(select from private.memory_sources x where x.memory_id=m.id
            and (x.source_table,x.source_id)<>(s.source_table,s.source_id))
          and v.scope_id=scope and v.user_id='' and v.content=body
          and v.metadata->>'source'='supabase_ledger' and v.metadata->>'ledger_version'=m.version::text
          and v.metadata->'agreement_projection'=c.metadata_json->'agreement_projection'
          and v.metadata#>>'{agreement_projection,version}'='1'
          and length(v.metadata#>>'{agreement_projection,model}')>0
          and v.metadata#>>'{agreement_projection,dim}'=extensions.vector_dims(v.embedding)::text
          and v.metadata->>'content_hash'=encode(sha256(convert_to(scope||chr(31)||chr(31)||body,'UTF8')),'hex')
          and v.metadata->>'embedding_hash'=encode(sha256(convert_to(scope||chr(31)||chr(31)||'共同约定：'||old.title,'UTF8')),'hex')
          and private.memory_unit_valid(m.id)
        limit 1;
        if found then snapshot:=previous.authorization_snapshot; end if;
      exception when undefined_table or undefined_column or undefined_function or invalid_schema_name then
        snapshot:=null;
      end;
    end if;
  end if;

  insert into private.source_revisions(source_table,source_id,owner_id,relationship_id,revision,deleted,origin_at)
  values(TG_TABLE_NAME,(d->>'id')::uuid,uid,(d->>'relationship_id')::uuid,
    (d->>'revision')::bigint+case when TG_OP='DELETE' then 1 else 0 end,TG_OP='DELETE',(d->>'created_at')::timestamptz)
  on conflict(source_table,source_id) do update
    set revision=excluded.revision,deleted=excluded.deleted,changed_at=clock_timestamp();

  if snapshot is null then return null; end if;
  -- Claim only the newly enqueued revision. Re-use the regular authorization,
  -- evidence and finish checks. A failed fast path leaves the job pending.
  begin
    update private.memory_outbox set status='running',attempts=1,lease_token=gen_random_uuid(),
      lease_until=clock_timestamp()+interval '5 minutes'
    where event_type='upsert' and generation_key='lightweight_agreements:'||new.id||':'||new.revision||':'||md5(snapshot::text)
      and source_table='lightweight_agreements' and source_id=new.id and source_version=new.revision
      and p3_kind='extract' and status='pending' and attempts=0 and retry_at<=now()
      and authorization_snapshot=snapshot returning * into e;
    if not found then return null; end if;
    perform public.extraction_job_context(e.id,e.lease_token);
    mid:=public.finish_extraction_job(e.id,e.lease_token,jsonb_build_object(
      'type','shared_fact','concise_content',new.title,
      'factual_basis',jsonb_build_array(jsonb_build_object('source_id',new.id,'quote',left(new.title,160)))));
    select private.format_validated_shared_memory(m),m.version,m.updated_at into strict body,ver,stamp
    from private.memory_units m join private.memory_sources s on s.memory_id=m.id
    where m.id=mid and m.authorization_snapshot=snapshot and m.content=new.title
      and s.source_table='lightweight_agreements' and s.source_id=new.id and s.source_version=new.revision
      and private.memory_unit_valid(mid);

    -- Keep the ordinary vector_changes ticket: the worker rechecks the current
    -- version, full display hash and its own model configuration before skipping.
    insert into private.openjiuwen_memory_vectors(collection_name,doc_id,scope_id,user_id,content,embedding,metadata)
    values('zhijian_semantic_memories','ledger:'||mid,scope,'',body,previous.embedding,jsonb_build_object(
      'source','supabase_ledger','memory_type','shared_fact','scope_id',scope,'user_id','',
      'updated_at',stamp,'ledger_version',ver,'agreement_projection',previous.projection,
      'embedding_hash',previous.embedding_hash,
      'content_hash',encode(sha256(convert_to(scope||chr(31)||chr(31)||body,'UTF8')),'hex')));
  exception when raise_exception or data_exception or integrity_constraint_violation or no_data_found
    or undefined_table or undefined_column or undefined_function then
    return null;
  end;
  return null;
end $$;
revoke all on function private.joint_source_after() from public,anon,authenticated,service_role;
commit;
