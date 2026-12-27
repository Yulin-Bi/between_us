-- Only public state transitions. Never publish notes, messages or authorization briefs.
do $$ begin
 if exists(select 1 from pg_publication where pubname='supabase_realtime') then
  alter publication supabase_realtime add table public.negotiations,public.shared_tasks,public.relationship_members,public.proposal_votes;
 end if;
end $$;
