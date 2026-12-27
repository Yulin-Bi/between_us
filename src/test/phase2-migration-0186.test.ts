import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";
import { seedMemoryConsent } from "./consent-fixtures";

let db: PGlite;

async function val<T = unknown>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

async function asAdmin() {
  await db.exec("reset role");
}

async function asService() {
  await db.exec("reset role; set local role service_role");
}

async function asUser(uid: string) {
  await db.exec("reset role; set local role authenticated");
  await db.query("select set_config('request.jwt.claim.sub', $1, true)", [uid]);
}

async function createActor(): Promise<string> {
  const uid = randomUUID();
  await asAdmin();
  await db.query("insert into auth.users(id) values ($1)", [uid]);
  return uid;
}

async function createPairSpace(owner: string, peer: string, name = "pair"): Promise<string> {
  const rid = randomUUID();
  await asAdmin();
  await db.query(
    "insert into public.relationships(id, created_by, name, type) values ($1, $2, $3, 'friend')",
    [rid, owner, name],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id, user_id) values ($1, $2), ($1, $3)",
    [rid, owner, peer],
  );
  return rid;
}

async function startChat(
  uid: string,
  rid: string,
  message: string,
  threadId: string | null = null,
) {
  const reqId = randomUUID();
  await asUser(uid);
  const claim = await val<{ token: string; status: string; claimed: boolean }>(
    "select public.begin_chat_request($1, $2, $3, $4, null) v",
    [reqId, rid, threadId, message],
  );
  expect(claim.claimed).toBe(true);
  await asService();
  const ctx = await val<{
    history: { role: string; content: string }[];
    chat_memory_version: number | null;
    confirmed_memories: {
      id: string;
      version: number;
      field: string;
      scope_type: string;
      owner_id: string | null;
      relationship_id: string | null;
      content: string;
    }[];
  }>("select public.chat_request_context($1, $2, $3) v", [uid, reqId, claim.token]);
  return { reqId, token: claim.token, ctx };
}

async function commitChat(
  uid: string,
  reqId: string,
  token: string,
  message: string,
  memoryAction: Record<string, unknown> | null,
) {
  await asService();
  return val<{
    status: string;
    threadId: string;
    userMessageId: string;
    assistantMessageId: string;
  }>("select public.finish_chat_request($1, $2, $3, $4, '好的，已处理。', $5::jsonb) v", [
    uid,
    reqId,
    token,
    message,
    memoryAction ? JSON.stringify({ memoryAction }) : null,
  ]);
}

async function seedConfirmedPersonalPortrait(
  owner: string,
  content: string,
  opts: {
    relationshipId?: string | null;
    memoryType?: string;
    contextTag?: string;
  } = {},
) {
  const relId = opts.relationshipId ?? null;
  const memType = opts.memoryType ?? "preference";
  const tag = opts.contextTag ?? "care";
  await asAdmin();
  let sourceTable: string;
  let sourceId: string;
  if (relId) {
    sourceTable = "private_notes";
    sourceId = await val<string>(
      "insert into public.private_notes(owner_id, relationship_id, mood, content) values ($1, $2, '平静', $3) returning id v",
      [owner, relId, content],
    );
  } else {
    sourceTable = "personal_items";
    sourceId = await val<string>(
      "insert into public.personal_items(owner_id, kind, content) values ($1, 'memo', $2) returning id v",
      [owner, content],
    );
  }
  const mid = randomUUID();
  await db.query(
    `with src as (
       select revision, private.memory_source_authorization($1, $2) auth
         from private.source_revisions
        where source_table = $1 and source_id = $2
     )
     insert into private.memory_units(
       id, scope_type, owner_id, relationship_id, memory_type, context_tag,
       content, confirmation_state, lifecycle_state, authorization_snapshot, factual_basis
     )
     select $3, 'personal', $4, $5, $6, $7, $8, 'confirmed', 'active', auth,
            jsonb_build_array(jsonb_build_object('source_id', $2, 'quote', left($8, 60)))
       from src`,
    [sourceTable, sourceId, mid, owner, relId, memType, tag, content],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     select $1, $2, $3, revision, private.memory_source_authorization($2, $3)
       from private.source_revisions
      where source_table = $2 and source_id = $3`,
    [mid, sourceTable, sourceId],
  );
  await db.query("delete from private.portrait_changes where owner_id = $1 and source_id = $2", [
    owner,
    sourceId,
  ]);
  await db.query("delete from private.vector_changes where memory_id = $1", [mid]);
  return { id: mid, sourceTable, sourceId, version: 1 };
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file.endsWith(".sql")) {
      await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
    }
  }
}, 60_000);

beforeEach(async () => {
  await db.exec("begin");
});

afterEach(async () => {
  await db.exec("rollback");
});

afterAll(async () => {
  await db.close();
});

it("B3: chat forget & forget_batch retire offline portraits + chat memories atomically, close context_artifacts, and block shared/foreign targets", async () => {
  const owner = await createActor();
  const peer = await createActor();
  const rid = await createPairSpace(owner, peer, "好友空间");

  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 day')",
  );
  await seedMemoryConsent(
    db,
    `select public.set_memory_consent('space_memory', true, '${rid}', array['relationship_wish_cards'], now() - interval '1 day')`,
  );
  await asUser(peer);
  await seedMemoryConsent(
    db,
    `select public.set_memory_consent('space_memory', true, '${rid}', array['relationship_wish_cards'], now() - interval '1 day')`,
  );

  // Seed: 1 global offline portrait, 1 space offline portrait, 1 shared fact, 1 chat memory.
  const globalPortrait = await seedConfirmedPersonalPortrait(
    owner,
    "我平时喝咖啡不加糖，喜欢手冲黑咖啡",
    { relationshipId: null, memoryType: "preference", contextTag: "care" },
  );
  const spacePortrait = await seedConfirmedPersonalPortrait(
    owner,
    "压力大时习惯在晚上去江边散步放松",
    { relationshipId: rid, memoryType: "pattern", contextTag: "emotion_pattern" },
  );

  // Seed shared fact in the same space.
  await asAdmin();
  const cardId = randomUUID();
  await db.query(
    `insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, public_content, kind, created_at)
     values ($1, $2, $3, $4, '周末一起去爬山', 'message', clock_timestamp())`,
    [cardId, rid, owner, peer],
  );
  const sharedId = randomUUID();
  await db.query(
    `with src as (
       select revision, private.memory_source_authorization('relationship_wish_cards', $1) auth
         from private.source_revisions
        where source_table = 'relationship_wish_cards' and source_id = $1
     )
     insert into private.memory_units(
       id, scope_type, owner_id, relationship_id, memory_type, content,
       confirmation_state, lifecycle_state, authorization_snapshot, factual_basis
     )
     select $2, 'shared', null, $3, 'shared_fact', '周末一起去爬山',
            'confirmed', 'active', auth, jsonb_build_array(jsonb_build_object('source_id', $1))
       from src`,
    [cardId, sharedId, rid],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     select $1, 'relationship_wish_cards', $2, revision, private.memory_source_authorization('relationship_wish_cards', $2)
       from private.source_revisions
      where source_table = 'relationship_wish_cards' and source_id = $2`,
    [sharedId, cardId],
  );

  // Save a chat memory in thread T1 and check automatic memory_audit emission.
  const saveTurn = await startChat(owner, rid, "我平时非常喜欢喝手冲黑咖啡");
  const grantVer = saveTurn.ctx.chat_memory_version!;
  expect(grantVer).toBeGreaterThanOrEqual(1);
  const savedTurnRes = await commitChat(owner, saveTurn.reqId, saveTurn.token, "我平时非常喜欢喝手冲黑咖啡", {
    op: "remember",
    content: "我平时非常喜欢喝手冲黑咖啡",
    grantVersion: grantVer,
  });
  await asAdmin();
  const chatMemId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and context_tag = 'chat' and lifecycle_state = 'active'",
    [owner],
  );

  // Verify remember audit row exists with ZERO plaintext content.
  const rememberAudit = await val<{
    operation: string;
    memory_id: string;
    layer: string;
    decision: string;
    detail: Record<string, unknown>;
  }>(
    `select jsonb_build_object(
       'operation', operation, 'memory_id', memory_id, 'layer', layer,
       'decision', decision, 'detail', detail
     ) v
       from private.memory_audit
      where actor_id = $1 and operation = 'remember'
      order by created_at desc limit 1`,
    [owner],
  );
  expect(rememberAudit).toMatchObject({
    operation: "remember",
    memory_id: chatMemId,
    layer: "chat",
    decision: "allow",
    detail: { op: "remember" },
  });
  expect(JSON.stringify(rememberAudit)).not.toContain("手冲黑咖啡");

  // Attempt 1: single forget targeting shared_fact MUST be rejected atomically!
  const sharedRejectTurn = await startChat(owner, rid, "忘掉爬山约定");
  expect(sharedRejectTurn.ctx.confirmed_memories.some((m) => m.id === sharedId)).toBe(true);
  await db.exec("savepoint reject_shared");
  await expect(
    commitChat(owner, sharedRejectTurn.reqId, sharedRejectTurn.token, "忘掉爬山约定", {
      op: "forget",
      target: sharedId,
      version: 1,
      grantVersion: grantVer,
    }),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.exec("rollback to savepoint reject_shared");

  // Attempt 2: forget_batch mixing 1 valid personal portrait + 1 shared_fact MUST roll back ALL targets!
  const batchRejectTurn = await startChat(owner, rid, "忘掉咖啡和爬山");
  await db.exec("savepoint reject_mixed_batch");
  await expect(
    commitChat(owner, batchRejectTurn.reqId, batchRejectTurn.token, "忘掉咖啡和爬山", {
      op: "forget_batch",
      targets: [
        { id: globalPortrait.id, version: 1 },
        { id: sharedId, version: 1 },
      ],
      grantVersion: grantVer,
    }),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.exec("rollback to savepoint reject_mixed_batch");
  await asAdmin();
  expect(
    await val<string>("select lifecycle_state v from private.memory_units where id = $1", [
      globalPortrait.id,
    ]),
  ).toBe("active");

  // Attempt 3: forget_batch across BOTH chat memory + global offline portrait + space offline portrait!
  const batchTurn = await startChat(owner, rid, "请忘掉我的咖啡和散步记忆");
  const snapIds = new Set(batchTurn.ctx.confirmed_memories.map((m) => m.id));
  expect(snapIds.has(chatMemId)).toBe(true);
  expect(snapIds.has(globalPortrait.id)).toBe(true);
  expect(snapIds.has(spacePortrait.id)).toBe(true);

  const batchDone = await commitChat(owner, batchTurn.reqId, batchTurn.token, "请忘掉我的咖啡和散步记忆", {
    op: "forget_batch",
    targets: [
      { id: chatMemId, version: 1 },
      { id: globalPortrait.id, version: 1 },
      { id: spacePortrait.id, version: 1 },
    ],
    grantVersion: grantVer,
  });
  expect(batchDone.status).toBe("completed");

  await asAdmin();
  // All 3 personal memories are archived with operation='FORGET', memory_unit_valid=false, suppressed, and outbox purge queued.
  for (const id of [chatMemId, globalPortrait.id, spacePortrait.id]) {
    const row = await val<{ lifecycle_state: string; operation: string; valid: boolean }>(
      `select jsonb_build_object(
         'lifecycle_state', lifecycle_state,
         'operation', operation,
         'valid', private.memory_unit_valid(id)
       ) v from private.memory_units where id = $1`,
      [id],
    );
    expect(row).toEqual({ lifecycle_state: "archived", operation: "FORGET", valid: false });
    expect(
      await val<boolean>(
        "select exists(select 1 from private.memory_outbox where event_type = 'purge' and memory_id = $1) v",
        [id],
      ),
    ).toBe(true);
  }
  // Suppress entries & forget_epoch incremented on originating sources.
  expect(
    await val<number>(
      "select count(*)::int v from private.memory_suppressions where owner_id = $1 and source_id in ($2, $3)",
      [owner, globalPortrait.sourceId, spacePortrait.sourceId],
    ),
  ).toBe(2);
  expect(
    await val<number>(
      "select forget_epoch::int v from private.source_revisions where source_table = 'personal_items' and source_id = $1",
      [globalPortrait.sourceId],
    ),
  ).toBeGreaterThanOrEqual(1);

  // Under 0189/0190 1A, forgetting both offline portraits and chat memories queues
  // prune tickets in vector_changes so pgvector purges them cleanly.
  expect(
    await val<boolean>("select exists(select 1 from private.vector_changes where memory_id = $1) v", [
      globalPortrait.id,
    ]),
  ).toBe(true);
  expect(
    await val<boolean>("select exists(select 1 from private.vector_changes where memory_id = $1) v", [
      chatMemId,
    ]),
  ).toBe(true);

  // Originating chat turn & forget turn context_artifacts are disabled (no dialogue ghost).
  expect(
    await val<number>(
      `select count(*)::int v from private.context_artifacts
        where artifact_kind = 'agent_message'
          and artifact_id in ($1, $2, $3, $4)
          and context_allowed`,
      [
        savedTurnRes.userMessageId,
        savedTurnRes.assistantMessageId,
        batchDone.userMessageId,
        batchDone.assistantMessageId,
      ],
    ),
  ).toBe(0);

  // Re-opening the original thread returns empty history & none of the 3 forgotten personal memories!
  const followTurn = await startChat(owner, rid, "继续聊", savedTurnRes.threadId);
  expect(followTurn.ctx.history).toEqual([]);
  expect(followTurn.ctx.confirmed_memories.map((m) => m.id)).toEqual([sharedId]);

  // forget_batch audit row was emitted with zero plaintext.
  await asAdmin();
  const forgetAudit = await val<{ operation: string; detail: { count: number; op: string } }>(
    `select jsonb_build_object('operation', operation, 'detail', detail) v
       from private.memory_audit
      where actor_id = $1 and operation = 'forget_batch'
      order by created_at desc limit 1`,
    [owner],
  );
  expect(forgetAudit.operation).toBe("forget_batch");
  expect(forgetAudit.detail.count).toBe(3);
  expect(JSON.stringify(forgetAudit)).not.toContain("黑咖啡");
  expect(JSON.stringify(forgetAudit)).not.toContain("江边散步");
});

it("B3 (>32): find_chat_memory locates older offline personal portraits past the 32-row window for same-turn forget", async () => {
  const owner = await createActor();
  const peer = await createActor();
  const rid = await createPairSpace(owner, peer, "空间");

  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 day')",
  );

  // Seed 35 global offline portraits; the oldest carries a unique searchable topic.
  const targetPortrait = await seedConfirmedPersonalPortrait(
    owner,
    "我以前非常喜欢收集复古胶片相机",
    { relationshipId: null, memoryType: "preference", contextTag: "care" },
  );
  await asAdmin();
  await db.query(
    "update private.memory_units set updated_at = now() - interval '5 days', created_at = now() - interval '5 days' where id = $1",
    [targetPortrait.id],
  );
  for (let i = 0; i < 34; i += 1) {
    await seedConfirmedPersonalPortrait(owner, `近期普通日常偏好记录编号 ${i}`, {
      relationshipId: null,
      memoryType: "pattern",
      contextTag: "event",
    });
  }

  const turn = await startChat(owner, rid, "请忘掉我收集胶片相机的记录");
  expect(turn.ctx.confirmed_memories.some((m) => m.id === targetPortrait.id)).toBe(false);

  await asService();
  const older = await val<{ id: string; version: number; field: string }[]>(
    "select public.find_chat_memory($1, $2, $3, $4, $5::text[]) v",
    [owner, rid, turn.reqId, turn.token, ["胶片相机"]],
  );
  expect(older.map((r) => r.id)).toEqual([targetPortrait.id]);
  expect(older[0].field).toBe("inferred");

  // Because find_chat_memory attached it to the snapshot, forgetting it succeeds in the same turn!
  const done = await commitChat(owner, turn.reqId, turn.token, "请忘掉我收集胶片相机的记录", {
    op: "forget",
    target: targetPortrait.id,
    version: older[0].version,
    grantVersion: turn.ctx.chat_memory_version,
  });
  expect(done.status).toBe("completed");
  await asAdmin();
  expect(
    await val<string>("select lifecycle_state v from private.memory_units where id = $1", [
      targetPortrait.id,
    ]),
  ).toBe("archived");
});

it("B5: cross-tag conflict linking, conflict_kind/reason storage, user_authored protection & personal_portraits projection", async () => {
  const owner = await createActor();
  const peer = await createActor();
  await createPairSpace(owner, peer, "朋友");

  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 day')",
  );

  // Seed memos for batch 1 -> confirm -> manually edit via correct_memory (sets user_authored = true).
  const memo1 = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '每天早上七点去河边慢跑锻炼身体非常舒服') returning id v",
  );
  await db.query(
    "insert into public.personal_items(kind, content) values ('memo', '最近每天都会认真记录自己的作息和运动习惯'), ('memo', '平时工作日晚上会提前整理第二天的计划')",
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
          memory_type: "preference", // -> preference / care
          content: "我习惯每天早上七点去河边慢跑锻炼",
          evidence: [{ table: "personal_items", id: memo1, quote: "每天早上七点去河边慢跑" }],
        },
      ]),
      JSON.stringify(b1.source_refs),
      JSON.stringify(b1.existing_memory_refs),
      JSON.stringify(b1.checkpoint),
    ]),
  ).toBe(1);

  const prevId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and confirmation_state = 'candidate'",
    [owner],
  );
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'confirm')", [prevId]);
  // Manual edit sets user_authored = true and bumps version from 2 -> 3.
  await db.query("select public.correct_memory($1, 2, '我习惯早上七点半去河边公园慢跑')", [prevId]);

  const editedPortrait = await val<{
    id: string;
    version: number;
    user_authored: boolean;
  }>("select public.personal_portraits(false, null, null, $1)->'memories'->0 v", [prevId]);
  expect(editedPortrait.user_authored).toBe(true);
  expect(editedPortrait.version).toBe(3);

  // Batch 2: cross-category candidate (habit_pattern -> pattern / event vs old preference / care).
  await asAdmin();
  await db.query(
    "update private.user_worker_state set last_memory_consolidated_at = now() - interval '4 days' where user_id = $1",
    [owner],
  );
  await asUser(owner);
  const memo2 = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '现在改成晚上八点去室内健身房慢跑了，更适合我的节奏') returning id v",
  );
  await db.query(
    "insert into public.personal_items(kind, content) values ('memo', '晚上去健身房运动完之后会认真拉伸放松十分钟'), ('memo', '周末上午也会安排去附近咖啡馆看书写作')",
  );

  await asAdmin();
  const b2 = (
    await val<
      {
        user_id: string;
        source_refs: unknown[];
        existing_memory_refs: { id: string; version: number }[];
        existing_memories: { id: string; version: number; user_authored: boolean }[];
        checkpoint: unknown;
      }[]
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")
  ).find((b) => b.user_id === owner)!;

  expect(b2.existing_memories.find((m) => m.id === prevId)?.user_authored).toBe(true);

  const reason = "近期记录显示你的习惯发生了明确变化。旧记忆由你手动编辑过，请谨慎核对。";
  expect(
    await val<number>("select public.finish_cross_source_memory_batch($1, $2, $3, $4, $5) v", [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern", // cross-category: pattern / event vs old preference / care!
          content: "我现在改为晚上八点去室内健身房慢跑",
          related_memory: prevId,
          related_memory_version: 3,
          conflict_kind: "temporal_correction",
          conflict_reason: reason,
          evidence: [{ table: "personal_items", id: memo2, quote: "现在改成晚上八点去室内健身房慢跑" }],
        },
      ]),
      JSON.stringify(b2.source_refs),
      JSON.stringify(b2.existing_memory_refs),
      JSON.stringify(b2.checkpoint),
    ]),
  ).toBe(1);

  const candId = await val<string>(
    "select id v from private.memory_units where owner_id = $1 and confirmation_state = 'candidate'",
    [owner],
  );

  // personal_portraits exposes conflict_kind, conflict_reason, user_authored, and related_user_authored!
  await asUser(owner);
  const detail = await val<{
    id: string;
    related_memory: string;
    related_memory_version: number;
    conflict_kind: string;
    conflict_reason: string;
    user_authored: boolean;
    related_user_authored: boolean;
  }>("select public.personal_portraits(false, null, null, $1)->'memories'->0 v", [candId]);
  expect(detail).toMatchObject({
    id: candId,
    related_memory: prevId,
    related_memory_version: 3,
    conflict_kind: "temporal_correction",
    conflict_reason: reason,
    user_authored: false,
    related_user_authored: true,
  });

  // Explicit cross-category replace succeeds, marks old entry superseded, and links supersedes_id!
  await db.query("select public.manage_memory($1, 'replace')", [candId]);
  await asAdmin();
  expect(
    await val<string>("select lifecycle_state v from private.memory_units where id = $1", [prevId]),
  ).toBe("superseded");
  expect(
    await val<string>("select supersedes_id v from private.memory_units where id = $1", [candId]),
  ).toBe(prevId);
  expect(
    await val<string>("select confirmation_state v from private.memory_units where id = $1", [candId]),
  ).toBe("confirmed");
});

it("Audit RPC: public.record_memory_audit is service_role-only and stores structured metadata cleanly", async () => {
  const sig = "public.record_memory_audit(uuid,text,uuid,text,text,text,uuid,text,text,text,uuid,jsonb)";
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await val<boolean>("select has_function_privilege($1, $2, 'EXECUTE') v", [role, sig]),
    ).toBe(role === "service_role");
  }

  const actor = await createActor();
  const reqId = randomUUID();
  await asService();
  const aid = await val<string>(
    `select public.record_memory_audit(
       $1, 'memory_recall', null, 'memory_recall', 'ok',
       'personal', null, 'retrieval', 'allow', 'recall_ok', $2,
       '{"scope":"personal","count":3,"vector_backend":"pgvector"}'::jsonb
     ) v`,
    [actor, reqId],
  );
  expect(aid).toBeTruthy();

  await asAdmin();
  const stored = await val<{
    actor_id: string;
    operation: string;
    scope_type: string;
    layer: string;
    decision: string;
    reason_code: string;
    request_id: string;
    detail: Record<string, unknown>;
  }>(
    `select jsonb_build_object(
       'actor_id', actor_id, 'operation', operation, 'scope_type', scope_type,
       'layer', layer, 'decision', decision, 'reason_code', reason_code,
       'request_id', request_id, 'detail', detail
     ) v from private.memory_audit where id = $1`,
    [aid],
  );
  expect(stored).toEqual({
    actor_id: actor,
    operation: "memory_recall",
    scope_type: "personal",
    layer: "retrieval",
    decision: "allow",
    reason_code: "recall_ok",
    request_id: reqId,
    detail: { scope: "personal", count: 3, vector_backend: "pgvector" },
  });

  // Invalid decision or non-object detail is rejected.
  await asService();
  await db.exec("savepoint bad_audit");
  await expect(
    val("select public.record_memory_audit($1, 'op', null, null, 'ok', 'personal', null, 'chat', 'invalid_decision', null, null, '{}'::jsonb) v", [
      actor,
    ]),
  ).rejects.toThrow("INVALID_INPUT");
  await db.exec("rollback to savepoint bad_audit");
  await expect(
    val("select public.record_memory_audit($1, 'op', null, null, 'ok', 'personal', null, 'chat', 'allow', null, null, '[]'::jsonb) v", [
      actor,
    ]),
  ).rejects.toThrow("INVALID_INPUT");
});
