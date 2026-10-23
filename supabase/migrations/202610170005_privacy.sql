create function private.erase_private_data() returns void language plpgsql security definer set search_path='' as $$
declare uid uuid:=auth.uid(); n public.negotiations;
begin
 if uid is null then raise exception 'UNAUTHENTICATED'; end if;
 for n in select * from public.negotiations where id in(select negotiation_id from public.negotiation_contributions where user_id=uid) order by id for update loop
  if n.status<>'AGREED' then
   update public.negotiations set status='CANCELLED',current_version=current_version+1,generation_id=null where id=n.id;
   update public.proposals set status='invalidated' where negotiation_id=n.id;
   update public.negotiation_contributions set approved_brief=null,approved_at=null,revoked_at=now() where negotiation_id=n.id;
  end if;
 end loop;
 delete from public.negotiation_contributions where user_id=uid;
 delete from public.private_notes where owner_id=uid;
 delete from public.agent_threads where owner_id=uid;
end $$;
revoke all on function private.erase_private_data() from public,anon;
grant execute on function private.erase_private_data() to authenticated;
create function public.erase_private_data() returns void language sql security invoker set search_path='' as $$select private.erase_private_data();$$;
revoke all on function public.erase_private_data() from public,anon;
grant execute on function public.erase_private_data() to authenticated;
