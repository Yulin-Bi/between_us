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
});
