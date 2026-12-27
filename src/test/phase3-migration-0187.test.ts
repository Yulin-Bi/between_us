import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";
import { seedMemoryConsent } from "./consent-fixtures";

let db: PGlite;

async function asAdmin() {
  await db.exec("reset role");
}

async function asUser(uid: string) {
  await asAdmin();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub', $1, false)", [uid]);
}

async function asService() {
  await asAdmin();
  await db.exec("set role service_role");
}

async function val<T = unknown>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

async function createActor() {
  const uid = randomUUID();
  await asAdmin();
  await db.query("insert into auth.users(id) values ($1)", [uid]);
  await asUser(uid);
  return uid;
}

async function createSpace(owner: string, name = "phase3-space") {
  await asUser(owner);
  const res = await val<{ id: string }>(
    "select public.relationship_action('create', $1::jsonb) v",
    [JSON.stringify({ name, type: "friend" })],
  );
  return res.id;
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
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 60_000);

beforeEach(async () => {
  await asAdmin();
  await db.exec("begin");
});

afterEach(async () => {
  await asAdmin();
  await db.exec("rollback");
});

afterAll(async () => {
  await db.close();
});

it("0187 executes idempotently on extension-free PGlite and upgrades an existing vector table safely", async () => {
  // Re-running 0187 without vector extension must succeed cleanly.
  const migrationSql = readFileSync(
    "supabase/migrations/202612250187_phase3_storage_bitemporal_supersedes.sql",
    "utf8",
  ).replace(/^\s*begin;\s*$/im, "").replace(/^\s*commit;\s*$/im, "");
  await db.exec(migrationSql);

  // Now simulate a pre-0187 vector table (without unit_id/scope_space/scope_user/scope_channel),
  // insert a historical ledger row, and re-run 0187 to test backfill + jsonb_path_ops + unit_id prune.
  const memId = randomUUID();
  const userId = randomUUID();
  const relId = randomUUID();
  await db.exec(`
    create table private.openjiuwen_memory_vectors (
      collection_name text not null,
      doc_id text not null,
      scope_id text not null default '',
      user_id text not null default '',
      content text not null default '',
      metadata jsonb not null default '{}'::jsonb,
      updated_at timestamptz not null default now(),
      primary key (collection_name, doc_id)
    );
    create index openjiuwen_memory_vectors_metadata_idx
      on private.openjiuwen_memory_vectors using gin (metadata);
  `);
  await db.query(
    `insert into private.openjiuwen_memory_vectors(collection_name, doc_id, scope_id, user_id, content, metadata)
     values
       ('zhijian_semantic_memories', $1, $2, $3, '历史个人记忆', '{"ledger_version": 1}'::jsonb),
       ('zhijian_semantic_memories', $4, $5, '', '历史共同记忆', '{"ledger_version": 1}'::jsonb)`,
    [`ledger:${memId}`, `personal:${userId}`, userId, `ledger:${randomUUID()}`, `shared:${relId}`],
  );

  await db.exec(migrationSql);

  const personalVec = await val<{
    unit_id: string;
    scope_space: string;
    scope_user: string;
    scope_channel: string;
    t_event: number;
    t_invalid: number;
    lifecycle: string;
  }>(
    `select jsonb_build_object(
       'unit_id', unit_id,
       'scope_space', scope_space,
       'scope_user', scope_user,
       'scope_channel', scope_channel,
       't_event', (metadata->'system_metadata.t_event')::int,
       't_invalid', (metadata->'system_metadata.t_invalid')::bigint,
       'lifecycle', metadata->>'system_metadata.lifecycle'
     ) v from private.openjiuwen_memory_vectors where doc_id = $1`,
    [`ledger:${memId}`],
  );
  expect(personalVec).toEqual({
    unit_id: memId,
    scope_space: "",
    scope_user: userId,
    scope_channel: "ledger",
    t_event: 0,
    t_invalid: 253402300799000,
    lifecycle: "active",
  });

  const sharedScopeSpace = await val<string>(
    "select scope_space v from private.openjiuwen_memory_vectors where scope_id = $1",
    [`shared:${relId}`],
  );
  expect(sharedScopeSpace).toBe(relId);

  const idxDef = await val<string>(
    `select pg_get_indexdef(i.oid) v
       from pg_class i
       join pg_namespace n on n.oid = i.relnamespace
      where n.nspname = 'private' and i.relname = 'openjiuwen_memory_vectors_metadata_idx'`,
  );
  expect(idxDef).toContain("jsonb_path_ops");
});

it("replace marks old memory superseded with valid_until, links supersedes_id, prunes vector in-tx, and blocks restore (B6)", async () => {
  const owner = await createActor();
  const rid = await createSpace(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 hour')",
  );

  // Create a stand-in vector table WITH unit_id so we verify same-transaction unit_id pruning on supersede.
  await asAdmin();
  await db.exec(`
    create table private.openjiuwen_memory_vectors (
      collection_name text not null,
      doc_id text not null,
      scope_id text not null default '',
      user_id text not null default '',
      unit_id uuid,
      scope_space text not null default '',
      scope_user text not null default '',
      scope_channel text not null default 'ledger',
      content text not null default '',
      metadata jsonb not null default '{}'::jsonb,
      primary key (collection_name, doc_id)
    );
  `);

  await asUser(owner);
  const memo1 = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '2026年5月1日我决定每周三晚上去游泳锻炼') returning id v",
  );
  await db.query(
    "insert into public.personal_items(kind, content) values ('memo', '平时喜欢喝无糖热美式不加奶'), ('memo', '晚上十一点前会放下手机准备休息')",
  );

  await asAdmin();
  const b1 = (
    await val<
      {
        user_id: string;
        source_refs: unknown[];
        existing_memory_refs: unknown[];
        checkpoint: unknown;
      }[]
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")
  ).find((b) => b.user_id === owner)!;

  expect(
    await val<number>("select public.finish_cross_source_memory_batch($1, $2, $3, $4, $5) v", [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern",
          content: "我每周三晚上会去游泳锻炼",
          event_at: "2026-05-01T00:00:00+08:00",
          memory_tier: "procedural",
          importance_category: "preference",
          evidence: [{ table: "personal_items", id: memo1, quote: "每周三晚上去游泳锻炼" }],
        },
        {
          memory_type: "preference",
          content: "我平时喜欢喝无糖热美式不加奶",
          event_at: null, // durable preference: must stay NULL, never fabricated!
          importance_category: "rule",
          evidence: [{ table: "personal_items", id: memo1, quote: "2026年5月1日" }],
        },
      ]),
      JSON.stringify(b1.source_refs),
      JSON.stringify(b1.existing_memory_refs),
      JSON.stringify(b1.checkpoint),
    ]),
  ).toBe(2);

  const swimId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and content like '%游泳%'",
    [owner],
  );
  const coffeeId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and content like '%热美式%'",
    [owner],
  );

  // Verify bitemporal columns: event_at preserved when given, NULL when omitted/null (never fabricated).
  const swimRow = await val<{
    event_at: string | null;
    valid_from: string;
    source_occurred_at: string | null;
    memory_tier: string;
    importance_category: string;
    supersedes_id: string | null;
  }>(
    `select jsonb_build_object(
       'event_at', event_at,
       'valid_from', valid_from,
       'source_occurred_at', source_occurred_at,
       'memory_tier', memory_tier,
       'importance_category', importance_category,
       'supersedes_id', supersedes_id
     ) v from private.memory_units where id = $1`,
    [swimId],
  );
  expect(swimRow.event_at).toBeTruthy();
  expect(swimRow.valid_from).toBeTruthy();
  expect(swimRow.source_occurred_at).toBeTruthy();
  expect(swimRow.memory_tier).toBe("procedural");
  expect(swimRow.importance_category).toBe("preference");
  expect(swimRow.supersedes_id).toBeNull();

  const coffeeEventAt = await val<string | null>(
    "select event_at v from private.memory_units where id = $1",
    [coffeeId],
  );
  expect(coffeeEventAt).toBeNull();

  // Confirm swim memory and insert its vector row keyed by unit_id.
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'confirm')", [swimId]);
  await db.query("select public.manage_memory($1, 'confirm')", [coffeeId]);

  await asAdmin();
  await db.query(
    `insert into private.openjiuwen_memory_vectors(collection_name, doc_id, scope_id, user_id, unit_id, content)
     values ('zhijian_semantic_memories', $1, $2, $3, $4, '我每周三晚上会去游泳锻炼')`,
    [`ledger:${swimId}`, `personal:${owner}`, owner, swimId],
  );

  // Verify chat_recall_ledger, extend_chat_recall, vector_ledger_page, and personal_portraits project new columns.
  await asService();
  const ledger = await val<
    {
      id: string;
      event_at: string | null;
      valid_from: string;
      supersedes_id: string | null;
      memory_tier: string | null;
      importance_category: string | null;
    }[]
  >("select public.chat_recall_ledger($1, $2) v", [owner, rid]);
  const swimLedger = ledger.find((r) => r.id === swimId)!;
  expect(swimLedger.event_at).toBeTruthy();
  expect(swimLedger.valid_from).toBeTruthy();
  expect(swimLedger.memory_tier).toBe("procedural");
  expect(swimLedger.importance_category).toBe("preference");

  const extended = await val<
    {
      id: string;
      event_at: string | null;
      memory_tier: string | null;
      importance_category: string | null;
    }[]
  >("select public.extend_chat_recall($1, null, null, null, $2::jsonb) v", [
    owner,
    JSON.stringify([{ id: swimId, version: 2 }]),
  ]);
  expect(extended).toHaveLength(1);
  expect(extended[0].event_at).toBeTruthy();
  expect(extended[0].memory_tier).toBe("procedural");
  expect(extended[0].importance_category).toBe("preference");

  const vecPage = await val<{ id: string; event_at: string | null; importance_category: string }[]>(
    "select public.vector_ledger_page(50, null, $1) v",
    [owner],
  );
  expect(vecPage.find((v) => v.id === swimId)?.importance_category).toBe("preference");
  expect(vecPage.find((v) => v.id === coffeeId)?.event_at).toBeNull();

  // Batch 2: propose conflicting replacement for swimId.
  await asAdmin();
  await db.query(
    "update private.user_worker_state set last_memory_consolidated_at = now() - interval '4 days' where user_id = $1",
    [owner],
  );
  await asUser(owner);
  const memo2 = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '现在改为每周五早上七点去羽毛球馆打球，不再去游泳了') returning id v",
  );
  await db.query(
    "insert into public.personal_items(kind, content) values ('memo', '打完羽毛球会顺路买一杯热豆浆当早餐'), ('memo', '周末还会安排时间整理一周的备忘和计划')",
  );

  await asAdmin();
  const b2 = (
    await val<
      {
        user_id: string;
        source_refs: unknown[];
        existing_memory_refs: unknown[];
        checkpoint: unknown;
      }[]
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")
  ).find((b) => b.user_id === owner)!;

  expect(
    await val<number>("select public.finish_cross_source_memory_batch($1, $2, $3, $4, $5) v", [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern",
          content: "我现在改为每周五早上七点去羽毛球馆打球",
          related_memory: swimId,
          related_memory_version: 2,
          conflict_kind: "temporal_correction",
          conflict_reason: "近期记录显示运动习惯已更新为周五早起打羽毛球。",
          evidence: [{ table: "personal_items", id: memo2, quote: "现在改为每周五早上七点去羽毛球馆打球" }],
        },
      ]),
      JSON.stringify(b2.source_refs),
      JSON.stringify(b2.existing_memory_refs),
      JSON.stringify(b2.checkpoint),
    ]),
  ).toBe(1);

  const newId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and confirmation_state = 'candidate'",
    [owner],
  );

  // User clicks replace -> old memory becomes 'superseded', valid_until stamped, vector pruned in-tx, new.supersedes_id = swimId.
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'replace')", [newId]);

  await asAdmin();
  const oldAfter = await val<{
    lifecycle_state: string;
    operation: string;
    valid_until: string | null;
  }>(
    `select jsonb_build_object(
       'lifecycle_state', lifecycle_state,
       'operation', operation,
       'valid_until', valid_until
     ) v from private.memory_units where id = $1`,
    [swimId],
  );
  expect(oldAfter.lifecycle_state).toBe("superseded");
  expect(oldAfter.operation).toBe("SUPERSEDE");
  expect(oldAfter.valid_until).toBeTruthy();

  const vecLeft = await val<number>(
    "select count(*)::int v from private.openjiuwen_memory_vectors where unit_id = $1 or doc_id = $2",
    [swimId, `ledger:${swimId}`],
  );
  expect(vecLeft).toBe(0);

  const newPortrait = await val<{ supersedes_id: string | null; lifecycle_state: string }>(
    `select jsonb_build_object('supersedes_id', supersedes_id, 'lifecycle_state', lifecycle_state) v
       from private.memory_units where id = $1`,
    [newId],
  );
  expect(newPortrait).toEqual({ supersedes_id: swimId, lifecycle_state: "active" });

  // personal_portraits exposes supersedes_id on active replacement and omits superseded old memory from archived list.
  await asUser(owner);
  const activeDetail = await val<{ supersedes_id: string | null; importance_category: string }>(
    "select public.personal_portraits(false, null, null, $1)->'memories'->0 v",
    [newId],
  );
  expect(activeDetail.supersedes_id).toBe(swimId);
  expect(activeDetail.importance_category).toBe("preference");

  const archivedList = await val<unknown[]>(
    "select public.personal_portraits(true, null, null, $1)->'memories' v",
    [swimId],
  );
  expect(archivedList).toEqual([]);

  // B6 fix: manage_memory('restore') MUST strictly reject 'superseded' records!
  await db.exec("savepoint restore_superseded");
  await expect(db.query("select public.manage_memory($1, 'restore')", [swimId])).rejects.toThrow(
    "STALE_CONTEXT",
  );
  await db.exec("rollback to savepoint restore_superseded");

  // B6 fix: also reject legacy historical row with lifecycle_state='archived' AND operation='SUPERSEDE'.
  await asAdmin();
  await db.query(
    "update private.memory_units set lifecycle_state = 'archived', operation = 'SUPERSEDE' where id = $1",
    [swimId],
  );
  await asUser(owner);
  await db.exec("savepoint restore_legacy_supersede");
  await expect(db.query("select public.manage_memory($1, 'restore')", [swimId])).rejects.toThrow(
    "STALE_CONTEXT",
  );
  await db.exec("rollback to savepoint restore_legacy_supersede");

  // Genuine user-archived memory CAN still be restored cleanly.
  await db.query("select public.manage_memory($1, 'archive')", [coffeeId]);
  await db.query("select public.manage_memory($1, 'restore')", [coffeeId]);
  await asAdmin();
  expect(
    await val<string>("select lifecycle_state v from private.memory_units where id = $1", [coffeeId]),
  ).toBe("active");
});

it("chat update sets old memory to superseded + valid_until and stamps supersedes_id on new chat memory", async () => {
  const owner = await createActor();
  const rid = await createSpace(owner, "chat-supersede-space");

  const startTurn = async (msg: string) => {
    await asUser(owner);
    const req = randomUUID();
    const token = await val<string>(
      "select public.begin_chat_request($1, $2, null, $3, '{\"personal\":true,\"history\":true}')->>'token' v",
      [req, rid, msg],
    );
    return { req, token, msg };
  };

  const t1 = await startTurn("我平时上班都习惯喝热美式");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '记下了', $5::jsonb)", [
    owner,
    t1.req,
    t1.token,
    t1.msg,
    JSON.stringify({
      memoryAction: { op: "remember", content: t1.msg, grantVersion: 1 },
    }),
  ]);

  const t2 = await startTurn("现在改喝燕麦拿铁了");
  await asService();
  const ctx2 = await val<{
    confirmed_memories: { id: string; version: number; memory_tier: string; importance_category: string }[];
  }>("select public.chat_request_context($1, $2, $3) v", [owner, t2.req, t2.token]);
  const oldChat = ctx2.confirmed_memories[0];
  // Phase 4 (0188): omitted/long_term horizon maps to memory_tier='semantic' (recent -> 'episodic').
  expect(oldChat.memory_tier).toBe("semantic");
  expect(oldChat.importance_category).toBe("default");

  await db.query("select public.finish_chat_request($1, $2, $3, $4, '已更新', $5::jsonb)", [
    owner,
    t2.req,
    t2.token,
    t2.msg,
    JSON.stringify({
      memoryAction: {
        op: "update",
        content: "我平时上班现在改喝燕麦拿铁",
        target: oldChat.id,
        version: oldChat.version,
        grantVersion: 1,
      },
    }),
  ]);

  await asAdmin();
  const oldRow = await val<{ lifecycle_state: string; operation: string; valid_until: string | null }>(
    `select jsonb_build_object(
       'lifecycle_state', lifecycle_state,
       'operation', operation,
       'valid_until', valid_until
     ) v from private.memory_units where id = $1`,
    [oldChat.id],
  );
  expect(oldRow.lifecycle_state).toBe("superseded");
  expect(oldRow.operation).toBe("SUPERSEDE");
  expect(oldRow.valid_until).toBeTruthy();

  const newRow = await val<{ id: string; supersedes_id: string | null; source_occurred_at: string | null }>(
    `select jsonb_build_object(
       'id', id,
       'supersedes_id', supersedes_id,
       'source_occurred_at', source_occurred_at
     ) v from private.memory_units where owner_id = $1 and lifecycle_state = 'active' and context_tag = 'chat'`,
    [owner],
  );
  expect(newRow.supersedes_id).toBe(oldChat.id);
  expect(newRow.source_occurred_at).toBeTruthy();

  // Superseded chat memory cannot be restored via manage_memory('restore').
  await asUser(owner);
  await db.exec("savepoint restore_superseded_chat");
  await expect(db.query("select public.manage_memory($1, 'restore')", [oldChat.id])).rejects.toThrow(
    "STALE_CONTEXT",
  );
  await db.exec("rollback to savepoint restore_superseded_chat");
});
