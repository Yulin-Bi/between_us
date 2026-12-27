-- Client keeps the same UUID for a retry. Existing RLS and source revision
-- triggers also protect the conflict path: never update or resurrect a note.
begin;
create function public.create_private_note(
  p_owner uuid,p_id uuid,p_relationship uuid,p_content text,p_mood text
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare n public.private_notes;
begin
  if p_owner is null or auth.uid() is distinct from p_owner then
    raise exception 'ACCOUNT_CHANGED';
  end if;
  insert into public.private_notes(id,relationship_id,content,mood)
    values(p_id,p_relationship,p_content,p_mood)
    on conflict(id) do nothing returning * into n;
  if not found then
    select * into n from public.private_notes
      where id=p_id and owner_id=p_owner and relationship_id=p_relationship
        and content=p_content and mood=p_mood and revision=1;
    if not found then raise exception 'NOTE_CONFLICT'; end if;
  end if;
  return jsonb_build_object('id',n.id,'relationship_id',n.relationship_id,'content',n.content,
                            'mood',n.mood,'created_at',n.created_at,'revision',n.revision);
end $$;
revoke all on function public.create_private_note(uuid,uuid,uuid,text,text) from public,anon,service_role;
grant execute on function public.create_private_note(uuid,uuid,uuid,text,text) to authenticated;
notify pgrst, 'reload schema';
commit;
