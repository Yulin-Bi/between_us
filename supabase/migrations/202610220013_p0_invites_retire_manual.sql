begin;

-- Metadata only: tokens and hashes are never exposed. Base table stays deny-all.
create function public.list_relationship_invites(rid uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
  if auth.uid() is null or rid is null or not private.is_member(rid) then
    raise exception 'FORBIDDEN';
  end if;
  return coalesce((select jsonb_agg(to_jsonb(i) order by i.created_at desc,i.id desc) from (
    select id,created_at,expires_at,used_at,revoked_at,
      case when used_at is not null then 'accepted'
           when revoked_at is not null then 'revoked'
           when expires_at<=now() then 'expired' else 'pending' end as status
    from public.relationship_invites where relationship_id=rid
    order by created_at desc,id desc limit 10
  ) i),'[]'::jsonb);
end $$;
revoke all on function public.list_relationship_invites(uuid) from public,anon;
grant execute on function public.list_relationship_invites(uuid) to authenticated;

-- Manual generation is retired. Preserve legacy rows and their read/delete policies.
drop function public.set_ai_permission(text,boolean);
drop function public.save_insight_admin(uuid,text,uuid,integer,text,integer);

commit;
