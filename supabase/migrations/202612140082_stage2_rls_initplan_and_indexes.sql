-- 082 (Stage 2): Rewrite all 28 RLS policies to InitPlan `(select auth.uid())`
-- and add targeted composite, partial, and FK covering indexes across hot tables.

-- ============================================================================
-- PART A: 28 RLS policies -> wrap auth.uid() in (select auth.uid()) InitPlan
-- ============================================================================

drop policy if exists feedback_read on public.advice_feedback;
create policy feedback_read on public.advice_feedback
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists message_read on public.agent_messages;
create policy message_read on public.agent_messages
  for select to authenticated
  using (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists thread_read on public.agent_threads;
create policy thread_read on public.agent_threads
  for select to authenticated
  using (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists ai_permissions_read on public.ai_permissions;
create policy ai_permissions_read on public.ai_permissions
  for select to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists contribution_versions_read on public.contribution_versions;
create policy contribution_versions_read on public.contribution_versions
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists deletion_request_own on public.deletion_requests;
create policy deletion_request_own on public.deletion_requests
  for all to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

drop policy if exists contribution_read on public.negotiation_contributions;
create policy contribution_read on public.negotiation_contributions
  for select to authenticated
  using (
    user_id = (select auth.uid())
    and exists (
      select 1
        from public.negotiations n
       where n.id = negotiation_contributions.negotiation_id
         and private.is_member(n.relationship_id)
    )
  );

drop policy if exists personal_items_read on public.personal_items;
create policy personal_items_read on public.personal_items
  for select to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists personal_items_insert on public.personal_items;
create policy personal_items_insert on public.personal_items
  for insert to authenticated
  with check (owner_id = (select auth.uid()));

drop policy if exists personal_items_update on public.personal_items;
create policy personal_items_update on public.personal_items
  for update to authenticated
  using (owner_id = (select auth.uid()))
  with check (owner_id = (select auth.uid()));

drop policy if exists personal_items_delete on public.personal_items;
create policy personal_items_delete on public.personal_items
  for delete to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists personal_reviews_delete on public.personal_reviews;
create policy personal_reviews_delete on public.personal_reviews
  for delete to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists personal_reviews_read on public.personal_reviews;
create policy personal_reviews_read on public.personal_reviews
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and exists (
      select 1
        from public.ai_permissions p
       where p.owner_id = (select auth.uid())
         and p.scope = personal_reviews.scope
         and p.enabled
    )
    and not exists (
      select 1
        from unnest(personal_reviews.relationship_ids) rid(rid)
       where not private.is_member(rid.rid)
    )
  );

drop policy if exists insights_delete on public.private_insights;
create policy insights_delete on public.private_insights
  for delete to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists insights_read on public.private_insights;
create policy insights_read on public.private_insights
  for select to authenticated
  using (
    owner_id = (select auth.uid())
    and (relationship_id is null or private.is_member(relationship_id))
    and exists (
      select 1
        from public.ai_permissions p
       where p.owner_id = (select auth.uid())
         and p.scope = private_insights.scope
         and p.enabled
         and p.version = private_insights.permission_version
    )
  );

drop policy if exists note_read on public.private_notes;
create policy note_read on public.private_notes
  for select to authenticated
  using (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists note_insert on public.private_notes;
create policy note_insert on public.private_notes
  for insert to authenticated
  with check (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists note_update on public.private_notes;
create policy note_update on public.private_notes
  for update to authenticated
  using (owner_id = (select auth.uid()) and private.is_member(relationship_id))
  with check (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists note_delete on public.private_notes;
create policy note_delete on public.private_notes
  for delete to authenticated
  using (owner_id = (select auth.uid()) and private.is_member(relationship_id));

drop policy if exists profile_read on public.profiles;
create policy profile_read on public.profiles
  for select to authenticated
  using (id = (select auth.uid()));

drop policy if exists profile_peer_read on public.profiles;
create policy profile_peer_read on public.profiles
  for select to authenticated
  using (
    exists (
      select 1
        from public.relationship_members me
        join public.relationship_members peer
          on peer.relationship_id = me.relationship_id
        join public.relationships r
          on r.id = me.relationship_id and r.status = 'active'
       where me.user_id = (select auth.uid())
         and peer.user_id = profiles.id
    )
  );

drop policy if exists profile_insert on public.profiles;
create policy profile_insert on public.profiles
  for insert to authenticated
  with check (id = (select auth.uid()));

drop policy if exists profile_update on public.profiles;
create policy profile_update on public.profiles
  for update to authenticated
  using (id = (select auth.uid()))
  with check (id = (select auth.uid()));

drop policy if exists advice_read on public.relationship_advice;
create policy advice_read on public.relationship_advice
  for select to authenticated
  using (target_user_id = (select auth.uid()));

drop policy if exists advice_update on public.relationship_advice;
create policy advice_update on public.relationship_advice
  for update to authenticated
  using (target_user_id = (select auth.uid()))
  with check (target_user_id = (select auth.uid()));

drop policy if exists advice_settings_read on public.relationship_advice_settings;
create policy advice_settings_read on public.relationship_advice_settings
  for select to authenticated
  using (owner_id = (select auth.uid()));

drop policy if exists wish_read on public.relationship_wish_cards;
create policy wish_read on public.relationship_wish_cards
  for select to authenticated
  using (
    private.is_member(relationship_id)
    and ((select auth.uid()) = sender_id or (select auth.uid()) = recipient_id)
  );

drop policy if exists review_jobs_read on public.review_jobs;
create policy review_jobs_read on public.review_jobs
  for select to authenticated
  using (owner_id = (select auth.uid()));

-- ============================================================================
-- PART B: Hot table composite, partial, and FK covering indexes
-- ============================================================================

-- Memory & context hot tables (highest seq_scan counts on live DB)
create index if not exists idx_memory_consents_owner_purpose
  on private.memory_consents (owner_id, purpose, enabled);

create index if not exists idx_memory_consents_rel
  on private.memory_consents (relationship_id)
  where relationship_id is not null;

create index if not exists idx_memory_units_owner_active
  on private.memory_units (owner_id, scope_type, confirmation_state, created_at desc)
  where lifecycle_state = 'active';

create index if not exists idx_memory_units_rel_active
  on private.memory_units (relationship_id, confirmation_state, created_at desc)
  where lifecycle_state = 'active' and relationship_id is not null;

create index if not exists idx_memory_sources_memory_id
  on private.memory_sources (memory_id);

create index if not exists idx_memory_dependencies_memory_id
  on private.memory_dependencies (memory_id);

create index if not exists idx_memory_dependencies_consent_id
  on private.memory_dependencies (consent_id);

create index if not exists idx_memory_comp_deps_memory_id
  on private.memory_comparison_dependencies (memory_id);

create index if not exists idx_memory_comp_deps_input_id
  on private.memory_comparison_dependencies (input_memory_id);

create index if not exists idx_memory_suppressions_owner_source
  on private.memory_suppressions (owner_id, source_table, source_id);

create index if not exists idx_source_revisions_owner_live
  on private.source_revisions (owner_id, changed_at desc)
  where not deleted;

create index if not exists idx_source_revisions_rel_changed
  on private.source_revisions (relationship_id, changed_at desc)
  where relationship_id is not null;

create index if not exists idx_context_artifacts_owner_rel
  on private.context_artifacts (owner_id, relationship_id);

create index if not exists idx_chat_requests_owner_rel_status
  on private.chat_requests (owner_id, relationship_id, status, created_at desc);

create index if not exists idx_memory_audit_actor_created
  on private.memory_audit (actor_id, created_at desc);

create index if not exists idx_memory_audit_memory_id
  on private.memory_audit (memory_id)
  where memory_id is not null;

-- Guarded live pgvector table indexes (only on Postgres instances with OpenJiuwen vector store)
do $$
begin
  if to_regclass('private.openjiuwen_memory_vectors') is not null then
    execute 'create index if not exists idx_openjiuwen_vec_user_scope on private.openjiuwen_memory_vectors (user_id, scope_id, collection_name)';
    execute 'create index if not exists idx_openjiuwen_vec_collection_doc on private.openjiuwen_memory_vectors (collection_name, doc_id)';
  end if;
end;
$$;

-- User-facing core public tables
create index if not exists idx_agent_messages_owner_rel_thread
  on public.agent_messages (owner_id, relationship_id, thread_id, created_at desc, id desc);

create index if not exists idx_agent_threads_owner_rel_created
  on public.agent_threads (owner_id, relationship_id, created_at desc);

create index if not exists idx_personal_items_owner_kind_due
  on public.personal_items (owner_id, kind, completed_at, due_at, created_at desc);

create index if not exists idx_private_notes_owner_rel_created
  on public.private_notes (owner_id, relationship_id, created_at desc);

create index if not exists idx_wish_cards_rel_created
  on public.relationship_wish_cards (relationship_id, created_at desc);

create index if not exists idx_wish_cards_recipient_status
  on public.relationship_wish_cards (recipient_id, status);

create index if not exists idx_wish_cards_sender
  on public.relationship_wish_cards (sender_id);

create index if not exists idx_wish_replies_card_created
  on public.wish_card_replies (card_id, created_at asc);

create index if not exists idx_wish_replies_author
  on public.wish_card_replies (author_id);

create index if not exists idx_lightweight_agreements_card_rel
  on public.lightweight_agreements (card_id, relationship_id);

create index if not exists idx_negotiations_rel_status_created
  on public.negotiations (relationship_id, status, created_at desc);

create index if not exists idx_proposals_neg_version
  on public.proposals (negotiation_id, version desc);

create index if not exists idx_proposal_votes_proposal
  on public.proposal_votes (proposal_id, user_id);

create index if not exists idx_relationship_advice_target_unread
  on public.relationship_advice (target_user_id, is_read, created_at desc);

create index if not exists idx_relationship_advice_rel_created
  on public.relationship_advice (relationship_id, created_at desc);

create index if not exists idx_relationship_invites_rel_created
  on public.relationship_invites (relationship_id, created_at desc);

create index if not exists idx_personal_reviews_owner_scope_created
  on public.personal_reviews (owner_id, scope, created_at desc);

create index if not exists idx_plaza_comments_post_created
  on public.plaza_comments (post_id, created_at asc);

create index if not exists idx_plaza_comments_author
  on public.plaza_comments (author_id);

create index if not exists idx_plaza_likes_post
  on public.plaza_post_likes (post_id);

create index if not exists idx_plaza_likes_user
  on public.plaza_post_likes (user_id);

create index if not exists idx_plaza_hidden_user_post
  on public.plaza_hidden_posts (user_id, post_id);

create index if not exists idx_drift_bottles_floating
  on public.drift_bottles (status, created_at asc)
  where status = 'floating';

create index if not exists idx_drift_bottles_picker
  on public.drift_bottles (picker_id, status)
  where picker_id is not null;

create index if not exists idx_drift_bottles_sender
  on public.drift_bottles (sender_id, created_at desc);
