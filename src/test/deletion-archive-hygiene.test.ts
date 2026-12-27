import { changeMemory, seedMemoryConsent } from "./consent-fixtures";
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

type MemoryBatch = {
  user_id: string;
  memos: { id: string }[];
  emotions: { id: string }[];
  chat_messages: unknown[];
  source_refs: { table: string; id: string; revision: number }[];
  existing_memory_refs: { id: string; version: number }[];
  checkpoint: { has_more: boolean; inputs_hash: string; pending_through: string | null };
};

async function memoryBatch(uid: string, minItems = 3) {
  const { rows } = await db.query<{ res: MemoryBatch[] }>(
    "select public.list_cross_source_candidates(72,15,$1,20,6) as res", [minItems],
  );
  return rows[0].res.find((batch) => batch.user_id === uid);
}

async function finishMemoryBatch(batch: MemoryBatch, candidates: { content: string }[] = []) {
  const { rows } = await db.query<{ count: number }>(
    "select public.finish_cross_source_memory_batch($1,$2::jsonb,$3::jsonb,$4::jsonb,$5::jsonb) as count",
    [batch.user_id, JSON.stringify(candidates), JSON.stringify(batch.source_refs),
      JSON.stringify(batch.existing_memory_refs), JSON.stringify(batch.checkpoint)],
  );
  return rows[0].count;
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
    const sources = () => db.query<{ items: { id: string }[] }>(
      "select public.get_memory_sources($1) as items", [memId],
    );
    expect((await sources()).rows[0].items.map((item) => item.id)).toEqual([itemId]);
    const stranger = await createUser();
    expect(stranger).not.toBe(uid);
    await expect(sources()).rejects.toThrow("FORBIDDEN");
    await asUser(uid);
    const page = (archived: boolean) => db.query<{ list: MemoryItem[] }>(
      "select public.personal_portraits($1,null,null,$2)->'memories' as list",
      [archived, memId],
    );
    expect((await page(true)).rows[0].list.map((m) => m.id)).toEqual([memId]);
    expect((await page(false)).rows[0].list).toEqual([]);

    // Restore -> moves back to active personal memories
    await db.query("select public.manage_memory($1, 'restore')", [memId]);
    const active1 = await db.query<{ res: PersonalMemory }>(
      "select public.get_personal_memory() as res",
    );
    expect(active1.rows[0].res.memories.map((m) => m.id)).toContain(memId);
    const exported = async () => {
      const { rows } = await db.query<{
        page: { state: Omit<PersonalMemory, "memories">; memories: MemoryItem[]; next: string | null };
      }>("select public.export_personal_memory_page(null) as page");
      return rows[0].page;
    };
    const { state, memories, next } = await exported();
    expect(state.pending_portrait_count).toBe(0);
    expect({ ...state, memories }).toEqual({
      ...active1.rows[0].res,
      pending_portrait_count: 0,
    });
    expect(next).toBeNull();
    await asUser(stranger);
    expect((await exported()).memories).toEqual([]);
    await asUser(uid);
    expect((await page(false)).rows[0].list.map((m) => m.id)).toEqual([memId]);

    // Archive again, then delete the backing source -> restore must fail with STALE_CONTEXT
    await db.query("select public.manage_memory($1, 'archive')", [memId]);
    expect((await exported()).memories).toEqual([]);
    await db.query("delete from public.personal_items where id = $1", [itemId]);
    expect((await page(true)).rows[0].list).toEqual([]);
    await expect(sources()).rejects.toThrow("STALE_CONTEXT");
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
      `insert into private.ace_advice_playbooks(relationship_id, recipient_id, rule_id, section, content)
       values($1, $2, 'ace_1', 'tone', '保持温和简短')`,
      [rid, uid],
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

  it("reads the current vector ledger by cursor", async () => {
    await root();
    const page = await db.query<{ res: unknown[] }>(
      "select public.vector_ledger_page(2, null) as res",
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
    await seedMemoryConsent(db, "select public.set_memory_consent('source_memory', true, null, array['private_notes'], now() - interval '1 hour')",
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
    const mine = await memoryBatch(uid);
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
    await expect(finishMemoryBatch(mine!)).rejects.toThrow("STALE_CONTEXT");
    await expect(finishMemoryBatch({ ...mine!, source_refs: [] })).rejects.toThrow("STALE_CONTEXT");
    const remaining = await memoryBatch(uid, 1);
    const {inputs_hash: oldHash, ...oldProgress} = mine!.checkpoint;
    const {inputs_hash: newHash, ...newProgress} = remaining!.checkpoint;
    expect(newProgress).toEqual(oldProgress);
    expect(newHash).not.toBe(oldHash);
    expect(remaining!.emotions).toHaveLength(2);
    const first = { content: "喜欢用写日记的方式梳理每天的情绪" };
    expect(await finishMemoryBatch(remaining!, [first])).toBe(1);
    const linkedSources = await db.query<{ cnt: number }>(
      `select count(*)::int as cnt from private.memory_sources ms
       join private.memory_units mu on mu.id = ms.memory_id
       where mu.owner_id = $1 and mu.content = '喜欢用写日记的方式梳理每天的情绪'`,
      [uid],
    );
    expect(linkedSources.rows[0].cnt).toBe(2);

    const memRow = await db.query<{ id: string }>(
      `select id from private.memory_units where owner_id = $1 and content = '喜欢用写日记的方式梳理每天的情绪'`,
      [uid],
    );
    const memId = memRow.rows[0].id;
    await asUser(uid);
    await db.query(
      "insert into public.private_notes(relationship_id,mood,content) values($1,'平静','后续的情绪记录提供了额外来源，用来检查派生画像的依赖。')",
      [rid],
    );
    await root();
    await db.query("update private.user_worker_state set last_memory_consolidated_at=now()-interval '4 days' where user_id=$1", [uid]);
    const beforeConfirm = (await memoryBatch(uid, 1))!;
    expect(beforeConfirm.existing_memory_refs.map((ref) => ref.id)).toContain(memId);
    await asUser(uid);
    await db.query("select public.manage_memory($1, 'confirm')", [memId]);
    await root();
    await expect(finishMemoryBatch(beforeConfirm)).rejects.toThrow("STALE_CONTEXT");

    const child = { content: "记录完情绪后再安排当天想做的事" };
    expect(await finishMemoryBatch((await memoryBatch(uid, 1))!, [child])).toBe(1);
    const descendant = async () => (await db.query<{ valid: boolean }>(
      "select private.memory_unit_valid(id) as valid from private.memory_units where owner_id=$1 and content=$2",
      [uid, child.content],
    )).rows[0]?.valid;
    expect(await descendant()).toBe(true);

    const confirmed = (await db.query<{ version: number }>("select version from private.memory_units where id=$1", [memId])).rows[0];
    const verifyVector = async (version: number | null) => (await db.query<{ ids: string[] }>(
      "select public.verify_confirmed_memory_versions($1::jsonb) as ids",
      [JSON.stringify([{ id: memId, version }])],
    )).rows[0].ids;
    await db.exec("begin");
    try {
      expect(await verifyVector(confirmed.version)).toEqual([memId]);
      expect(await verifyVector(null)).toEqual([memId]);
      const lock = await db.query<{ held: boolean }>(
        "select exists(select 1 from pg_locks where locktype='advisory' and classid=1429627981 and pid=pg_backend_pid() and granted) as held",
      );
      expect(lock.rows[0].held).toBe(true);
    } finally {
      await db.exec("rollback");
    }
    await asUser(uid);
    await db.query("select public.manage_memory($1, 'archive')", [memId]);
    await root();
    expect(await descendant()).not.toBe(true);
    expect(await verifyVector(confirmed.version)).toEqual([]);
  });

  it("drains eligible records that share a timestamp and rejects an already consumed batch", async () => {
    const uid = await createUser();
    await db.query(`insert into public.personal_items(kind, content)
      select 'memo', '用来验证同一时间戳下十六条记录顺序处理的备忘 ' || i from generate_series(1,16) i`);
    await root();
    const first = (await memoryBatch(uid))!;
    expect(first.source_refs).toHaveLength(15);
    expect(first.checkpoint.has_more).toBe(true);
    await expect(finishMemoryBatch({
      ...first, checkpoint: { ...first.checkpoint, has_more: false, pending_through: null },
    })).rejects.toThrow("STALE_CONTEXT");
    expect(await finishMemoryBatch(first)).toBe(0);
    const tail = (await memoryBatch(uid))!;
    expect(tail.source_refs).toHaveLength(1);
    expect(first.source_refs.map(ref => ref.id)).not.toContain(tail.source_refs[0].id);
    await expect(finishMemoryBatch(first)).rejects.toThrow("STALE_CONTEXT");
    expect(await finishMemoryBatch(tail)).toBe(0);
    expect(await memoryBatch(uid, 1)).toBeUndefined();
  });

  it("keeps queued care content out of tickets and rechecks consent before inference and skip", async () => {
    const uid = await createUser();
    await asUser(uid);
    const rid = (
      await db.query<{ rid: string }>(
        "select public.ensure_companion_space() as rid",
      )
    ).rows[0].rid;
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory', true, null, array['private_notes','personal_items'], now() - interval '1 year')",
    );
    await db.query(
      "insert into public.private_notes(relationship_id,mood,content) values ($1,'疲倦','queued-note')",
      [rid],
    );
    await root();
    await db.query(
      "insert into public.personal_items(owner_id,kind,content,created_at) values($1,'todo','expired-task',now()-interval '120 days')",
      [uid],
    );
    const tickets = (
      await db.query<{
        items: {
          user_id: string;
          source_watermark: string;
          source_refs: unknown[];
        }[];
      }>("select public.list_mango_care_candidates(72,24,30) items")
    ).rows[0].items;
    const ticket = tickets.find((x) => x.user_id === uid)!;
    expect(ticket).toBeDefined();
    expect(ticket).not.toHaveProperty("recent_emotions");
    expect(ticket).not.toHaveProperty("open_todos");
    expect(ticket.source_refs).toHaveLength(1);
    const params = [
      uid,
      rid,
      ticket.source_watermark,
      JSON.stringify(ticket.source_refs),
    ];
    const read = async () =>
      (
        await db.query<{ data: unknown }>(
          "select public.read_mango_care_candidate($1,$2,$3,$4::jsonb) data",
          params,
        )
      ).rows[0].data;
    expect(await read()).toMatchObject({
      recent_emotions: [{ content: "queued-note" }],
      open_todos: [],
    });
    await asUser(uid);
    await changeMemory(db, null, {
      sources: { private_notes: false, personal_items: false },
    });
    await root();
    expect(await read()).toBeNull();
    const skip = await db.query<{ ok: boolean }>(
      "select public.mark_mango_care_evaluated($1,$2,$3,$4::jsonb) ok",
      params,
    );
    expect(skip.rows[0].ok).toBe(false);
    await asUser(uid);
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory', true, null, array['private_notes','personal_items'], now() - interval '1 year')",
    );
    await root();
    expect(await read()).toBeNull();
  });

  it("159 applies quiet requests across the full authorized care window, including at send time", async () => {
    await root();
    await db.exec("begin");
    try {
      await db.exec(readFileSync("src/test/mango-care-quiet.sql", "utf8"));
    } finally {
      await db.exec("rollback");
    }
  });

  it("152 counts authorized new todos even without notes and rejects stale care tickets", async () => {
    const uid = await createUser();
    const rid = (await db.query<{ rid: string }>(
      "select public.ensure_companion_space() as rid",
    )).rows[0].rid;
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory',true,null,array['personal_items'],now()-interval '1 day')",
    );
    const task = async () => {
      await asUser(uid);
      return (await db.query<{ id: string }>(
        "insert into public.personal_items(kind,content) values('todo','资料整理') returning id",
      )).rows[0].id;
    };
    const candidate = async () => {
      await root();
      const { rows } = await db.query<{
        items: { user_id: string; source_watermark: string; source_refs: unknown[] }[];
      }>("select public.list_mango_care_candidates(72,24,30) items");
      return rows[0].items.find((c) => c.user_id === uid);
    };
    await task();
    await task();
    expect(await candidate()).toBeUndefined();
    const latest = await task();
    const ticket = (await candidate())!;
    expect(ticket.source_refs).toHaveLength(3);
    expect(ticket).not.toHaveProperty("recent_cards");
    const args = [uid, rid, ticket.source_watermark, JSON.stringify(ticket.source_refs)];
    const read = async () => (await db.query<{ data: unknown }>(
      "select public.read_mango_care_candidate($1,$2,$3,$4::jsonb) data", args,
    )).rows[0].data;
    expect(await read()).toMatchObject({ recent_emotions: [], recent_cards: [] });
    await asUser(uid);
    await db.query("update public.personal_items set completed_at=now() where id=$1", [latest]);
    await root();
    expect(await read()).toBeNull();
    expect(await candidate()).toBeUndefined();
    await task();
    const fresh = (await candidate())!;
    const marked = await db.query<{ ok: boolean }>(
      "select public.mark_mango_care_evaluated($1,$2,$3,$4::jsonb) ok",
      [uid, rid, fresh.source_watermark, JSON.stringify(fresh.source_refs)],
    );
    expect(marked.rows[0].ok).toBe(true);
    await db.query("update private.user_worker_state set last_mango_evaluated_at=now()-interval '2 days' where user_id=$1", [uid]);
    expect(await candidate()).toBeUndefined();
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
      "insert into public.private_notes(relationship_id, mood, content) values($1, '疲倦', '这周连续加班熬夜感觉有点撑不住了，想休息一下')",
      [mangoRid],
    );

    // P1-3: A 4-day-old ordinary Mango 'message' (status='sent') MUST NOT block eligibility past 72h cooldown!
    await root();
    await db.query(
      `insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, kind, status, created_at)
       values(gen_random_uuid(), $1, '00000000-0000-4000-8000-0000000000a1', $2, '四天前的普通心里话', 'message', 'sent', now() - interval '96 hours')`,
      [mangoRid, uid],
    );
    const mangoCandidate = async () => (await db.query<{
      res: { user_id: string; source_watermark: string; source_refs: unknown[] }[];
    }>("select public.list_mango_care_candidates(72, 24, 10) as res")).rows[0].res.find((c) => c.user_id === uid)!;
    const myMango = await mangoCandidate();
    expect(myMango).toBeDefined();
    expect(myMango).not.toHaveProperty("recent_cards");
    const hydrated = await db.query<{ data: { recent_cards: unknown[] } }>(
      "select public.read_mango_care_candidate($1,$2,$3,$4::jsonb) data",
      [uid, mangoRid, myMango.source_watermark, JSON.stringify(myMango.source_refs)],
    );
    expect(hydrated.rows[0].data.recent_cards).toContainEqual({
      kind: "message", status: "sent", content: "四天前的普通心里话",
    });
    expect(myMango.source_refs.length).toBeGreaterThanOrEqual(1);
    const send = async (candidate: Awaited<ReturnType<typeof mangoCandidate>>, kind = "message") =>
      (await db.query<{ cid: string }>(
        "select public.send_mango_care_card($1,$2,'辛苦啦',$3::jsonb,$4,$5) as cid",
        [uid, kind, JSON.stringify(candidate.source_refs), mangoRid, candidate.source_watermark],
      )).rows[0].cid;

    // P1-4: send_mango_care_card rejects empty refs and rejects after mid-flight source revocation
    await expect(send({ ...myMango, source_refs: [] })).rejects.toThrow("STALE_CONTEXT");

    // Disable source_memory mid-flight -> send_mango_care_card MUST reject with STALE_CONTEXT
    await asUser(uid);
    await changeMemory(db, null, { sources: { private_notes: false, personal_items: false } });
    await root();
    await expect(send(myMango)).rejects.toThrow("STALE_CONTEXT");

    // Re-enable source_memory with backdated since_at and send an invitation -> now unanswered invitation blocks future care!
    await asUser(uid);
    await seedMemoryConsent(db, "select public.set_memory_consent('source_memory', true, null, array['private_notes','personal_items'], now() - interval '1 hour')",
    );
    await root();
    await expect(send(myMango)).rejects.toThrow("STALE_CONTEXT");
    const validMango = await mangoCandidate();
    const wrongTime = new Date(Date.parse(validMango.source_watermark) + 1000).toISOString();
    await expect(send({ ...validMango, source_watermark: wrongTime })).rejects.toThrow("STALE_CONTEXT");
    await expect(send({ ...validMango, source_refs: [...validMango.source_refs, ...validMango.source_refs] }))
      .rejects.toThrow("STALE_CONTEXT");
    const sentMessage = await send(validMango);
    expect(await send(validMango)).toBe(sentMessage);
    const newerWatermark = new Date(Date.parse(validMango.source_watermark) + 1000).toISOString();
    await expect(send({ ...validMango, source_watermark: newerWatermark })).rejects.toThrow("STALE_CONTEXT");
    const cardsInCooldown = await db.query<{ n: number }>(
      "select count(*)::int n from public.relationship_wish_cards where relationship_id=$1 and created_at>now()-interval '72 hours'", [mangoRid],
    );
    expect(cardsInCooldown.rows[0].n).toBe(1);
    await db.query("update public.relationship_wish_cards set created_at=now()-interval '96 hours' where id=$1", [sentMessage]);
    await db.query(`update private.user_worker_state set last_mango_evaluated_at=now()-interval '4 days' where user_id=$1`, [uid]);
    await asUser(uid);
    await db.query("insert into public.private_notes(relationship_id,mood,content) values($1,'疲倦','一条新的关怀候选数据')", [mangoRid]);
    await root();
    const sentInv = await send(await mangoCandidate(), "invitation");
    // Backdate invitation > 72h: because it's still an unanswered 'invitation', user stays blocked
    await db.query(
      "update public.relationship_wish_cards set created_at = now() - interval '96 hours' where id = $1",
      [sentInv],
    );
    await db.query(`update private.user_worker_state set last_mango_evaluated_at=now()-interval '4 days', last_mango_source_at=null where user_id=$1`, [uid]);
    const blockedByInv = await db.query<{ res: { user_id: string }[] }>(
      "select public.list_mango_care_candidates(72, 24, 10) as res",
    );
    expect(blockedByInv.rows[0].res.find((c) => c.user_id === uid)).toBeUndefined();

    // P1-5: verify_confirmed_memory_versions returns matching active versions & drops stale/archived ones
    const listVec = await db.query<{ res: { id: string; version: number }[] }>(
      "select public.vector_ledger_page(50, null, $1) as res",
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

    // A running attempt is distinct from a completed one, and a released attempt can be retried.
    // Simulate an unsynced pre-165 row so the legacy lease is exercised.
    await root();
    await db.query(
      "insert into public.advice_feedback(advice_id,user_id,feedback,policy_version) select id,target_user_id,'helpful',policy_version from public.relationship_advice where id=$1",
      [advId],
    );
    await asUser(partner);
    const claim = async () => (await db.query<{ res: { claimed: boolean; duplicate: boolean; token: string; vote: string; applied_rule_ids: string[] } }>(
      "select public.claim_advice_feedback_evolution($1, $2) as res",
      [advId, spRid],
    )).rows[0].res;
    const claim1 = await claim();
    expect(claim1).toMatchObject({ claimed: true, duplicate: false, vote: "helpful", applied_rule_ids: ["rule-1"] });
    expect(await claim()).toMatchObject({ claimed: false, duplicate: false });
    await root();
    await db.query("select public.release_advice_feedback_evolution($1,$2,$3)", [advId, partner, claim1.token]);
    await asUser(partner);
    const claim2 = await claim();
    expect(claim2.claimed).toBe(true);
    expect(claim2.token).not.toBe(claim1.token);
    await root();
    const save = (token: string) => db.query("select public.finish_advice_feedback_evolution($1,$2,$3,$4::jsonb)",
      [advId, partner, token, JSON.stringify([{ id: "rule-1", section: "action_strategy", content: "A synthetic rule", helpful: 1 }])]);
    await expect(save(claim1.token)).rejects.toThrow("STALE_CONTEXT");
    await save(claim2.token);
    await save(claim2.token);
    await asUser(partner);
    const playbook = await db.query<{ rules: { helpful: number }[] }>("select public.get_my_ace_playbook($1) as rules", [spRid]);
    expect(playbook.rows[0].rules[0].helpful).toBe(1);
    expect(await claim()).toMatchObject({ claimed: false, duplicate: true });
  });

  it("keeps note deletion events but completes erasure when a companion space cascades", async () => {
    const uid = await createUser();
    const { rows: [space] } = await db.query<{ id: string }>(
      "select public.ensure_companion_space() as id",
    );
    const direct = crypto.randomUUID();
    const cascaded = crypto.randomUUID();
    for (const id of [direct, cascaded]) {
      await db.query("select public.create_private_note($1, $2, $3, 'fixture', 'fine')", [
        uid, id, space.id,
      ]);
    }
    await db.query("delete from public.private_notes where id=$1", [direct]);
    await root();
    // Under 0191 Fix #8, note_revision_after skips cross-user advice_source_events
    // for solo companion spaces (is_companion=true) while still recording source_revisions.
    const events = await db.query<{ event_type: string }>(
      "select event_type from private.advice_source_events where source_id=$1 order by revision",
      [direct],
    );
    expect(events.rows).toEqual([]);
    const revisions = await db.query<{ source_id: string; revision: number; deleted: boolean }>(
      `select source_id, revision::int as revision, deleted
         from private.source_revisions
        where source_table = 'private_notes' and source_id in ($1, $2)`,
      [direct, cascaded],
    );
    expect(revisions.rows).toEqual(
      expect.arrayContaining([
        { source_id: direct, revision: 2, deleted: true },
        { source_id: cascaded, revision: 1, deleted: false },
      ]),
    );

    await asUser(uid);
    await db.query("select public.request_account_deletion()");
    await root();
    await db.query(
      "update public.deletion_requests set scheduled_at=now()-interval '1 second' where user_id=$1",
      [uid],
    );
    await db.exec("set role service_role");
    await db.query("select public.execute_account_deletion($1)", [uid]);
    await db.query("select public.complete_account_deletion($1)", [uid]);
    await root();
    const { rows: [state] } = await db.query(
      `select
        exists(select from private.account_deletion_fences where user_id=$1 and completed) as complete,
        exists(select from public.relationships where id=$2) as space,
        exists(select from public.private_notes where owner_id=$1) as notes,
        exists(select from private.advice_source_events where relationship_id=$2) as events,
        exists(select from private.portrait_changes where owner_id=$1) as queued`,
      [uid, space.id],
    );
    expect(state).toEqual({ complete: true, space: false, notes: false, events: false, queued: false });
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

describe("179 streaming mode, shared pattern archive, and dead function cleanup", () => {
  it("drops the 9 orphaned private.* legacy helper functions", async () => {
    await root();
    const { rows } = await db.query<{ proname: string }>(
      `select p.proname
         from pg_proc p
         join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'private'
          and p.proname = any($1::text[])`,
      [[
        "advice_job_context_before_p4",
        "advice_template_baseline",
        "chat_request_context_p2",
        "get_personal_memory_before_learning",
        "get_personal_memory_p2",
        "list_memory_consents_before_p4",
        "memory_unit_valid_pre_p3",
        "publish_relationship_advice_before_p4",
        "publish_relationship_advice_p0a",
      ]],
    );
    expect(rows).toEqual([]);
  });

  it("allows archiving a shared pattern with 0ms vector pruning while still rejecting forget and shared_fact", async () => {
    const owner = await createUser();
    const peer = await createUser();
    await asUser(owner);
    const space = (
      await db.query<{ res: { id: string } }>(
        `select public.relationship_action('create', '{"name":"shared-pattern-space","type":"partner"}'::jsonb) as res`,
      )
    ).rows[0].res.id;
    await root();
    await db.query(
      "insert into public.relationship_members(relationship_id, user_id) values($1, $2)",
      [space, peer],
    );
    await asUser(owner);
    await changeMemory(db, space, { enabled: true });
    await asUser(peer);
    await changeMemory(db, space, { enabled: true });

    await root();
    const cardId = crypto.randomUUID();
    await db.query(
      `insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content)
       values($1, $2, $3, $4, '周末散步约定')`,
      [cardId, space, owner, peer],
    );
    const sharedAuth = (
      await db.query<{ a: string }>(
        "select private.memory_source_authorization('relationship_wish_cards', $1)::text as a",
        [cardId],
      )
    ).rows[0].a;
    const rev = (
      await db.query<{ r: number }>(
        "select revision as r from private.source_revisions where source_table='relationship_wish_cards' and source_id=$1",
        [cardId],
      )
    ).rows[0].r;

    const patternId = crypto.randomUUID();
    const factId = crypto.randomUUID();
    await db.query(
      `insert into private.memory_units(id, scope_type, relationship_id, memory_type, content, confirmation_state, lifecycle_state, version, factual_basis, authorization_snapshot)
       values
         ($1, 'shared', $3, 'pattern', '周末经常一起散步放松', 'confirmed', 'active', 2, $4::jsonb, $5::jsonb),
         ($2, 'shared', $3, 'shared_fact', '周末散步约定', 'confirmed', 'active', 1, $4::jsonb, $5::jsonb)`,
      [
        patternId,
        factId,
        space,
        JSON.stringify([{ source_table: "relationship_wish_cards", source_id: cardId, quote: "周末散步约定" }]),
        sharedAuth,
      ],
    );
    await db.query(
      `insert into private.memory_sources(memory_id, source_table, source_id, source_version)
       values ($1, 'relationship_wish_cards', $3, $4), ($2, 'relationship_wish_cards', $3, $4)`,
      [patternId, factId, cardId, rev],
    );
    await db.query(
      `insert into private.openjiuwen_memory_vectors(collection_name, doc_id, scope_id, user_id, content)
       values ('zhijian_semantic_memories', $1, $2, '', '周末经常一起散步放松')`,
      [`ledger:${patternId}`, `shared:${space}`],
    );

    await asUser(peer);
    // forget on pattern is still forbidden
    await expect(
      db.query("select public.manage_shared_memory($1, $2, 'forget', 2)", [space, patternId]),
    ).rejects.toThrow("INVALID_ACTION");
    // archive and forget on shared_fact are still forbidden
    for (const action of ["archive", "forget"]) {
      await expect(
        db.query("select public.manage_shared_memory($1, $2, $3, 1)", [space, factId, action]),
      ).rejects.toThrow("INVALID_ACTION");
    }
    // stale version on pattern throws STALE_CONTEXT
    await expect(
      db.query("select public.manage_shared_memory($1, $2, 'archive', 1)", [space, patternId]),
    ).rejects.toThrow("STALE_CONTEXT");

    // valid archive succeeds cleanly
    await db.query("select public.manage_shared_memory($1, $2, 'archive', 2)", [space, patternId]);
    const state = (
      await db.query<{ s: { items: { id: string }[] } }>(
        "select public.shared_memory_state($1) as s",
        [space],
      )
    ).rows[0].s;
    expect(state.items.some((item) => item.id === patternId)).toBe(false);

    await root();
    const { rows: [checks] } = await db.query<{
      lifecycle: string;
      vectors: number;
      suppressions: number;
      card_exists: boolean;
    }>(
      `select
         (select lifecycle_state from private.memory_units where id = $1) as lifecycle,
         (select count(*)::int from private.openjiuwen_memory_vectors where doc_id = $2) as vectors,
         (select count(*)::int from private.memory_suppressions where source_id = $3) as suppressions,
         exists(select 1 from public.relationship_wish_cards where id = $3) as card_exists`,
      [patternId, `ledger:${patternId}`, cardId],
    );
    expect(checks).toEqual({
      lifecycle: "archived",
      vectors: 0,
      suppressions: 0,
      card_exists: true,
    });
  });

  it("starts ordinary memory-backed chat requests in stream mode while enforcing STALE_CONTEXT on revocation", async () => {
    const uid = await createUser();
    const space = (
      await db.query<{ res: { id: string } }>(
        `select public.relationship_action('create', '{"name":"stream-space","type":"friend"}'::jsonb) as res`,
      )
    ).rows[0].res.id;
    await db.query("select public.set_chat_memory_access($1, true, 1)", [uid]);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1, 0, true)", [
      { care: "喜欢慢慢沟通" },
    ]);

    const reqId = crypto.randomUUID();
    const claim = (
      await db.query<{ c: { mode: string; token: string; claimed: boolean } }>(
        "select public.begin_chat_request($1, $2, null, '最近怎么样') as c",
        [reqId, space],
      )
    ).rows[0].c;
    expect(claim.claimed).toBe(true);
    expect(claim.mode).toBe("stream");

    // Revoke preference memory mid-turn -> finish_chat_request still rejects atomically
    await db.query("select public.set_personal_preference_analysis(false)");
    await root();
    await db.exec("set role service_role");
    await expect(
      db.query(
        "select public.finish_chat_request($1, $2, $3, '最近怎么样', '好的')",
        [uid, reqId, claim.token],
      ),
    ).rejects.toThrow("STALE_CONTEXT");
    await root();
  });
});

describe("180 flatten Matryoshka wrapper functions", () => {
  it("drops all 37 historical intermediate wrapper functions and preserves ACL boundaries", async () => {
    await root();
    const { rows } = await db.query<{ proname: string }>(
      `select p.proname
         from pg_proc p
         join pg_namespace n on n.oid = p.pronamespace
        where n.nspname in ('public', 'private')
          and p.proname ~ '(_pre_p\\d+|_p0[a-z]?|_p[0-9]|_before_[a-z0-9_]+|_[0-9]{2,3}|_p3_sources|_pre_retention)$'
          and p.proname not like '%preference%'`,
    );
    expect(rows).toEqual([]);

    const { rows: [acls] } = await db.query<{
      del_svc: boolean;
      del_auth: boolean;
      mem_auth: boolean;
      mem_svc: boolean;
      neg_auth: boolean;
      rel_auth: boolean;
      wish_auth: boolean;
      gen_svc: boolean;
      gen_auth: boolean;
      set_mc_auth: boolean;
      set_mc_svc: boolean;
      msa_auth: boolean;
      msa_svc: boolean;
    }>(`
      select
        has_function_privilege('service_role', 'public.execute_account_deletion(uuid)', 'EXECUTE') as del_svc,
        has_function_privilege('authenticated', 'public.execute_account_deletion(uuid)', 'EXECUTE') as del_auth,
        has_function_privilege('authenticated', 'public.manage_memory(uuid,text)', 'EXECUTE') as mem_auth,
        has_function_privilege('service_role', 'public.manage_memory(uuid,text)', 'EXECUTE') as mem_svc,
        has_function_privilege('authenticated', 'private.negotiation_action(text,jsonb)', 'EXECUTE') as neg_auth,
        has_function_privilege('authenticated', 'private.relationship_action(text,jsonb)', 'EXECUTE') as rel_auth,
        has_function_privilege('authenticated', 'private.wish_card_action(text,jsonb)', 'EXECUTE') as wish_auth,
        has_function_privilege('service_role', 'private.generation_action(text,uuid,uuid,integer,uuid,jsonb)', 'EXECUTE') as gen_svc,
        has_function_privilege('authenticated', 'private.generation_action(text,uuid,uuid,integer,uuid,jsonb)', 'EXECUTE') as gen_auth,
        has_function_privilege('authenticated', 'public.set_memory_consent(text,boolean,uuid,text[],timestamptz)', 'EXECUTE') as set_mc_auth,
        has_function_privilege('service_role', 'public.set_memory_consent(text,boolean,uuid,text[],timestamptz)', 'EXECUTE') as set_mc_svc,
        has_function_privilege('authenticated', 'private.memory_source_authorization(text,uuid)', 'EXECUTE') as msa_auth,
        has_function_privilege('service_role', 'private.memory_source_authorization(text,uuid)', 'EXECUTE') as msa_svc
    `);
    expect(acls).toEqual({
      del_svc: true,
      del_auth: false,
      mem_auth: true,
      mem_svc: false,
      neg_auth: true,
      rel_auth: true,
      wish_auth: true,
      gen_svc: true,
      gen_auth: false,
      set_mc_auth: false,
      set_mc_svc: false,
      msa_auth: false,
      msa_svc: false,
    });
  });
});
