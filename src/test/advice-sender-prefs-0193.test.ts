import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { changeAdvice, changeMemory } from "./consent-fixtures";

type Job = { id: string; token: string; relationship_id: string };
type Enrichment = {
  recipient_id: string;
  ace_playbook: Array<{ id: string; content: string }>;
  shared_memories: string[];
  recent_feedback: Array<{ feedback: string; reason: string | null }>;
  sender_preferences: Array<{ field: string; value: string }>;
  sender_memories: string[];
  recent_titles: string[];
};

let db: PGlite;
let a: string;
let b: string;
let c: string;
let spaceAB: string;
let spaceAC: string;
let spaceBC: string;
let compA: string;

async function asAdmin() {
  await db.exec("reset role; reset request.jwt.claim.sub");
}

async function asUser(uid: string) {
  await asAdmin();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub', $1, false)", [uid]);
}

async function asAnon() {
  await asAdmin();
  await db.exec("set role anon");
}

async function asService() {
  await asAdmin();
  await db.exec("set role service_role");
}

async function v<T = unknown>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0]?.v;
}

async function seedNotes(owner: string, space: string, count = 3) {
  await asAdmin();
  const ids: string[] = [];
  for (let i = 0; i < count; i++) {
    const id = await v<string>(
      `insert into public.private_notes(owner_id, relationship_id, content, mood, created_at)
       values ($1, $2, $3, '疲倦', clock_timestamp() - make_interval(days => $4::int))
       returning id v`,
      [owner, space, `合成情绪记录-${i}，最近节奏有点紧`, i % 2],
    );
    ids.push(id);
    await db.query(
      `insert into private.advice_source_events(relationship_id, owner_id, source_id, revision, event_type)
       select relationship_id, owner_id, id, revision, 'upsert'
         from public.private_notes
        where id = $1
       on conflict do nothing`,
      [id],
    );
  }
  return ids;
}

async function prepareAdviceJob(owner = a, space = spaceAB): Promise<Job> {
  await asUser(owner);
  await changeAdvice(db, space, true);
  // Keep B's advice switch off in spaceAB so claim deterministically picks A->B.
  await asUser(b);
  await changeAdvice(db, spaceAB, false);
  await asAdmin();
  await db.query(
    "update private.advice_setting_epochs set changed_at = now() - interval '5 days' where owner_id = $1 and relationship_id = $2",
    [owner, space],
  );
  await db.exec("update private.advice_runtime set introduced_at = now() - interval '5 days'");
  await seedNotes(owner, space, 3);
  await asService();
  const job = await v<Job | null>("select public.claim_advice_job() v");
  expect(job).toBeTruthy();
  expect(job!.relationship_id).toBe(space);
  await db.query("select public.advice_job_context($1, $2)", [job!.id, job!.token]);
  return job!;
}

async function saveChatMemory(owner: string, space: string, content: string): Promise<string> {
  await asUser(owner);
  const req = randomUUID();
  const claim = await v<{ token: string }>(
    "select public.begin_chat_request($1, $2, null, $3, $4::jsonb) v",
    [req, space, `请记住：${content}`, JSON.stringify({ personal: true, history: true })],
  );
  await asService();
  const ctx = await v<{ chat_memory_version: number }>(
    "select public.chat_request_context($1, $2, $3) v",
    [owner, req, claim.token],
  );
  expect(ctx.chat_memory_version).toBeGreaterThan(0);
  await db.query(
    "select public.finish_chat_request($1, $2, $3, $4, $5, $6::jsonb)",
    [
      owner,
      req,
      claim.token,
      `请记住：${content}`,
      "好的，我记住了。",
      JSON.stringify({
        memoryAction: {
          op: "remember",
          content,
          horizon: "long_term",
          grantVersion: ctx.chat_memory_version,
        },
      }),
    ],
  );
  await asAdmin();
  const mid = await v<string>(
    `select id v from private.memory_units
      where owner_id = $1 and relationship_id = $2 and context_tag = 'chat' and content = $3
      order by created_at desc limit 1`,
    [owner, space, content],
  );
  expect(mid).toBeTruthy();
  return mid;
}

async function seedInferredPersonalMemory(opts: {
  owner: string;
  sourceTable: "personal_items" | "private_notes";
  sourceSpace: string | null;
  memorySpace: string | null;
  memoryType: "preference" | "pattern" | "goal";
  contextTag: string;
  content: string;
  confirmed?: boolean;
  validUntilSql?: string;
}): Promise<string> {
  await asAdmin();
  let sourceId: string;
  if (opts.sourceTable === "personal_items") {
    sourceId = await v<string>(
      `insert into public.personal_items(owner_id, kind, content)
       values ($1, 'memo', $2) returning id v`,
      [opts.owner, `来源记录：${opts.content}`],
    );
  } else {
    sourceId = await v<string>(
      `insert into public.private_notes(owner_id, relationship_id, content)
       values ($1, $2, $3) returning id v`,
      [opts.owner, opts.sourceSpace, `来源情绪：${opts.content}`],
    );
  }

  const authSnap = await v<Record<string, unknown> | null>(
    "select private.memory_source_authorization($1, $2) v",
    [opts.sourceTable, sourceId],
  );
  expect(authSnap).toBeTruthy();

  const validUntilExpr = opts.validUntilSql ?? "null";
  const mid = await v<string>(
    `insert into private.memory_units(
       scope_type, owner_id, relationship_id, memory_type, context_tag,
       content, confirmation_state, lifecycle_state, authorization_snapshot, valid_until
     )
     values (
       'personal', $1, $2, $3, $4,
       $5, $6, 'active', $7::jsonb, ${validUntilExpr}
     )
     returning id v`,
    [
      opts.owner,
      opts.memorySpace,
      opts.memoryType,
      opts.contextTag,
      opts.content,
      opts.confirmed === false ? "candidate" : "confirmed",
      JSON.stringify(authSnap),
    ],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     select $1, source_table, source_id, revision, $4::jsonb
       from private.source_revisions
      where source_table = $2 and source_id = $3`,
    [mid, opts.sourceTable, sourceId, JSON.stringify(authSnap)],
  );
  return mid;
}

async function seedConfirmedSharedMemory(space: string, author: string, content: string): Promise<string> {
  await asUser(a);
  await changeMemory(db, space, { enabled: true });
  await asUser(b);
  await changeMemory(db, space, { enabled: true });
  await asAdmin();
  await db.query(
    "update private.memory_consents set since_at = now() - interval '2 days' where relationship_id = $1 and purpose = 'space_memory'",
    [space],
  );
  const recipient = author === a ? b : a;
  const cardId = randomUUID();
  await db.query(
    `insert into public.relationship_wish_cards(id, relationship_id, sender_id, recipient_id, kind, status, public_content)
     values ($1, $2, $3, $4, 'message', 'accepted', $5)`,
    [cardId, space, author, recipient, content],
  );
  const authSnap = await v<Record<string, unknown> | null>(
    "select private.memory_source_authorization('relationship_wish_cards', $1) v",
    [cardId],
  );
  expect(authSnap).toBeTruthy();
  const mid = await v<string>(
    `insert into private.memory_units(
       scope_type, owner_id, relationship_id, memory_type,
       content, factual_basis, confirmation_state, lifecycle_state, authorization_snapshot
     )
     values ('shared', null, $1, 'shared_fact', $2, $3::jsonb, 'confirmed', 'active', $4::jsonb)
     returning id v`,
    [
      space,
      content,
      JSON.stringify([{ source_id: cardId, quote: content }]),
      JSON.stringify(authSnap),
    ],
  );
  await db.query(
    `insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
     select $1, source_table, source_id, revision, $3::jsonb
       from private.source_revisions
      where source_table = 'relationship_wish_cards' and source_id = $2`,
    [mid, cardId, JSON.stringify(authSnap)],
  );
  return mid;
}

describe("0193 advice sender preferences, 2A sender memories, recent titles & revocation fencing", () => {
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
      if (file.endsWith(".sql")) {
        await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
      }
    }
  }, 45000);

  afterAll(async () => {
    await db?.close();
  });

  beforeEach(async () => {
    await asAdmin();
    await db.exec(`
      update public.relationship_advice_settings set enabled = false;
      update private.advice_source_events set processed_at = now();
      update private.advice_jobs set status = 'invalid' where status = 'running';
      update private.advice_runtime
         set policy_version = 'p4a-template-v1',
             window_hour = extract(hour from clock_timestamp() at time zone 'Asia/Shanghai')::int,
             window_minutes = 60,
             min_interval_hours = 48,
             repeat_days = 7;
    `);

    a = randomUUID();
    b = randomUUID();
    c = randomUUID();
    spaceAB = randomUUID();
    spaceAC = randomUUID();
    spaceBC = randomUUID();

    await db.query("insert into auth.users(id) values ($1), ($2), ($3)", [a, b, c]);
    for (const [sid, creator] of [
      [spaceAB, a],
      [spaceAC, a],
      [spaceBC, b],
    ] as const) {
      await db.query(
        "insert into public.relationships(id, created_by, name, type) values ($1, $2, 'synthetic', 'friend')",
        [sid, creator],
      );
    }
    await db.query(
      `insert into public.relationship_members(relationship_id, user_id)
       values ($1, $2), ($1, $3),
              ($4, $2), ($4, $5),
              ($6, $3), ($6, $5)`,
      [spaceAB, a, b, spaceAC, c, spaceBC],
    );
    await db.query(
      "update private.membership_epochs set changed_at = now() - interval '5 days' where relationship_id = any($1::uuid[])",
      [[spaceAB, spaceAC, spaceBC]],
    );

    await asUser(a);
    compA = await v<string>("select public.ensure_companion_space() v");
    // Enable source_memory for A with backdated since_at so newly seeded memos/notes are authorized.
    await asAdmin();
    await db.query(
      `insert into private.memory_consents(owner_id, relationship_id, purpose, enabled, source_tables, since_at)
       values ($1, null, 'source_memory', true, array['personal_items', 'private_notes'], now() - interval '2 days')
       on conflict (owner_id, purpose) where relationship_id is null
       do update set enabled = true, source_tables = excluded.source_tables, since_at = excluded.since_at`,
      [a],
    );
    await db.query(
      `insert into private.memory_consents(owner_id, relationship_id, purpose, enabled, source_tables, since_at)
       values ($1, null, 'source_memory', true, array['personal_items', 'private_notes'], now() - interval '2 days')
       on conflict (owner_id, purpose) where relationship_id is null
       do update set enabled = true, source_tables = excluded.source_tables, since_at = excluded.since_at`,
      [b],
    );
    await asAdmin();
  });

  it("1. returns sender A care/conflict/tone/avoid preferences when profile_memory is on, excluding focus and B", async () => {
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({
        care: "  先安静陪我坐一会儿，不用马上给解决方案  ",
        conflict: "先各自冷静半小时再温和沟通",
        tone: "轻松自然像熟人聊天",
        avoid: "不要一上来就说教或连环追问",
        focus: "绝密个人目标：年底考过某个资格证",
      }),
    ]);

    await asUser(b);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({
        care: "绝密接收方B偏好：不要泄露到A的建议输入",
        tone: "接收方B语气偏好",
      }),
    ]);

    const job = await prepareAdviceJob(a, spaceAB);

    // advice_job_context contract must remain strictly unchanged
    await asService();
    const ctx = await v<Record<string, unknown>>(
      "select public.advice_job_context($1, $2) v",
      [job.id, job.token],
    );
    expect(Object.keys(ctx).sort()).toEqual([
      "allowed_actions",
      "emotions",
      "recipient_tone",
      "relationship_type",
    ]);
    expect(JSON.stringify(ctx)).not.toMatch(/先安静陪我|绝密个人目标|绝密接收方B/);

    const enrichment = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job.id, job.token],
    );
    expect(enrichment.sender_preferences).toEqual([
      { field: "avoid", value: "不要一上来就说教或连环追问" },
      { field: "care", value: "先安静陪我坐一会儿，不用马上给解决方案" },
      { field: "conflict", value: "先各自冷静半小时再温和沟通" },
      { field: "tone", value: "轻松自然像熟人聊天" },
    ]);
    expect(JSON.stringify(enrichment)).not.toContain("绝密个人目标");
    expect(JSON.stringify(enrichment)).not.toContain("绝密接收方B");
    expect(JSON.stringify(enrichment)).not.toContain("接收方B语气偏好");

    // sender_pref_hash is now persisted on the job row
    await asAdmin();
    const storedHash = await v<string | null>(
      "select sender_pref_hash v from private.advice_jobs where id = $1",
      [job.id],
    );
    expect(storedHash).toMatch(/^[0-9a-f]{32}$/);
  });

  it("2. omits sender preferences when profile_memory is disabled, suppressed, archived, or account deletion pauses memory", async () => {
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({
        care: "带杯热饮就好",
        conflict: "晚点心平气和再聊",
        tone: "温柔一点",
        avoid: "别在忙的时候催回复",
      }),
    ]);

    // Suppress `care` via memory_suppressions AND archive `tone`'s synced memory unit
    await asAdmin();
    const careId = await v<string>(
      "select id v from private.profile_entries where owner_id = $1 and field = 'care'",
      [a],
    );
    await db.query(
      "insert into private.memory_suppressions(owner_id, source_table, source_id) values ($1, 'profile_entries', $2)",
      [a, careId],
    );
    const toneMemId = await v<string>(
      `select ms.memory_id v
         from private.memory_sources ms
         join private.profile_entries pe on pe.id = ms.source_id
        where ms.source_table = 'profile_entries' and pe.owner_id = $1 and pe.field = 'tone'`,
      [a],
    );
    await asUser(a);
    await db.query("select public.manage_memory($1, 'archive')", [toneMemId]);

    const job1 = await prepareAdviceJob(a, spaceAB);
    await asService();
    const enrich1 = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job1.id, job1.token],
    );
    expect(enrich1.sender_preferences).toEqual([
      { field: "avoid", value: "别在忙的时候催回复" },
      { field: "conflict", value: "晚点心平气和再聊" },
    ]);

    // Turn off profile_memory -> fresh job returns []
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(false)");
    await asAdmin();
    await db.query("update private.advice_jobs set status = 'invalid', window_start = null, window_end = null, scope_since = null, recipient_epoch = null, policy_version = null, runtime_snapshot = null, policy_hash = null, memory_snapshot = null, sender_pref_hash = null where id = $1", [job1.id]);

    const job2 = await prepareAdviceJob(a, spaceAB);
    await asService();
    const enrich2 = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job2.id, job2.token],
    );
    expect(enrich2.sender_preferences).toEqual([]);

    // Request account deletion (account-level memory pause) -> hash changes & dispatch/enrichment blocked
    await asAdmin();
    const hashBeforeDel = await v<string>("select private.advice_sender_pref_hash($1) v", [a]);
    await asUser(a);
    await db.query("select public.request_account_deletion()");
    await asAdmin();
    const hashAfterDel = await v<string>("select private.advice_sender_pref_hash($1) v", [a]);
    expect(hashAfterDel).not.toBe(hashBeforeDel);

    await asService();
    expect(await v<boolean>("select public.check_advice_dispatch($1, $2) v", [job2.id, job2.token])).toBe(false);
    await expect(
      db.query("select public.advice_job_enrichment($1, $2)", [job2.id, job2.token]),
    ).rejects.toThrow("STALE_CONTEXT");
  });

  it("3. returns 2A-scoped sender_memories (global portrait + current space + companion chat), blocks other 2-person spaces, and snapshots all refs", async () => {
    // Enable profile_memory too to ensure profile_entries-backed memory_units are NOT duplicated in sender_memories
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({ care: "喜欢简短问候", focus: "私人年度计划不可泄露" }),
    ]);

    // Confirmed global portraits (preference & communication style prioritized)
    const globalPrefId = await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "压力大的时候偏爱轻松散步而不是讲道理",
    });
    const globalStyleId = await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "pattern",
      contextTag: "communication",
      content: "心情低落时更希望先被倾听再商量办法",
    });
    // Current-space personal memory from private_notes in spaceAB
    const curSpaceMemId = await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "private_notes",
      sourceSpace: spaceAB,
      memorySpace: spaceAB,
      memoryType: "pattern",
      contextTag: "event",
      content: "在AB空间遇到忙碌周时喜欢周末喝热茶放松",
    });

    // MUST BE EXCLUDED:
    // (1) goal memory
    await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "goal",
      contextTag: "goal",
      content: "绝密人生目标不得进入跨人建议",
    });
    // (2) unconfirmed candidate memory
    await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "未确认候选记忆不得进入",
      confirmed: false,
    });
    // (3) expired memory
    await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "已过期偏好记忆不得进入",
      validUntilSql: "clock_timestamp() - interval '1 hour'",
    });
    // (4) personal memory derived from private_notes in OTHER spaceAC
    await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "private_notes",
      sourceSpace: spaceAC,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "来自AC空间的私人笔记记忆绝不能泄露给B",
    });
    // (5) B's personal memory
    await seedInferredPersonalMemory({
      owner: b,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "接收方B自己的个人记忆不得混入",
    });

    // Chat memories: current spaceAB + companion compA (allowed) vs other 2-person spaceAC (FORBIDDEN)
    const curChatId = await saveChatMemory(a, spaceAB, "在AB空间聊过最近喜欢下班后听轻音乐");
    const compChatId = await saveChatMemory(a, compA, "在陪伴空间提过晚上喝洋甘菊茶能助眠");
    const otherChatId = await saveChatMemory(a, spaceAC, "在AC空间和C的绝密聊天记忆绝不能给B");

    // Also seed a confirmed shared memory in spaceAB to verify mixed shared + personal snapshot works end-to-end
    const sharedId = await seedConfirmedSharedMemory(spaceAB, a, "我们约定周日晚上一起散步");

    const job = await prepareAdviceJob(a, spaceAB);
    await asService();
    const enrichment = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job.id, job.token],
    );

    expect(enrichment.shared_memories).toEqual(["心里话：我们约定周日晚上一起散步"]);
    expect(enrichment.sender_memories).toHaveLength(5);
    expect(enrichment.sender_memories).toEqual(
      expect.arrayContaining([
        "压力大的时候偏爱轻松散步而不是讲道理",
        "心情低落时更希望先被倾听再商量办法",
        "在AB空间遇到忙碌周时喜欢周末喝热茶放松",
        "在AB空间聊过最近喜欢下班后听轻音乐",
        "在陪伴空间提过晚上喝洋甘菊茶能助眠",
      ]),
    );
    // Priority ordering: preference & communication style come before habit/chat
    expect(enrichment.sender_memories.slice(0, 2)).toEqual(
      expect.arrayContaining([
        "压力大的时候偏爱轻松散步而不是讲道理",
        "心情低落时更希望先被倾听再商量办法",
      ]),
    );
    // Forbidden leaks must NOT appear anywhere
    const serialized = JSON.stringify(enrichment);
    expect(serialized).not.toContain("在AC空间和C的绝密聊天记忆");
    expect(serialized).not.toContain("来自AC空间的私人笔记记忆");
    expect(serialized).not.toContain("绝密人生目标");
    expect(serialized).not.toContain("未确认候选记忆");
    expect(serialized).not.toContain("已过期偏好记忆");
    expect(serialized).not.toContain("接收方B自己的个人记忆");
    expect(serialized).not.toContain("私人年度计划不可泄露");
    expect(enrichment.sender_memories).not.toContain("希望被关心的方式：喜欢简短问候");

    // All 5 sender_memories + 1 shared_memory are recorded in j.memory_snapshot.items (and NOT otherChatId)
    await asAdmin();
    const snapIds = await v<string[]>(
      `select array_agg((x->>'id')::uuid order by (x->>'id')) v
         from private.advice_jobs j
         join private.memory_context_snapshots s on s.id = j.memory_snapshot
         cross join jsonb_array_elements(s.items) x
        where j.id = $1`,
      [job.id],
    );
    expect(snapIds).toEqual(
      [sharedId, globalPrefId, globalStyleId, curSpaceMemId, curChatId, compChatId].sort(),
    );
    expect(snapIds).not.toContain(otherChatId);

    // check_advice_dispatch passes and publish_evolved_relationship_advice succeeds atomically
    await asService();
    expect(await v<boolean>("select public.check_advice_dispatch($1, $2) v", [job.id, job.token])).toBe(true);
    expect(
      await v<boolean>(
        "select public.publish_evolved_relationship_advice($1, $2, 'offer_company', '今晚轻松走走', '最近节奏有点紧，方便的话可以一起散散步。', '{}') v",
        [job.id, job.token],
      ),
    ).toBe(true);

    // Post-publish: all 6 memory dependencies are attached, and forgetting compChatId invalidates artifact
    await asAdmin();
    const adviceId = await v<string>(
      "select result_id v from private.advice_jobs where id = $1",
      [job.id],
    );
    expect(
      await v<number>(
        "select count(*)::int v from private.context_dependencies where artifact_kind = 'relationship_advice' and artifact_id = $1 and dependency_kind = 'memory'",
        [adviceId],
      ),
    ).toBe(6);
    expect(
      await v<boolean>("select private.context_artifact_valid('relationship_advice', $1) v", [adviceId]),
    ).toBe(true);

    await asUser(a);
    await db.query("select public.manage_memory($1, 'forget')", [compChatId]);
    await asAdmin();
    expect(
      await v<boolean>("select private.context_artifact_valid('relationship_advice', $1) v", [adviceId]),
    ).toBe(false);
  });

  it.each([
    "edit_pref",
    "delete_pref",
    "suppress_pref",
    "disable_profile_memory",
    "toggle_profile_memory_version",
    "forget_personal_memory",
    "edit_personal_memory",
    "disable_chat_memory",
    "forget_companion_chat_memory",
  ])("4. in-flight %s after enrichment fails check_advice_dispatch and rejects publish with STALE_CONTEXT", async (mutation) => {
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({
        care: "先听我说说今天的事",
        conflict: "给一点缓冲时间",
        tone: "温和简短",
      }),
    ]);

    const portraitId = await seedInferredPersonalMemory({
      owner: a,
      sourceTable: "personal_items",
      sourceSpace: null,
      memorySpace: null,
      memoryType: "preference",
      contextTag: "care",
      content: "加班后偏爱安静喝热汤",
    });
    const compChatId = await saveChatMemory(a, compA, "睡前喜欢听雨声白噪音");

    const job = await prepareAdviceJob(a, spaceAB);
    await asService();
    const enrich = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job.id, job.token],
    );
    expect(enrich.sender_preferences).toHaveLength(3);
    expect(enrich.sender_memories).toHaveLength(2);
    expect(await v<boolean>("select public.check_advice_dispatch($1, $2) v", [job.id, job.token])).toBe(true);

    // Apply the in-flight mutation
    if (mutation === "edit_pref") {
      await asUser(a);
      await db.query("select public.save_personal_preference_answers($1::jsonb, 1, true)", [
        JSON.stringify({
          care: "换个方式：直接帮我点一杯热茶",
          conflict: "给一点缓冲时间",
          tone: "温和简短",
        }),
      ]);
    } else if (mutation === "delete_pref") {
      await asUser(a);
      await db.query("select public.save_personal_preference_answers($1::jsonb, 1, true)", [
        JSON.stringify({
          care: "先听我说说今天的事",
          conflict: "给一点缓冲时间",
          tone: "",
        }),
      ]);
    } else if (mutation === "suppress_pref") {
      await asAdmin();
      const conflictId = await v<string>(
        "select id v from private.profile_entries where owner_id = $1 and field = 'conflict'",
        [a],
      );
      await db.query(
        "insert into private.memory_suppressions(owner_id, source_table, source_id) values ($1, 'profile_entries', $2)",
        [a, conflictId],
      );
    } else if (mutation === "disable_profile_memory") {
      await asUser(a);
      await db.query("select public.set_personal_preference_analysis(false)");
    } else if (mutation === "toggle_profile_memory_version") {
      await asUser(a);
      await db.query("select public.set_personal_preference_analysis(false)");
      await db.query("select public.set_personal_preference_analysis(true)");
    } else if (mutation === "forget_personal_memory") {
      await asUser(a);
      await db.query("select public.manage_memory($1, 'forget')", [portraitId]);
    } else if (mutation === "edit_personal_memory") {
      await asAdmin();
      await db.query(
        "update private.memory_units set content = '已修改的个人记忆', version = version + 1 where id = $1",
        [portraitId],
      );
    } else if (mutation === "disable_chat_memory") {
      await asAdmin();
      const chatVer = await v<number>(
        "select version::int v from private.chat_memory_settings where owner_id = $1",
        [a],
      );
      await asUser(a);
      await db.query("select public.set_chat_memory_access($1, false, $2)", [a, chatVer]);
    } else if (mutation === "forget_companion_chat_memory") {
      await asUser(a);
      await db.query("select public.manage_memory($1, 'forget')", [compChatId]);
    }

    await asService();
    expect(await v<boolean>("select public.check_advice_dispatch($1, $2) v", [job.id, job.token])).toBe(false);
    await expect(
      db.query("select public.advice_job_enrichment($1, $2)", [job.id, job.token]),
    ).rejects.toThrow("STALE_CONTEXT");
    await expect(
      db.query(
        "select public.publish_evolved_relationship_advice($1, $2, 'gentle_check_in', '轻轻问候一下', '最近辛苦啦，有空一起吃顿轻松的饭。', '{}')",
        [job.id, job.token],
      ),
    ).rejects.toThrow("STALE_CONTEXT");
    // Even action='none' must be rejected on stale context
    await expect(
      db.query(
        "select public.publish_evolved_relationship_advice($1, $2, 'none', '', '', '{}')",
        [job.id, job.token],
      ),
    ).rejects.toThrow("STALE_CONTEXT");
  });

  it("4b. ignores edits to unused focus / partner B preferences and cleanly recycles sender_pref_hash on failed retry", async () => {
    await asUser(a);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({ care: "安静陪着就行", focus: "旧目标" }),
    ]);

    const job1 = await prepareAdviceJob(a, spaceAB);
    await asService();
    await db.query("select public.advice_job_enrichment($1, $2)", [job1.id, job1.token]);

    // Updating A's private `focus` or B's preferences must NOT invalidate A's hash
    await asUser(a);
    await db.query("select public.save_personal_preference_answers($1::jsonb, 1, true)", [
      JSON.stringify({ care: "安静陪着就行", focus: "新私人目标" }),
    ]);
    await asUser(b);
    await db.query("select public.set_personal_preference_analysis(true)");
    await db.query("select public.save_personal_preference_answers($1::jsonb, 0, true)", [
      JSON.stringify({ care: "B的新偏好" }),
    ]);

    await asService();
    expect(await v<boolean>("select public.check_advice_dispatch($1, $2) v", [job1.id, job1.token])).toBe(true);

    // Fail job1 -> after backoff, claim_advice_job recycles window and clears sender_pref_hash on job1
    await db.query("select public.fail_advice_job($1, $2)", [job1.id, job1.token]);
    await asAdmin();
    await db.query("update private.advice_source_events set retry_at = now() - interval '1 second' where owner_id = $1", [a]);

    await asService();
    const job2 = await v<Job | null>("select public.claim_advice_job() v");
    expect(job2).toBeTruthy();
    expect(job2!.id).not.toBe(job1.id);

    await asAdmin();
    expect(
      await v<boolean>(
        "select status = 'failed' and window_start is null and memory_snapshot is null and sender_pref_hash is null v from private.advice_jobs where id = $1",
        [job1.id],
      ),
    ).toBe(true);

    await asService();
    await db.query("select public.advice_job_context($1, $2)", [job2!.id, job2!.token]);
    await db.query("select public.advice_job_enrichment($1, $2)", [job2!.id, job2!.token]);
    expect(
      await v<boolean>(
        "select public.publish_evolved_relationship_advice($1, $2, 'give_space', '留点轻松空隙', '今晚可以先各自放松一下，明天再慢慢聊。', '{}') v",
        [job2!.id, job2!.token],
      ),
    ).toBe(true);
  });

  it("5. returns up to 5 recent_titles for recipient B in the current space within 30 days, isolated from other spaces and reverse direction", async () => {
    await asAdmin();
    // 6 recent titles for B in spaceAB (only newest 5 should return, ordered desc)
    for (let i = 1; i <= 6; i++) {
      await db.query(
        `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
         values ($1, $2, $3, $4, '正文', now() - make_interval(days => $5::int))`,
        [spaceAB, a, b, `近期建议标题-${i}`, 12 - i], // i=6 is 6 days ago (newest), i=1 is 11 days ago (oldest)
      );
    }
    // Older than 30 days (excluded)
    await db.query(
      `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
       values ($1, $2, $3, '超期35天标题', '正文', now() - interval '35 days')`,
      [spaceAB, a, b],
    );
    // Blank title (excluded)
    await db.query(
      `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
       values ($1, $2, $3, '   ', '正文', now() - interval '3 days')`,
      [spaceAB, a, b],
    );
    // Other space spaceBC targeting B (MUST NOT leak into spaceAB)
    await db.query(
      `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
       values ($1, $2, $3, '其他空间BC给B的标题', '正文', now() - interval '3 days')`,
      [spaceBC, c, b],
    );
    // Reverse direction in spaceAB targeting A (MUST NOT leak into B's dedup list)
    await db.query(
      `insert into public.relationship_advice(relationship_id, source_user_id, target_user_id, title, advice, created_at)
       values ($1, $2, $3, '反向发给A的标题', '正文', now() - interval '3 days')`,
      [spaceAB, b, a],
    );

    const job = await prepareAdviceJob(a, spaceAB);
    await asService();
    const enrichment = await v<Enrichment>(
      "select public.advice_job_enrichment($1, $2) v",
      [job.id, job.token],
    );

    expect(enrichment.recent_titles).toEqual([
      "近期建议标题-6",
      "近期建议标题-5",
      "近期建议标题-4",
      "近期建议标题-3",
      "近期建议标题-2",
    ]);
    expect(enrichment.recent_titles).not.toContain("近期建议标题-1");
    expect(enrichment.recent_titles).not.toContain("超期35天标题");
    expect(enrichment.recent_titles).not.toContain("其他空间BC给B的标题");
    expect(enrichment.recent_titles).not.toContain("反向发给A的标题");
  });

  it("6. restricts advice worker RPCs strictly to service_role and hides private helpers from all API roles", async () => {
    await asAdmin();
    for (const role of ["anon", "authenticated", "service_role"] as const) {
      const privs = await v<boolean[]>(
        `select jsonb_build_array(
           has_function_privilege($1, 'public.claim_advice_job(integer)', 'EXECUTE'),
           has_function_privilege($1, 'public.advice_job_enrichment(uuid,uuid)', 'EXECUTE'),
           has_function_privilege($1, 'public.check_advice_dispatch(uuid,uuid)', 'EXECUTE'),
           has_function_privilege($1, 'public.publish_evolved_relationship_advice(uuid,uuid,text,text,text,text[])', 'EXECUTE'),
           has_function_privilege($1, 'private.advice_sender_pref_hash(uuid)', 'EXECUTE'),
           has_function_privilege($1, 'private.advice_memory_snapshot_valid(uuid,uuid,uuid)', 'EXECUTE')
         ) v`,
        [role],
      );
      expect(privs).toEqual([
        role === "service_role",
        role === "service_role",
        role === "service_role",
        role === "service_role",
        false,
        false,
      ]);
    }

    const fakeId = randomUUID();
    const fakeToken = randomUUID();
    for (const setRole of [() => asAnon(), () => asUser(a)]) {
      await setRole();
      await expect(
        db.query("select public.advice_job_enrichment($1, $2)", [fakeId, fakeToken]),
      ).rejects.toMatchObject({ code: "42501" });
      await expect(
        db.query("select public.check_advice_dispatch($1, $2)", [fakeId, fakeToken]),
      ).rejects.toMatchObject({ code: "42501" });
      await expect(
        db.query(
          "select public.publish_evolved_relationship_advice($1, $2, 'give_space', 't', 'b', '{}')",
          [fakeId, fakeToken],
        ),
      ).rejects.toMatchObject({ code: "42501" });
      await expect(
        db.query("select private.advice_sender_pref_hash($1)", [a]),
      ).rejects.toMatchObject({ code: "42501" });
    }
  });
});
