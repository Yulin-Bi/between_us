-- Run inside a rollback-only test transaction, with the optional pgvector schema.
do $test$
declare
  a uuid:=gen_random_uuid(); b uuid:=gen_random_uuid(); r uuid:=gen_random_uuid();
  card uuid:=gen_random_uuid(); agreement uuid:=gen_random_uuid(); artifact uuid:=gen_random_uuid();
  u uuid; event uuid; token uuid; prior uuid; current_id uuid;
  title_text text:='周六傍晚一起在公园散步';
  display text:='共同约定（待完成）：'||title_text;
  scope text:='shared:'||r;
  projection jsonb:='{"version":1,"model":"text-embedding-v3","dim":1024}';
  initial jsonb; ticket jsonb; change record; fault text;
begin
  insert into auth.users(id) values(a),(b);
  insert into public.relationships(id,created_by,name,type) values(r,a,'synthetic','friend');
  insert into public.relationship_members(relationship_id,user_id) values(r,a),(r,b);
  foreach u in array array[a,b] loop
    perform set_config('request.jwt.claim.sub',u::text,true);
    perform public.set_memory_consent('space_memory',true,r,
      array['relationship_wish_cards','lightweight_agreements'],now()-interval '1 hour');
  end loop;
  insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status,kind)
    values(card,r,a,b,'散步计划','accepted','invitation');
  insert into public.lightweight_agreements(id,card_id,relationship_id,title)
    values(agreement,card,r,title_text);
  -- Do not claim unrelated events in a populated rehearsal database.
  update private.memory_outbox set status='running',attempts=1,lease_token=gen_random_uuid(),
    lease_until=clock_timestamp()+interval '5 minutes'
    where event_type='upsert' and source_id=agreement and status='pending'
    returning id,lease_token into strict event,token;
  perform public.extraction_job_context(event,token);
  current_id:=public.finish_extraction_job(event,token,jsonb_build_object(
    'type','shared_fact','concise_content',title_text,
    'factual_basis',jsonb_build_array(jsonb_build_object('source_id',agreement,'quote',title_text))));
  ticket:=public.claim_vector_changes(a,32)->0;
  if ticket->>'content' is distinct from display then raise exception 'initial display'; end if;
  perform public.ack_vector_changes(array[(ticket->>'ticket')::uuid]);

  insert into private.openjiuwen_vector_collections(collection_name,metadata_json)
    values('zhijian_semantic_memories',jsonb_build_object('agreement_projection',projection))
    on conflict(collection_name) do update set metadata_json=excluded.metadata_json;
  initial:=jsonb_build_object(
    'source','supabase_ledger','memory_type','shared_fact','ledger_version',1,'agreement_projection',projection,
    'content_hash',encode(sha256(convert_to(scope||chr(31)||chr(31)||display,'UTF8')),'hex'),
    'embedding_hash',encode(sha256(convert_to(scope||chr(31)||chr(31)||'共同约定：'||title_text,'UTF8')),'hex'));
  insert into private.openjiuwen_memory_vectors(collection_name,doc_id,scope_id,user_id,content,embedding,metadata)
    values('zhijian_semantic_memories','ledger:'||current_id,scope,'',display,
      array_fill(1::real,array[1024])::extensions.vector,initial);
  insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id)
    values('proposal',artifact,a,r);
  insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
    values('proposal',artifact,'memory','memory_units',current_id,1);

  -- Each subtransaction rolls back its own injected failure and source edit.
  foreach fault in array array['legacy','model','dim','version','title','hash','scope','embedding_hash'] loop
    begin
      update private.openjiuwen_memory_vectors set metadata=case fault
        when 'legacy' then initial-'agreement_projection'
        when 'model' then jsonb_set(initial,'{agreement_projection,model}','"other"')
        when 'dim' then jsonb_set(initial,'{agreement_projection,dim}','512')
        when 'version' then jsonb_set(initial,'{ledger_version}','2')
        when 'hash' then initial-'content_hash'
        when 'embedding_hash' then initial-'embedding_hash'
        else initial end,
        scope_id=case fault when 'scope' then 'shared:'||gen_random_uuid() else scope end
        where doc_id='ledger:'||current_id;
      update public.lightweight_agreements set sender_done=true,
        title=case fault when 'title' then title_text||'！' else title_text end where id=agreement;
      if exists(select from private.openjiuwen_memory_vectors where doc_id='ledger:'||current_id or scope_id=scope)
        or not exists(select from private.memory_outbox where source_id=agreement and source_version=2
          and event_type='upsert' and status='pending')
      then raise exception 'failed to fall back for %',fault; end if;
      raise sqlstate 'Z0001';
    exception when sqlstate 'Z0001' then null;
    end;
  end loop;

  for change in select * from (values
    (true,false,'一方已完成'),(true,true,'双方已完成'),(false,true,'一方已完成'),(false,false,'待完成')
  ) as data(sender,recipient,label) loop
    prior:=current_id;
    update public.lightweight_agreements set sender_done=change.sender,recipient_done=change.recipient
      where id=agreement;
    display:='共同约定（'||change.label||'）：'||title_text;
    ticket:=public.claim_vector_changes(a,32)->0;
    current_id:=(ticket->>'id')::uuid;
    if current_id is null or current_id=prior or ticket->>'content' is distinct from display
       or (select context_allowed from private.context_artifacts where artifact_id=artifact)
       or exists(select from private.openjiuwen_memory_vectors where doc_id='ledger:'||prior)
       or public.verify_confirmed_memory_versions(jsonb_build_array(
          jsonb_build_object('id',prior,'version',1),jsonb_build_object('id',current_id,'version',1)))
          is distinct from jsonb_build_array(current_id)
    then raise exception 'incorrect authorization, context or ticket after %',change.label; end if;
    if not exists(select from private.openjiuwen_memory_vectors
      where doc_id='ledger:'||current_id and scope_id=scope and content=display
        and metadata->>'ledger_version'=ticket->>'version'
        and metadata->>'embedding_hash'=initial->>'embedding_hash'
        and metadata->>'content_hash'=encode(sha256(convert_to(scope||chr(31)||chr(31)||display,'UTF8')),'hex')
        and embedding::text=(array_fill(1::real,array[1024])::extensions.vector)::text)
    then raise exception 'incorrect vector after %',change.label; end if;
    perform public.ack_vector_changes(array[(ticket->>'ticket')::uuid]);
  end loop;

  perform public.set_memory_consent('space_memory',false,r,array['relationship_wish_cards','lightweight_agreements'],now());
  update public.lightweight_agreements set sender_done=true where id=agreement;
  if private.memory_unit_valid(current_id)
    or exists(select from private.openjiuwen_memory_vectors where scope_id=scope)
    or exists(select from private.memory_outbox where source_id=agreement and status='pending' and event_type='upsert')
  then raise exception 'revoked agreement survived'; end if;
end $test$;
