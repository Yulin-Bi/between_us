create function private.save_chat_admin(actor uuid,rid uuid,tid uuid,user_text text,assistant_text text) returns uuid language plpgsql security definer set search_path='' as $$
begin
 perform 1 from public.relationships where id=rid and status='active' for update;
 if not found or not exists(select 1 from public.relationship_members where user_id=actor and relationship_id=rid) then raise exception 'FORBIDDEN'; end if;
 if tid is null then insert into public.agent_threads(relationship_id,owner_id) values(rid,actor) returning id into tid;
 elsif not exists(select 1 from public.agent_threads where id=tid and owner_id=actor and relationship_id=rid) then raise exception 'FORBIDDEN'; end if;
 insert into public.agent_messages(thread_id,relationship_id,owner_id,role,content) values(tid,rid,actor,'user',user_text),(tid,rid,actor,'assistant',assistant_text);
 return tid;
end $$;
revoke all on function private.save_chat_admin(uuid,uuid,uuid,text,text) from public,anon,authenticated;
grant execute on function private.save_chat_admin(uuid,uuid,uuid,text,text) to service_role;
create function public.save_chat_admin(actor uuid,rid uuid,tid uuid,user_text text,assistant_text text) returns uuid language sql security invoker set search_path='' as $$select private.save_chat_admin(actor,rid,tid,user_text,assistant_text);$$;
revoke all on function public.save_chat_admin(uuid,uuid,uuid,text,text) from public,anon,authenticated;
grant execute on function public.save_chat_admin(uuid,uuid,uuid,text,text) to service_role;
