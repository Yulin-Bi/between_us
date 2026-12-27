import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";
import { changeMemory, seedMemoryConsent } from "./consent-fixtures";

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

async function createSpace(owner: string, name = "phase4-space") {
  await asUser(owner);
  const res = await val<{ id: string }>(
    "select public.relationship_action('create', $1::jsonb) v",
    [JSON.stringify({ name, type: "friend" })],
  );
  return res.id;
}

async function startChatTurn(owner: string, rid: string, msg: string) {
  await asUser(owner);
  const req = randomUUID();
  const token = await val<string>(
    "select public.begin_chat_request($1, $2, null, $3, '{\"personal\":true,\"history\":true}')->>'token' v",
    [req, rid, msg],
  );
  return { req, token, msg };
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

it("0188 executes idempotently, adds L0/L1 & utility_meta columns, and enforces strict ACLs", async () => {
  const migrationSql = readFileSync(
    "supabase/migrations/202612250188_phase4_funnel_summary_ace.sql",
    "utf8",
  )
    .replace(/^\s*begin;\s*$/im, "")
    .replace(/^\s*commit;\s*$/im, "");
  await db.exec(migrationSql);

  const cols = await val<string[]>(
    `select array_agg(table_schema || '.' || table_name || '.' || column_name order by table_name, column_name) v
       from information_schema.columns
      where (table_schema = 'private' and table_name = 'memory_units' and column_name in ('summary_l0', 'summary_l1'))
         or (table_schema = 'public' and table_name = 'personal_reviews' and column_name in ('summary_l0', 'summary_l1'))
         or (table_schema = 'private' and table_name = 'ace_advice_playbooks' and column_name = 'utility_meta')`,
  );
  expect(cols).toEqual([
    "private.ace_advice_playbooks.utility_meta",
    "private.memory_units.summary_l0",
    "private.memory_units.summary_l1",
    "public.personal_reviews.summary_l0",
    "public.personal_reviews.summary_l1",
  ]);

  // Private summary & style tables must be strictly revoked from anon/authenticated/service_role.
  for (const tbl of ["private.memory_profile_summaries", "private.personal_style_playbooks"]) {
    for (const role of ["anon", "authenticated", "service_role"]) {
      expect(
        await val<boolean>(`select has_table_privilege($1, $2, 'SELECT,INSERT,UPDATE,DELETE') v`, [
          role,
          tbl,
        ]),
      ).toBe(false);
    }
  }

  // Service-only RPCs must only be executable by service_role.
  for (const fn of [
    "public.get_verified_profile_summary(uuid)",
    "public.upsert_profile_summary(uuid,text,jsonb)",
    "public.get_personal_style_playbook(uuid)",
    "public.upsert_personal_style_utility(uuid,text,text,jsonb)",
  ]) {
    expect(await val<boolean>("select has_function_privilege('anon', $1, 'EXECUTE') v", [fn])).toBe(
      false,
    );
    expect(
      await val<boolean>("select has_function_privilege('authenticated', $1, 'EXECUTE') v", [fn]),
    ).toBe(false);
    expect(
      await val<boolean>("select has_function_privilege('service_role', $1, 'EXECUTE') v", [fn]),
    ).toBe(true);
  }
});

it("horizon='recent' sets 21-day TTL episodic/transient and expired entries stop recalling everywhere", async () => {
  const owner = await createActor();
  const rid = await createSpace(owner, "funnel-space");

  // 1) Remember with horizon='recent'
  const tRecent = await startChatTurn(owner, rid, "我这周正在准备论文答辩，晚上比较忙");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '加油，记下了', $5::jsonb)", [
    owner,
    tRecent.req,
    tRecent.token,
    tRecent.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "我这周正在准备论文答辩",
        horizon: "recent",
        grantVersion: 1,
      },
    }),
  ]);

  // 2) Remember with horizon='long_term'
  const tLong = await startChatTurn(owner, rid, "我平时一直偏好清淡饮食少放辣");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '记住了', $5::jsonb)", [
    owner,
    tLong.req,
    tLong.token,
    tLong.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "我平时一直偏好清淡饮食少放辣",
        horizon: "long_term",
        grantVersion: 1,
      },
    }),
  ]);

  // 3) Invalid horizon rejected cleanly
  const tBad = await startChatTurn(owner, rid, "测试非法层级");
  await asService();
  await db.exec("savepoint bad_horizon");
  await expect(
    db.query("select public.finish_chat_request($1, $2, $3, $4, 'ok', $5::jsonb)", [
      owner,
      tBad.req,
      tBad.token,
      tBad.msg,
      JSON.stringify({
        memoryAction: {
          op: "remember",
          content: "测试非法层级",
          horizon: "forever",
          grantVersion: 1,
        },
      }),
    ]),
  ).rejects.toThrow("INVALID_INPUT");
  await db.exec("rollback to savepoint bad_horizon");

  await asAdmin();
  const recentRow = await val<{
    id: string;
    version: number;
    memory_tier: string;
    importance_category: string;
    ttl_days: number;
  }>(
    `select jsonb_build_object(
       'id', id,
       'version', version,
       'memory_tier', memory_tier,
       'importance_category', importance_category,
       'ttl_days', round(extract(epoch from (valid_until - valid_from)) / 86400.0)
     ) v from private.memory_units where owner_id = $1 and content like '%论文答辩%'`,
    [owner],
  );
  expect(recentRow.memory_tier).toBe("episodic");
  expect(recentRow.importance_category).toBe("transient");
  expect(recentRow.ttl_days).toBe(21);

  const longRow = await val<{
    id: string;
    memory_tier: string;
    importance_category: string;
    valid_until: string | null;
  }>(
    `select jsonb_build_object(
       'id', id,
       'memory_tier', memory_tier,
       'importance_category', importance_category,
       'valid_until', valid_until
     ) v from private.memory_units where owner_id = $1 and content like '%清淡饮食%'`,
    [owner],
  );
  expect(longRow.memory_tier).toBe("semantic");
  expect(longRow.importance_category).toBe("default");
  expect(longRow.valid_until).toBeNull();

  // Before expiry: visible in personal_portraits and new chat turn context
  await asUser(owner);
  const beforePortraits = await val<{ id: string }[]>(
    "select public.personal_portraits(false, null, null, null)->'memories' v",
  );
  expect(beforePortraits.map((m) => m.id)).toContain(recentRow.id);
  expect(beforePortraits.map((m) => m.id)).toContain(longRow.id);

  // Also test an inferred memory with short TTL to verify chat_recall_ledger + extend_chat_recall
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 hour')",
  );
  const memoId = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '这几天在整理旅行攻略准备出发') returning id v",
  );
  await asAdmin();
  const shortInferredId = await val<string>(
    `insert into private.memory_units(
       scope_type, owner_id, memory_type, context_tag, content,
       confirmation_state, lifecycle_state, authorization_snapshot,
       valid_until, memory_tier, importance_category
     ) values (
       'personal', $1, 'pattern', 'event', '这几天在整理旅行攻略准备出发',
       'confirmed', 'active', private.memory_source_authorization('personal_items', $2),
       clock_timestamp() + interval '5 days', 'episodic', 'transient'
     ) returning id v`,
    [owner, memoId],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     values ($1, 'personal_items', $2, 1, private.memory_source_authorization('personal_items', $2))`,
    [shortInferredId, memoId],
  );

  await asService();
  const ledgerBefore = await val<{ id: string }[]>(
    "select public.chat_recall_ledger($1, $2) v",
    [owner, rid],
  );
  expect(ledgerBefore.map((r) => r.id)).toContain(shortInferredId);

  // Expire both short-TTL rows
  await asAdmin();
  await db.query(
    "update private.memory_units set valid_until = clock_timestamp() - interval '1 minute' where id = any($1::uuid[])",
    [[recentRow.id, shortInferredId]],
  );

  // After expiry: excluded from personal_portraits, chat_recall_ledger, extend_chat_recall, and chat_request_context!
  await asUser(owner);
  const afterPortraits = await val<{ id: string }[]>(
    "select public.personal_portraits(false, null, null, null)->'memories' v",
  );
  expect(afterPortraits.map((m) => m.id)).not.toContain(recentRow.id);
  expect(afterPortraits.map((m) => m.id)).not.toContain(shortInferredId);
  expect(afterPortraits.map((m) => m.id)).toContain(longRow.id);

  await asService();
  const ledgerAfter = await val<{ id: string }[]>(
    "select public.chat_recall_ledger($1, $2) v",
    [owner, rid],
  );
  expect(ledgerAfter.map((r) => r.id)).not.toContain(shortInferredId);

  const extendAfter = await val<{ id: string }[]>(
    "select public.extend_chat_recall($1, $2, null, null, $3::jsonb) v",
    [owner, rid, JSON.stringify([{ id: shortInferredId, version: 1 }])],
  );
  expect(extendAfter).toEqual([]);

  const tAfter = await startChatTurn(owner, rid, "我最近在忙什么");
  await asService();
  const ctxAfter = await val<{ confirmed_memories: { id: string }[] }>(
    "select public.chat_request_context($1, $2, $3) v",
    [owner, tAfter.req, tAfter.token],
  );
  expect(ctxAfter.confirmed_memories.map((m) => m.id)).not.toContain(recentRow.id);
  expect(ctxAfter.confirmed_memories.map((m) => m.id)).toContain(longRow.id);

  const extendLiveAfter = await val<{ id: string }[]>(
    "select public.extend_chat_recall($1, $2, $3, $4, $5::jsonb) v",
    [owner, rid, tAfter.req, tAfter.token, JSON.stringify([{ id: recentRow.id, version: recentRow.version }])],
  );
  expect(extendLiveAfter).toEqual([]);
});

it("list_cross_source_candidates returns [] without episodic chats and admits authorized episodic chats for promotion", async () => {
  const owner = await createActor();
  const nonCompRid = await createSpace(owner, "promo-space");
  await asUser(owner);
  const compRid = await val<string>("select public.ensure_companion_space() v");
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 hour')",
  );

  // Seed 3 memos so consolidation batch is eligible (global memo batch, scope_id = null)
  await asUser(owner);
  await db.query(
    `insert into public.personal_items(kind, content) values
       ('memo', '这周连续三次晚上八点后喝温水助眠感觉状态很好'),
       ('memo', '早上通勤路上习惯听二十分钟播客放松一下'),
       ('memo', '周末下午去家附近公园快走三公里非常解压')`,
  );

  // Without any episodic chat memories, chat_messages MUST be '[]'
  await asService();
  const batchEmpty = (
    await val<
      {
        user_id: string;
        chat_messages: { id: string; content: string }[];
        source_refs: unknown[];
        existing_memory_refs: unknown[];
        checkpoint: unknown;
      }[]
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")
  ).find((b) => b.user_id === owner)!;
  expect(batchEmpty.chat_messages).toEqual([]);

  // Under 0191 2A privacy guard, a non-companion space episodic chat memory MUST be
  // blocked from global memo batches (scope_id = null).
  const tNonComp = await startChatTurn(owner, nonCompRid, "最近双人空间打算周末一起去郊外露营");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '记下啦', $5::jsonb)", [
    owner,
    tNonComp.req,
    tNonComp.token,
    tNonComp.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "双人空间最近打算周末去郊外露营",
        horizon: "recent",
        grantVersion: 1,
      },
    }),
  ]);

  const batchBlockedNonComp = (
    await val<{ user_id: string; chat_messages: { id: string; content: string }[] }[]>(
      "select public.list_cross_source_candidates(72, 15, 3, 20, 6) v",
    )
  ).find((b) => b.user_id === owner)!;
  expect(batchBlockedNonComp.chat_messages).toEqual([]);

  // Now create one 'recent' (episodic) and one 'long_term' (semantic) chat memory in the solo companion space (is_companion = true)
  const t1 = await startChatTurn(owner, compRid, "最近晚上九点后都在忌口养胃不吃宵夜");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '记下啦', $5::jsonb)", [
    owner,
    t1.req,
    t1.token,
    t1.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "我最近晚上九点后忌口养胃不吃宵夜",
        horizon: "recent",
        grantVersion: 1,
      },
    }),
  ]);

  const t2 = await startChatTurn(owner, compRid, "我一直习惯喝无糖乌龙茶");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '记下啦', $5::jsonb)", [
    owner,
    t2.req,
    t2.token,
    t2.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "我一直习惯喝无糖乌龙茶",
        horizon: "long_term",
        grantVersion: 1,
      },
    }),
  ]);

  // list_cross_source_candidates must include ONLY the companion-space episodic chat fragment,
  // excluding both the semantic chat memory and the non-companion space episodic chat memory.
  await asService();
  const batchWithChat = (
    await val<
      {
        user_id: string;
        chat_messages: { id: string; content: string }[];
        source_refs: unknown[];
        existing_memory_refs: unknown[];
        checkpoint: unknown;
      }[]
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")
  ).find((b) => b.user_id === owner)!;
  expect(batchWithChat.chat_messages).toHaveLength(1);
  expect(batchWithChat.chat_messages[0].content).toBe("我最近晚上九点后忌口养胃不吃宵夜");

  // Promoted candidate citing chat_memory evidence succeeds and lands in 'candidate' state for user confirmation
  const inserted = await val<number>(
    "select public.finish_cross_source_memory_batch($1, $2, $3, $4, $5) v",
    [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern",
          content: "我晚上九点后会控制饮食不吃宵夜并喝温水养胃",
          evidence: [
            {
              table: "chat_memory",
              id: batchWithChat.chat_messages[0].id,
              quote: "晚上九点后忌口养胃不吃宵夜",
            },
          ],
        },
      ]),
      JSON.stringify(batchWithChat.source_refs),
      JSON.stringify(batchWithChat.existing_memory_refs),
      JSON.stringify(batchWithChat.checkpoint),
    ],
  );
  expect(inserted).toBe(1);

  await asAdmin();
  const promotedState = await val<string>(
    "select confirmation_state v from private.memory_units where owner_id = $1 and content like '%控制饮食不吃宵夜%'",
    [owner],
  );
  expect(promotedState).toBe("candidate");

  // Disabling chat_memory_settings immediately empties chat_messages
  await asUser(owner);
  const access = await val<{ version: number }>("select public.chat_memory_access() v");
  await db.query("select public.set_chat_memory_access($1, false, $2)", [owner, access.version]);
  await db.query(
    `insert into public.personal_items(kind, content) values
       ('memo', '新的一周继续整理读书笔记与工作节奏记录一'),
       ('memo', '新的一周继续整理读书笔记与工作节奏记录二'),
       ('memo', '新的一周继续整理读书笔记与工作节奏记录三')`,
  );
  await asAdmin();
  await db.query(
    "update private.user_worker_state set last_memory_consolidated_at = now() - interval '4 days' where user_id = $1",
    [owner],
  );
  await asService();
  const batchAfterOptOut = (
    await val<{ user_id: string; chat_messages: unknown[] }[]>(
      "select public.list_cross_source_candidates(72, 15, 3, 20, 6) v",
    )
  ).find((b) => b.user_id === owner)!;
  expect(batchAfterOptOut.chat_messages).toEqual([]);
});

it("private.memory_profile_summaries invalidates in 0ms on edit, archive, forget, consent revoke, or expiry", async () => {
  const owner = await createActor();
  const peer = await createActor();
  const rid = await createSpace(owner, "summary-space");

  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 hour')",
  );
  const m1Src = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '我习惯每天清晨六点半喝一杯温水') returning id v",
  );
  const m2Src = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '我周末喜欢去植物园慢走看树') returning id v",
  );

  await asAdmin();
  const createConfirmed = async (srcId: string, content: string) => {
    const mid = await val<string>(
      `insert into private.memory_units(
         scope_type, owner_id, memory_type, context_tag, content,
         confirmation_state, lifecycle_state, authorization_snapshot
       ) values (
         'personal', $1, 'preference', 'care', $2,
         'confirmed', 'active', private.memory_source_authorization('personal_items', $3)
       ) returning id v`,
      [owner, content, srcId],
    );
    await db.query(
      `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
       values ($1, 'personal_items', $2, 1, private.memory_source_authorization('personal_items', $2))`,
      [mid, srcId],
    );
    return mid;
  };
  const mem1 = await createConfirmed(m1Src, "我习惯每天清晨六点半喝温水");
  const mem2 = await createConfirmed(m2Src, "我周末喜欢去植物园慢走");

  const currentFingerprints = async () =>
    val<{ id: string; version: number }[]>(
      `select coalesce(jsonb_agg(jsonb_build_object('id', id, 'version', version) order by id), '[]'::jsonb) v
         from private.memory_units
        where owner_id = $1 and scope_type = 'personal'
          and confirmation_state = 'confirmed' and lifecycle_state = 'active'
          and (valid_until is null or valid_until > clock_timestamp())
          and private.memory_unit_valid(id)`,
      [owner],
    );

  // Upsert with incomplete or cross-user fingerprints must fail with STALE_CONTEXT
  await asService();
  await db.exec("savepoint bad_fp");
  await expect(
    db.query("select public.upsert_profile_summary($1, '仅一条指纹', $2::jsonb)", [
      owner,
      JSON.stringify([{ id: mem1, version: 1 }]),
    ]),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.exec("rollback to savepoint bad_fp");

  await db.exec("savepoint cross_user_fp");
  await expect(
    db.query("select public.upsert_profile_summary($1, '跨人指纹', $2::jsonb)", [
      peer,
      JSON.stringify([{ id: mem1, version: 1 }, { id: mem2, version: 1 }]),
    ]),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.exec("rollback to savepoint cross_user_fp");

  // Valid upsert succeeds & verified read returns summary
  await asAdmin();
  const fps1 = await currentFingerprints();
  await asService();
  const stored = await val<{ summary_text: string; source_fingerprints: unknown[] }>(
    "select public.upsert_profile_summary($1, '习惯早起喝温水，周末喜欢在植物园散步放松。', $2::jsonb) v",
    [owner, JSON.stringify(fps1)],
  );
  expect(stored.summary_text).toContain("植物园");
  expect(
    await val<{ summary_text: string } | null>(
      "select public.get_verified_profile_summary($1) v",
      [owner],
    ),
  ).toMatchObject({ summary_text: "习惯早起喝温水，周末喜欢在植物园散步放松。" });

  // 1) User edits mem1 via correct_memory -> version bumps -> 0ms invalidation (NULL)!
  await asUser(owner);
  await db.query("select public.correct_memory($1, 1, '我习惯每天清晨七点喝温水')", [mem1]);
  await asService();
  expect(
    await val<unknown>("select public.get_verified_profile_summary($1) v", [owner]),
  ).toBeNull();

  // Re-cache with updated version -> valid again
  await asAdmin();
  const fps2 = await currentFingerprints();
  await asService();
  await db.query("select public.upsert_profile_summary($1, '更新后的画像摘要', $2::jsonb)", [
    owner,
    JSON.stringify(fps2),
  ]);
  expect(
    await val<{ summary_text: string } | null>(
      "select public.get_verified_profile_summary($1) v",
      [owner],
    ),
  ).not.toBeNull();

  // 2) User archives mem2 -> 0ms invalidation (NULL)!
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'archive')", [mem2]);
  await asService();
  expect(
    await val<unknown>("select public.get_verified_profile_summary($1) v", [owner]),
  ).toBeNull();

  // Restore mem2 and re-cache -> valid again
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'restore')", [mem2]);
  await asAdmin();
  const fps3 = await currentFingerprints();
  await asService();
  await db.query("select public.upsert_profile_summary($1, '恢复后的画像摘要', $2::jsonb)", [
    owner,
    JSON.stringify(fps3),
  ]);
  expect(
    await val<{ summary_text: string } | null>(
      "select public.get_verified_profile_summary($1) v",
      [owner],
    ),
  ).not.toBeNull();

  // 3) User forgets mem2 -> 0ms invalidation (NULL)!
  await asUser(owner);
  await db.query("select public.manage_memory($1, 'forget')", [mem2]);
  await asService();
  expect(
    await val<unknown>("select public.get_verified_profile_summary($1) v", [owner]),
  ).toBeNull();

  // Re-cache on remaining mem1 -> valid again
  await asAdmin();
  const fps4 = await currentFingerprints();
  expect(fps4).toHaveLength(1);
  await asService();
  await db.query("select public.upsert_profile_summary($1, '仅剩 mem1 的摘要', $2::jsonb)", [
    owner,
    JSON.stringify(fps4),
  ]);
  expect(
    await val<{ summary_text: string } | null>(
      "select public.get_verified_profile_summary($1) v",
      [owner],
    ),
  ).not.toBeNull();

  // 4) User revokes source_memory consent -> 0ms invalidation (NULL)!
  await asUser(owner);
  await changeMemory(db, null, { sources: { personal_items: false, private_notes: false } });
  await asService();
  expect(
    await val<unknown>("select public.get_verified_profile_summary($1) v", [owner]),
  ).toBeNull();

  // Re-enable consent + add short-TTL chat memory -> test expiry invalidation
  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items', 'private_notes'], now() - interval '1 hour')",
  );
  const tRecent = await startChatTurn(owner, rid, "这两周在集中准备考试");
  await asService();
  await db.query("select public.finish_chat_request($1, $2, $3, $4, '加油', $5::jsonb)", [
    owner,
    tRecent.req,
    tRecent.token,
    tRecent.msg,
    JSON.stringify({
      memoryAction: {
        op: "remember",
        content: "我这两周在集中准备考试",
        horizon: "recent",
        grantVersion: 1,
      },
    }),
  ]);
  await asAdmin();
  const fps5 = await currentFingerprints();
  await asService();
  await db.query("select public.upsert_profile_summary($1, '含近期考试记忆摘要', $2::jsonb)", [
    owner,
    JSON.stringify(fps5),
  ]);
  expect(
    await val<{ summary_text: string } | null>(
      "select public.get_verified_profile_summary($1) v",
      [owner],
    ),
  ).not.toBeNull();

  // Expire the recent chat memory -> 0ms invalidation (NULL)!
  await asAdmin();
  await db.query(
    "update private.memory_units set valid_until = clock_timestamp() - interval '5 seconds' where owner_id = $1 and context_tag = 'chat'",
    [owner],
  );
  await asService();
  expect(
    await val<unknown>("select public.get_verified_profile_summary($1) v", [owner]),
  ).toBeNull();
});

it("execute_account_deletion erases narrative summaries, personal style playbooks, and ACE utility state", async () => {
  const owner = await createActor();
  const peer = await createActor();
  const rid = await createSpace(owner, "erase-space");

  await asAdmin();
  await db.query(
    "insert into public.relationship_members(relationship_id, user_id) values ($1, $2)",
    [rid, peer],
  );

  // Seed owner confirmed memory + narrative profile summary
  await asUser(owner);
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory', true, null, array['personal_items'], now() - interval '1 hour')",
  );
  const srcId = await val<string>(
    "insert into public.personal_items(kind, content) values ('memo', '每天晚饭后喜欢听十五分钟爵士乐') returning id v",
  );
  await asAdmin();
  const memId = await val<string>(
    `insert into private.memory_units(
       scope_type, owner_id, memory_type, context_tag, content,
       confirmation_state, lifecycle_state, authorization_snapshot
     ) values (
       'personal', $1, 'preference', 'care', '每天晚饭后喜欢听十五分钟爵士乐',
       'confirmed', 'active', private.memory_source_authorization('personal_items', $2)
     ) returning id v`,
    [owner, srcId],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     values ($1, 'personal_items', $2, 1, private.memory_source_authorization('personal_items', $2))`,
    [memId, srcId],
  );

  await asService();
  await db.query("select public.upsert_profile_summary($1, '晚饭后爱听爵士乐', $2::jsonb)", [
    owner,
    JSON.stringify([{ id: memId, version: 1 }]),
  ]);

  // Seed personal style playbooks for both owner and peer (strict owner_id isolation)
  await db.query(
    "select public.upsert_personal_style_utility($1, 'verbosity', 'concise', $2::jsonb)",
    [owner, JSON.stringify({ weighted_pos: 2.0, weighted_neg: 0.0, covered: 2 })],
  );
  await db.query(
    "select public.upsert_personal_style_utility($1, 'recap_tone', 'gentle_postcard', $2::jsonb)",
    [peer, JSON.stringify({ weighted_pos: 1.0, weighted_neg: 0.0, covered: 1 })],
  );
  expect(
    await val<{ dimension: string; option_key: string }[]>(
      "select public.get_personal_style_playbook($1) v",
      [owner],
    ),
  ).toEqual([
    expect.objectContaining({ dimension: "verbosity", option_key: "concise" }),
  ]);
  expect(
    await val<{ dimension: string; option_key: string }[]>(
      "select public.get_personal_style_playbook($1) v",
      [peer],
    ),
  ).toEqual([
    expect.objectContaining({ dimension: "recap_tone", option_key: "gentle_postcard" }),
  ]);

  // Seed ACE advice playbooks with utility_meta for both owner and peer
  await asAdmin();
  await db.query(
    `insert into private.ace_advice_playbooks(
       relationship_id, recipient_id, rule_id, section, content, helpful, harmful, neutral, utility_meta
     ) values
       ($1, $2, 'seed_1', 'tone', '温和简短', 2, 0, 0, '{"weighted_pos":2.0}'::jsonb),
       ($1, $3, 'seed_1', 'tone', '温和简短', 1, 0, 0, '{"weighted_pos":1.0}'::jsonb)`,
    [rid, owner, peer],
  );

  // Verify get_my_ace_playbook projects utility_meta for owner
  await asUser(owner);
  const myRules = await val<{ id: string; utility_meta: { weighted_pos: number } }[]>(
    "select public.get_my_ace_playbook($1) v",
    [rid],
  );
  expect(myRules[0].utility_meta).toEqual({ weighted_pos: 2.0 });

  // Execute account deletion for owner
  await asAdmin();
  await db.query(
    "insert into public.deletion_requests(user_id, scheduled_at) values ($1, now() - interval '1 day')",
    [owner],
  );
  await asService();
  await db.query("select public.execute_account_deletion($1)", [owner]);

  // All of owner's summary, personal style, and ACE rows must be completely erased; peer's untouched!
  await asAdmin();
  expect(
    await val<number>(
      "select count(*)::int v from private.memory_profile_summaries where owner_id = $1",
      [owner],
    ),
  ).toBe(0);
  expect(
    await val<number>(
      "select count(*)::int v from private.personal_style_playbooks where owner_id = $1",
      [owner],
    ),
  ).toBe(0);
  expect(
    await val<number>(
      "select count(*)::int v from private.ace_advice_playbooks where recipient_id = $1",
      [owner],
    ),
  ).toBe(0);

  // Peer's personal style & ACE playbook remain completely intact!
  expect(
    await val<number>(
      "select count(*)::int v from private.personal_style_playbooks where owner_id = $1",
      [peer],
    ),
  ).toBe(1);
  expect(
    await val<number>(
      "select count(*)::int v from private.ace_advice_playbooks where recipient_id = $1",
      [peer],
    ),
  ).toBe(1);
});
