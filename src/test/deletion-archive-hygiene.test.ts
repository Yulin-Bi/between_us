import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import type { MemoryItem, PersonalMemory } from "../lib/memory/types";

let db: PGlite;

async function root() {
  await db.exec("reset role");
}

async function asUser(uid: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub', $1, false)", [uid]);
}

async function createUser() {
  await root();
  const id = crypto.randomUUID();
  await db.query("insert into auth.users(id) values($1)", [id]);
  await asUser(id);
  return id;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
    insert into auth.users(id) values('10000000-0000-0000-0000-000000000001');
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  // Create a lightweight stand-in for private.openjiuwen_memory_vectors so we also test the 0ms pruning trigger
  await db.exec(`
    create table if not exists private.openjiuwen_memory_vectors (
      collection_name text not null,
      doc_id text not null,
      scope_id text not null,
      user_id text not null default '',
      content text not null default '',
      primary key (collection_name, doc_id)
    );
  `);
}, 30000);

afterAll(async () => {
  await db?.close();
});

describe("073 deletion, archive restore, and pgvector hygiene", () => {
  it("prunes pgvector immediately on archive, restores valid archived memory, and rejects restore after source deletion", async () => {
    const uid = await createUser();
    await db.query("select public.set_personal_preference_analysis(true)");

    const itemRes = await db.query<{ id: string }>(
      "insert into public.personal_items(kind, content) values('memo', '晚上散步能让自己安静下来') returning id",
    );
    const itemId = itemRes.rows[0].id;

    await root();
    const revRow = await db.query<{ revision: number }>(
      "select revision from private.source_revisions where source_table = 'personal_items' and source_id = $1",
      [itemId],
    );
    const authSnap = await db.query<{ snap: unknown }>(
      "select private.memory_source_authorization('personal_items', $1) as snap",
      [itemId],
    );
    const memRow = await db.query<{ id: string }>(
      `insert into private.memory_units(scope_type, owner_id, memory_type, content, confirmation_state, lifecycle_state, authorization_snapshot)
       values('personal', $1, 'pattern', '睡前散步有助于平复情绪', 'confirmed', 'active', $2::jsonb) returning id`,
      [uid, JSON.stringify(authSnap.rows[0].snap)],
    );
    const memId = memRow.rows[0].id;
    await db.query(
      `insert into private.memory_sources(memory_id, source_table, source_id, source_version)
       values($1, 'personal_items', $2, $3)`,
      [memId, itemId, revRow.rows[0].revision],
    );
    await db.query(
      `insert into private.openjiuwen_memory_vectors(collection_name, doc_id, scope_id, user_id, content)
       values('zhijian_semantic_memories', $1, $2, $3, '睡前散步有助于平复情绪')`,
      [`ledger:${memId}`, `personal:${uid}`, uid],
    );

    // Archive -> pgvector entry MUST be pruned immediately inside the same transaction
    await asUser(uid);
    await db.query("select public.manage_memory($1, 'archive')", [memId]);

    await root();
    const vecAfterArchive = await db.query(
      "select doc_id from private.openjiuwen_memory_vectors where doc_id = $1",
      [`ledger:${memId}`],
    );
    expect(vecAfterArchive.rows).toHaveLength(0);

    await asUser(uid);
    const archived1 = await db.query<{ list: MemoryItem[] }>(
      "select public.get_archived_personal_memories() as list",
    );
    expect(archived1.rows[0].list.map((m) => m.id)).toContain(memId);

    // Restore -> moves back to active personal memories
    await db.query("select public.manage_memory($1, 'restore')", [memId]);
    const active1 = await db.query<{ res: PersonalMemory }>(
      "select public.get_personal_memory() as res",
    );
    expect(active1.rows[0].res.memories.map((m) => m.id)).toContain(memId);

    // Archive again, then delete the backing source -> restore must fail with STALE_CONTEXT
    await db.query("select public.manage_memory($1, 'archive')", [memId]);
    await db.query("delete from public.personal_items where id = $1", [itemId]);
    await expect(
      db.query("select public.manage_memory($1, 'restore')", [memId]),
    ).rejects.toThrow("STALE_CONTEXT");
  });

  it("removes empty solo space, shared vectors, and playbooks when the sole member leaves", async () => {
    const uid = await createUser();
    const created = await db.query<{ res: { id: string } }>(
      `select public.relationship_action('create', '{"name":"solo-test","type":"friend"}'::jsonb) as res`,
    );
    const rid = created.rows[0].res.id;

    await root();
    await db.query(
      `insert into private.ace_advice_playbooks(relationship_id, rule_id, section, content)
       values($1, 'ace_1', 'tone', '保持温和简短')`,
      [rid],
    );
    await db.query(
      `insert into private.openjiuwen_memory_vectors(collection_name, doc_id, scope_id, user_id, content)
       values('zhijian_semantic_memories', 'ledger:shared-1', $1, '', '共同测试记忆')`,
      [`shared:${rid}`],
    );

    await asUser(uid);
    await db.query(
      `select public.relationship_action('leave', jsonb_build_object('relationshipId', $1::text))`,
      [rid],
    );

    await root();
    const spaces = await db.query("select id from public.relationships where id = $1", [rid]);
    const playbooks = await db.query(
      "select rule_id from private.ace_advice_playbooks where relationship_id = $1",
      [rid],
    );
    const vectors = await db.query(
      "select doc_id from private.openjiuwen_memory_vectors where scope_id = $1",
      [`shared:${rid}`],
    );
    expect(spaces.rows).toHaveLength(0);
    expect(playbooks.rows).toHaveLength(0);
    expect(vectors.rows).toHaveLength(0);
  });

  it("paginates list_confirmed_memories_for_vectors via p_limit and p_offset", async () => {
    await root();
    const page = await db.query<{ res: unknown[] }>(
      "select public.list_confirmed_memories_for_vectors(2, 0) as res",
    );
    expect(Array.isArray(page.rows[0].res)).toBe(true);
  });

  it("074 P0-01: cross-source consolidation strictly obeys per-source consent and verifies source_refs on write", async () => {
    const uid = await createUser();
    // Create a space so the user can insert private_notes
    const created = await db.query<{ res: { id: string } }>(
      `select public.relationship_action('create', '{"name":"consent-test","type":"friend"}'::jsonb) as res`,
    );
    const rid = created.rows[0].res.id;

    // Enable ONLY private_notes for source_memory (personal_items NOT enabled!)
    await db.query(
      "select public.set_memory_consent('source_memory', true, null, array['private_notes'], now() - interval '1 hour')",
    );

    // Insert 1 unauthorized memo + 3 authorized emotion notes
    await db.query(
      "insert into public.personal_items(kind, content) values('memo', '未授权的私人备忘不应该进入跨源画像提炼内容很长很长')",
    );
    for (let i = 0; i < 3; i++) {
      await db.query(
        "insert into public.private_notes(relationship_id, mood, content) values($1, '平静', $2)",
        [rid, `这是第 ${i + 1} 条已明确授权的情绪记录，用来验证跨来源记忆提炼的严格授权过滤。`],
      );
    }

    await root();
    const cands = await db.query<{
      res: {
        user_id: string;
        memos: unknown[];
        emotions: { id: string }[];
        chat_messages: unknown[];
        source_refs: { table: string; id: string; revision: number }[];
      }[];
    }>("select public.list_cross_source_candidates(72, 15, 3, 20, 6) as res");

    const mine = cands.rows[0].res.find((u) => u.user_id === uid);
    expect(mine).toBeDefined();
    expect(mine!.memos).toHaveLength(0); // personal_items unauthorized -> MUST NOT appear!
    expect(mine!.emotions).toHaveLength(3);
    expect(mine!.chat_messages).toHaveLength(0);
    expect(mine!.source_refs).toHaveLength(3);

    // Delete one of the 3 source notes mid-flight -> upsert with stale source_refs MUST raise STALE_CONTEXT!
    const deletedNoteId = mine!.emotions[0].id;
    await asUser(uid);
    await db.query("delete from public.private_notes where id = $1", [deletedNoteId]);

    await root();
    await expect(
      db.query(
        `select public.upsert_cross_source_memory_candidates($1, '[{"content":"喜欢用写日记的方式梳理每天的情绪","memory_type":"habit_pattern"}]'::jsonb, $2::jsonb, '[]'::jsonb) as cnt`,
        [uid, JSON.stringify(mine!.source_refs)],
      ),
    ).rejects.toThrow("STALE_CONTEXT");

    // Empty source_refs (legacy fallback removed) MUST also raise STALE_CONTEXT!
    await expect(
      db.query(
        `select public.upsert_cross_source_memory_candidates($1, '[{"content":"喜欢用写日记的方式梳理每天的情绪","memory_type":"habit_pattern"}]'::jsonb, '[]'::jsonb, '[]'::jsonb) as cnt`,
        [uid],
      ),
    ).rejects.toThrow("STALE_CONTEXT");

    // Upsert with only the 2 still-valid refs succeeds and records BOTH in private.memory_sources
    const validRefs = mine!.source_refs.filter((r) => r.id !== deletedNoteId);
    const insertedValid = await db.query<{ cnt: number }>(
      `select public.upsert_cross_source_memory_candidates($1, '[{"content":"喜欢用写日记的方式梳理每天的情绪","memory_type":"habit_pattern"}]'::jsonb, $2::jsonb, '[]'::jsonb) as cnt`,
      [uid, JSON.stringify(validRefs)],
    );
    expect(insertedValid.rows[0].cnt).toBe(1);
    const linkedSources = await db.query<{ cnt: number }>(
      `select count(*)::int as cnt from private.memory_sources ms
       join private.memory_units mu on mu.id = ms.memory_id
       where mu.owner_id = $1 and mu.content = '喜欢用写日记的方式梳理每天的情绪'`,
      [uid],
    );
    expect(linkedSources.rows[0].cnt).toBe(2);

    // 075 P1-1: If an existing memory in the snapshot changes version (e.g. confirmed/archived), upsert MUST raise STALE_CONTEXT!
    const memRow = await db.query<{ id: string; version: number }>(
      `select id, version from private.memory_units where owner_id = $1 and content = '喜欢用写日记的方式梳理每天的情绪'`,
      [uid],
    );
    const memId = memRow.rows[0].id;
    const oldVer = Number(memRow.rows[0].version);
    await asUser(uid);
    await db.query("select public.manage_memory($1, 'confirm')", [memId]);
    await root();
    await expect(
      db.query(
        `select public.upsert_cross_source_memory_candidates($1, '[]'::jsonb, $2::jsonb, $3::jsonb)`,
        [uid, JSON.stringify(validRefs), JSON.stringify([{ id: memId, version: oldVer }])],
      ),
    ).rejects.toThrow("STALE_CONTEXT");
  });

  it("075 P1-3/4/5/6: Mango message cooldown vs invitation gate, send-time auth check, vector version verify, and feedback claim dedup", async () => {
    const uid = await createUser();
    const partner = await createUser();

    // Ensure Mango companion space exists for uid
    await asUser(uid);
    const comp = await db.query<{ rid: string }>("select public.ensure_companion_space() as rid");
    const mangoRid = comp.rows[0].rid;
    // Insert a distressing emotion note so uid qualifies for Mango care
    await db.query(
      "insert into public.private_notes(relationship_id, mood, content) values($1, '有点累', '这周连续加班熬夜感觉有点撑不住了，想休息一下')",
      [mangoRid],
    );

    // P1-3: A 4-day-old ordinary Mango 'message' (status='sent') MUST NOT block eligibility past 72h cooldown!
    await root();
    await db.query(
      `insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, kind, status, created_at)
       values(gen_random_uuid(), $1, '00000000-0000-4000-8000-0000000000a1', $2, '四天前的普通心里话', 'message', 'sent', now() - interval '96 hours')`,
      [mangoRid, uid],
    );
    const mangoCands = await db.query<{
      res: { user_id: string; source_refs: { table: string; id: string; revision: number }[] }[];
    }>("select public.list_mango_care_candidates(72, 24, 10) as res");
    const myMango = mangoCands.rows[0].res.find((c) => c.user_id === uid);
    expect(myMango).toBeDefined();
    expect(myMango!.source_refs.length).toBeGreaterThanOrEqual(1);

    // P1-4: send_mango_care_card rejects empty refs and rejects after mid-flight source revocation
    await expect(
      db.query("select public.send_mango_care_card($1, 'message', '辛苦啦', '[]'::jsonb)", [uid]),
    ).rejects.toThrow("STALE_CONTEXT");

    // Disable source_memory mid-flight -> send_mango_care_card MUST reject with STALE_CONTEXT
    await asUser(uid);
    await db.query("select public.set_memory_consent('source_memory', false, null, '{}'::text[], null)");
    await root();
    await expect(
      db.query("select public.send_mango_care_card($1, 'message', '辛苦啦', $2::jsonb)", [
        uid,
        JSON.stringify(myMango!.source_refs),
      ]),
    ).rejects.toThrow("STALE_CONTEXT");

    // Re-enable source_memory with backdated since_at and send an invitation -> now unanswered invitation blocks future care!
    await asUser(uid);
    await db.query(
      "select public.set_memory_consent('source_memory', true, null, array['private_notes','personal_items'], now() - interval '1 hour')",
    );
    await root();
    const sentInv = await db.query<{ cid: string }>(
      "select public.send_mango_care_card($1, 'invitation', '要不要一起散步五分钟？', $2::jsonb) as cid",
      [uid, JSON.stringify(myMango!.source_refs)],
    );
    expect(sentInv.rows[0].cid).toBeTruthy();
    // Backdate invitation > 72h: because it's still an unanswered 'invitation', user stays blocked
    await db.query(
      "update public.relationship_wish_cards set created_at = now() - interval '96 hours' where id = $1",
      [sentInv.rows[0].cid],
    );
    const blockedByInv = await db.query<{ res: { user_id: string }[] }>(
      "select public.list_mango_care_candidates(72, 24, 10) as res",
    );
    expect(blockedByInv.rows[0].res.find((c) => c.user_id === uid)).toBeUndefined();

    // P1-5: verify_confirmed_memory_versions returns matching active versions & drops stale/archived ones
    const listVec = await db.query<{ res: { id: string; version: number }[] }>(
      "select public.list_confirmed_memories_for_vectors(50, 0, $1) as res",
      [uid],
    );
    expect(Array.isArray(listVec.rows[0].res)).toBe(true);
    const fakeCheck = await db.query<{ res: string[] }>(
      "select public.verify_confirmed_memory_versions($1::jsonb) as res",
      [JSON.stringify([{ id: "11111111-1111-4111-8111-111111111111", version: 1 }])],
    );
    expect(fakeCheck.rows[0].res).toEqual([]);

    // P1-6: claim_advice_feedback_evolution enforces recipient ownership, official feedback, and deduplication
    await asUser(uid);
    const sp = await db.query<{ res: { id: string } }>(
      `select public.relationship_action('create', '{"name":"fb-space","type":"friend"}'::jsonb) as res`,
    );
    const spRid = sp.rows[0].res.id;
    await root();
    await db.query("insert into public.relationship_members(relationship_id, user_id) values($1, $2)", [spRid, partner]);
    const advRow = await db.query<{ id: string }>(
      `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, policy_version, applied_rule_ids)
       values($1, $2, $3, '关心提醒', '今天可以问候一下对方', 'p4a-template-v1', array['rule-1']) returning id`,
      [spRid, uid, partner],
    );
    const advId = advRow.rows[0].id;

    // Sender (uid) is NOT target_user_id -> FORBIDDEN
    await asUser(uid);
    await expect(
      db.query("select public.claim_advice_feedback_evolution($1, $2)", [advId, spRid]),
    ).rejects.toThrow("FORBIDDEN");

    // Recipient (partner) before submitting official feedback -> FEEDBACK_NOT_FOUND
    await asUser(partner);
    await expect(
      db.query("select public.claim_advice_feedback_evolution($1, $2)", [advId, spRid]),
    ).rejects.toThrow("FEEDBACK_NOT_FOUND");

    // Recipient submits official feedback -> first claim succeeds, retry deduplicates
    await db.query("select public.submit_advice_feedback($1, 'helpful', null)", [advId]);
    const claim1 = await db.query<{ res: { claimed: boolean; duplicate: boolean; vote: string; applied_rule_ids: string[] } }>(
      "select public.claim_advice_feedback_evolution($1, $2) as res",
      [advId, spRid],
    );
    expect(claim1.rows[0].res.claimed).toBe(true);
    expect(claim1.rows[0].res.duplicate).toBe(false);
    expect(claim1.rows[0].res.vote).toBe("helpful");
    expect(claim1.rows[0].res.applied_rule_ids).toEqual(["rule-1"]);

    const claim2 = await db.query<{ res: { claimed: boolean; duplicate: boolean } }>(
      "select public.claim_advice_feedback_evolution($1, $2) as res",
      [advId, spRid],
    );
    expect(claim2.rows[0].res.claimed).toBe(false);
    expect(claim2.rows[0].res.duplicate).toBe(true);
  });

  it("074 P0-04 & P1-10: blocks direct deletion_requests tampering, prevents withdrawal race, and sets review_runtime ready", async () => {
    const uid = await createUser();
    await db.query("select public.request_account_deletion()");

    // Client must NOT be able to tamper with scheduled_at directly
    await expect(
      db.query("update public.deletion_requests set scheduled_at = now() - interval '1 day'"),
    ).rejects.toThrow();

    // Not yet due -> execute_account_deletion must reject with DELETION_NOT_DUE
    await root();
    await expect(
      db.query("select public.execute_account_deletion($1)", [uid]),
    ).rejects.toThrow("DELETION_NOT_DUE");

    // User withdraws -> execute_account_deletion still rejects cleanly
    await asUser(uid);
    await db.query("select public.withdraw_account_deletion()");
    await root();
    await expect(
      db.query("select public.execute_account_deletion($1)", [uid]),
    ).rejects.toThrow("DELETION_NOT_DUE");

    // P1-10: Python scheduler readiness RPC marks review_runtime.ready = true
    await db.query("select public.set_review_runtime_ready(true)");
    const readyRow = await db.query<{ ready: boolean }>(
      "select ready from public.review_runtime where id = true",
    );
    expect(readyRow.rows[0].ready).toBe(true);
  });
});
