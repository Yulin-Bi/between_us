-- Optional one-hop search. The caller chooses the terms; the existing exact,
-- aggregate and paged search paths are deliberately unchanged.
begin;
set local lock_timeout='4s';

-- Keep adjacent Han characters and whole identifiers, never cross a word
-- boundary. Bound each index key even for a pasted 4000-character URL.
create function private.item_search_fragments(p_text text) returns text[]
language sql immutable strict parallel safe set search_path='' as $$
  select coalesce(array_agg(distinct part order by part),'{}'::text[]) from (
    select a||b part from (
      select c a,lead(c) over (order by ord) b
      from unnest(string_to_array(p_text collate "C",null)) with ordinality as chars(c,ord)
    ) adjacent where a||b ~ '^[㐀-䶿一-鿿]{2}$'
    union all
    select m[1] from regexp_matches(lower(p_text collate "C"),'([a-z0-9]+(?:[-_][a-z0-9]+)*)','g') m
     where length(m[1]) between 2 and 64
  ) tokens
$$;
revoke all on function private.item_search_fragments(text) from public,anon;
-- Required for index maintenance on direct writes. Only its text input is read.
grant execute on function private.item_search_fragments(text) to authenticated,service_role;

create index personal_items_fragments on public.personal_items using gin(private.item_search_fragments(content));

create function private.related_item_candidates(p_owner uuid,p_terms text[],p_kind text,p_limit integer)
returns table(id uuid,revision bigint,body jsonb)
language sql stable set search_path='' set plan_cache_mode=force_custom_plan as $$
  with terms as materialized (
    select distinct lower(btrim(t) collate "C") term,private.item_search_fragments(btrim(t)) parts,
           btrim(t) collate "C" ~ '^[a-zA-Z0-9_-]*[0-9][a-zA-Z0-9_-]*$' is_code
    from unnest(p_terms) t where length(btrim(t)) between 2 and 32
  ), needles as materialized (
    select array(select distinct unnest(parts) from terms) parts
  ), seeds as materialized (
    select i.id,i.created_at,i.content,rank.score
    from public.personal_items i
    cross join lateral (
      -- A broad term may admit a row whose identifier only contains a
      -- shorter requested code. Score the code as a whole token, not a
      -- prefix. Only inspect identifiers after the cheap substring check.
      select max(case when exact then 1.0 when is_code then 0
                   else (select count(*)::real from unnest(parts) f
                         where strpos(lower(i.content collate "C"),f)>0)/nullif(cardinality(parts),0) end)
             + 0.2 * greatest(0,count(*) filter(where exact)-1) score
      from (
        select t.*,case when strpos(lower(i.content collate "C"),t.term)=0 then false
                        when t.is_code then exists(
                          select from regexp_matches(lower(i.content collate "C"),
                            '([a-z0-9]+(?:[-_][a-z0-9]+)*)','g') m where m[1]=t.term)
                        else true end as exact
        from terms t
        offset 0 -- Evaluate each exact match once for scoring and the multi-term bonus.
      ) hits
    ) rank
    where i.owner_id=p_owner and (p_kind is null or i.kind=p_kind)
      and private.item_search_fragments(i.content) && (select parts from needles)
      and rank.score>=0.5
    order by rank.score desc,i.created_at desc,i.id desc limit 12
  ), direct as materialized (
    select s.id,s.content,row_number() over(order by score desc,created_at desc,id desc) pos
    from seeds s
  ), anchors as materialized (
    -- Probe at most 64 distinct anchors. Full identifiers come first.
    -- Ignore short numbers (often quantities) and the original query.
    select f,min(s.pos) as seed_pos,length(f)>=4 and f ~ '[0-9]' as is_code
    from direct s cross join lateral unnest(private.item_search_fragments(s.content)) f
    where not (f=any((select parts from needles)::text[])) and f !~ '^[0-9]{1,3}$'
    group by f order by is_code desc,seed_pos,length(f) desc,f limit 64
  ), links as (
    -- Frequency is local to the authorized scope. Stop counting when
    -- there are already too many matches to justify using an anchor.
    select b.id,coalesce(min(a.seed_pos) filter(where a.is_code),min(a.seed_pos)) seed_pos,
           bool_or(a.is_code) as code,
           sum((case when a.is_code then 3 else 1 end)::real/b.freq) score
    from anchors a cross join lateral (
      select hit.id,count(*) over () freq from (
        select i.id from public.personal_items i
        where i.owner_id=p_owner and (p_kind is null or i.kind=p_kind)
          and private.item_search_fragments(i.content) @> array[a.f]
        limit 13
      ) hit
    ) b where b.freq between 2 and 12 and not exists(select from direct d where d.id=b.id)
    group by b.id having bool_or(a.is_code) or count(*)>=2 or min(b.freq)=2
    order by code desc,score desc,seed_pos,b.id desc limit 18
  ), neighbors as (
    select l.*,row_number() over(order by code desc,score desc,seed_pos,i.created_at desc,i.id desc) pos
    from links l join public.personal_items i on i.id=l.id
  ), chosen as (
    -- Keep the originating seed ahead of the linked evidence. Up to
    -- two strong identifier matches can displace lower-ranked direct
    -- hits. A lone shared pair is a weak clue and comes last.
    select d.id,d.pos from direct d
    union all
    select n.id,case when n.code and n.pos<=2 then n.seed_pos+0.5 else 12+n.pos end
    from neighbors n where n.score>0.5 or n.pos<=2
  )
  select i.id,i.revision,jsonb_build_object('kind',i.kind,'content',i.content,'created_at',i.created_at,
    'due_at',i.due_at,'completed_at',i.completed_at)
  from chosen c join public.personal_items i on i.id=c.id
  where i.owner_id=p_owner and (p_kind is null or i.kind=p_kind)
  order by c.pos,i.created_at desc,i.id desc
  limit greatest(1,least(coalesce(p_limit,10),12))
$$;
revoke all on function private.related_item_candidates(uuid,text[],text,integer)
  from public,anon,authenticated,service_role;

create function public.chat_related_items(
  p_request uuid,p_token uuid,p_tool text,p_terms text[],p_limit integer
) returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uid uuid:=auth.uid();
  snap private.chat_input_snapshots;
  lim integer:=greatest(1,least(coalesce(p_limit,10),12));
  records jsonb;
  refs jsonb;
begin
  if uid is null or p_request is null or p_token is null then raise exception 'FORBIDDEN'; end if;
  snap:=private.checked_chat_input(uid,p_request,p_token);
  if p_tool is null or p_tool not in ('personal_items','personal_items_memo','personal_items_todo')
    or p_terms is null or cardinality(p_terms) not between 1 and 5 or array_ndims(p_terms)<>1
    or exists(select from unnest(p_terms) t where t is null or length(btrim(t)) not between 2 and 32)
  then raise exception 'INVALID_INPUT'; end if;

  select coalesce(jsonb_agg(body order by pos),'[]'),
         coalesce(jsonb_agg(jsonb_build_object('table','personal_items','id',id,'revision',revision)),'[]')
    into records,refs
    from private.related_item_candidates(uid,p_terms,nullif(split_part(p_tool,'_',3),''),lim)
         with ordinality as x(id,revision,body,pos);
  if records<>'[]'::jsonb then
    update private.chat_input_snapshots set tool_sources=tool_sources||refs
     where id=snap.id and jsonb_array_length(tool_sources)+jsonb_array_length(refs)<=240;
    if not found then raise exception 'RATE_LIMITED'; end if;
  end if;
  -- Mark this as the last read even when empty. No cursor or terms carry
  -- over to an unrelated follow-up.
  perform private.track_chat_page(snap.id,p_tool,'{}'::jsonb,lim,false);
  update private.chat_requests set mode='buffered' where owner_id=uid and request_id=p_request;
  return jsonb_build_object('rows',records,'has_more',false,'page',1,'limit',lim,'mode','list');
end $$;
revoke all on function public.chat_related_items(uuid,uuid,text,text[],integer) from public,anon,service_role;
grant execute on function public.chat_related_items(uuid,uuid,text,text[],integer) to authenticated;
commit;