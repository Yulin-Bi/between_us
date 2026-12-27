begin;
set local lock_timeout = '4s';

-- Keep REST access intact. None of these tables has an active client listener.
-- In particular a vote deletion must not publish (proposal_id, user_id).
do $$
declare
  unused_table text;
begin
  for unused_table in
    select tablename from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public'
      and tablename in ('proposal_votes', 'relationship_advice', 'wish_card_replies')
  loop
    execute format('alter publication supabase_realtime drop table public.%I', unused_table);
  end loop;
end $$;
commit;
