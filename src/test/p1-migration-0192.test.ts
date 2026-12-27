import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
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

async function expectRejects(fn: () => Promise<unknown>, pattern: string | RegExp) {
  await db.exec("savepoint sp_expect_err");
  try {
    await expect(fn()).rejects.toThrow(pattern);
  } finally {
    await db.exec("rollback to savepoint sp_expect_err; release savepoint sp_expect_err");
  }
}

async function createActor(): Promise<string> {
  const uid = randomUUID();
  await asAdmin();
  await db.query("insert into auth.users(id) values ($1)", [uid]);
  return uid;
}

async function createSpace(owner: string, name = "p1-space", isCompanion = false): Promise<string> {
  if (isCompanion) {
    await asUser(owner);
    return val<string>("select public.ensure_companion_space() v");
  }
  const sid = randomUUID();
  await asAdmin();
  await db.query(
    "insert into public.relationships(id, created_by, name, type, is_companion) values ($1, $2, $3, 'friend', false)",
    [sid, owner, name],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id, user_id) values ($1, $2)",
    [sid, owner],
  );
  return sid;
}

async function startChat(
  owner: string,
  rid: string,
  msg: string,
  ctx: Record<string, unknown> = { personal: true, history: true },
  threadId: string | null = null,
) {
  await asUser(owner);
  const req = randomUUID();
  const claim = await val<{ token: string }>(
    "select public.begin_chat_request($1, $2, $3, $4, $5::jsonb) v",
    [req, rid, threadId, msg, JSON.stringify(ctx)],
  );
  expect(claim.token).toBeTruthy();
  return { owner, rid, req, token: claim.token, msg };
}

async function readContext(turn: { owner: string; req: string; token: string }) {
  await asService();
  return val<{
    history: unknown[];
    chat_memory_version: number | null;
    confirmed_memories: Array<{
      id: string;
      version: number;
      content: string;
      field: string;
      memory_tier?: string;
    }>;
    is_companion: boolean;
    style_playbook: Array<{
      dimension: string;
      option_key: string;
      content: string;
      helpful: number;
      harmful: number;
      utility_meta: Record<string, unknown>;
    }>;
  }>("select public.chat_request_context($1, $2, $3) v", [turn.owner, turn.req, turn.token]);
}

async function finishChat(
  turn: { owner: string; req: string; token: string; msg: string },
  answer = "好的",
  metadata: Record<string, unknown> | null = null,
) {
  await asService();
  return val<{
    status: string;
    threadId: string;
    userMessageId: string;
    assistantMessageId: string;
  }>("select public.finish_chat_request($1, $2, $3, $4, $5, $6::jsonb) v", [
    turn.owner,
    turn.req,
    turn.token,
    turn.msg,
    answer,
    metadata ? JSON.stringify(metadata) : null,
  ]);
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}'::jsonb);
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
  await db.exec("rollback");
  await asAdmin();
});

afterAll(async () => {
  await db?.close();
});

describe("0192 idempotency, ACLs & legacy SQL fixtures", () => {
  it("executes 0192 idempotently and enforces strict role ACLs on all updated/new RPCs", async () => {
    const sql = readFileSync("supabase/migrations/202612270192_ux_p1_completion.sql", "utf8")
      .replace(/^\s*begin;\s*$/im, "")
      .replace(/^\s*commit;\s*$/im, "");
    await db.exec(sql);

    const authOnly = [
      "public.resolve_agent_draft(uuid,integer,text,jsonb)",
      "public.chat_related_items(uuid,uuid,text,text[],integer)",
      "public.chat_related_items(uuid,uuid,text,text[],integer,text,text,timestamptz,timestamptz)",
      "public.get_mango_care_setting()",
      "public.set_mango_care_setting(boolean)",
      "public.delete_advice_playbook_rule(uuid,text)",
    ];
    for (const fn of authOnly) {
      expect(await val("select has_function_privilege('anon', $1, 'EXECUTE') v", [fn])).toBe(false);
      expect(await val("select has_function_privilege('service_role', $1, 'EXECUTE') v", [fn])).toBe(false);
      expect(await val("select has_function_privilege('authenticated', $1, 'EXECUTE') v", [fn])).toBe(true);
    }

    const serviceOnly = [
      "public.finish_chat_request(uuid,uuid,uuid,text,text,jsonb)",
      "public.list_cross_source_candidates(integer,integer,integer,integer,integer)",
      "public.finish_cross_source_memory_batch(uuid,jsonb,jsonb,jsonb,jsonb)",
      "public.claim_review_job()",
      "public.chat_request_context(uuid,uuid,uuid)",
    ];
    for (const fn of serviceOnly) {
      expect(await val("select has_function_privilege('anon', $1, 'EXECUTE') v", [fn])).toBe(false);
      expect(await val("select has_function_privilege('authenticated', $1, 'EXECUTE') v", [fn])).toBe(false);
      expect(await val("select has_function_privilege('service_role', $1, 'EXECUTE') v", [fn])).toBe(true);
    }

    const privateNone = [
      "private.related_item_candidates(uuid,text[],text,integer)",
      "private.related_item_candidates(uuid,text[],text,integer,text,text,timestamptz,timestamptz)",
      "private.record_chat_memory_item(uuid,uuid,uuid,text,boolean)",
      "private.apply_chat_memory(private.chat_input_snapshots,text,jsonb)",
      "private.insert_cross_source_memory_candidates(uuid,jsonb,jsonb,jsonb)",
      "private.mango_care_batch(uuid,integer,integer,integer)",
    ];
    for (const fn of privateNone) {
      for (const role of ["anon", "authenticated", "service_role"]) {
        expect(await val("select has_function_privilege($1, $2, 'EXECUTE') v", [role, fn])).toBe(false);
      }
    }
  });

  it("keeps chat-memory-access.sql, chat-memory-turn.sql, chat-related-items.sql, and mango-care-quiet.sql 100% green", async () => {
    for (const fixture of [
      "src/test/chat-memory-access.sql",
      "src/test/chat-memory-turn.sql",
      "src/test/chat-related-items.sql",
      "src/test/mango-care-quiet.sql",
    ]) {
      await asAdmin();
      await db.exec("savepoint sp_fixture");
      await db.exec(readFileSync(fixture, "utf8"));
      await db.exec("rollback to savepoint sp_fixture");
      await db.exec("release savepoint sp_fixture");
    }
  });
});

describe("Fix 1: resolve_agent_draft supports confirmable 'memo' and 'todo_complete'", () => {
  it("saves memo draft into personal_items, enforces length/kind/auth guards, and is idempotent", async () => {
    const owner = await createActor();
    const peer = await createActor();
    const space = await createSpace(owner);
    await asAdmin();
    await db.query("insert into public.relationship_members(relationship_id, user_id) values ($1, $2)", [
      space,
      peer,
    ]);

    const turn = await startChat(owner, space, "帮我记一下周末买花");
    const saved = await finishChat(turn, "帮你起草了备忘", {
      draftActions: [
        { kind: "memo", title: "周末花市…", detail: "周末花市买一束向日葵放餐桌", requires_confirmation: true },
        { kind: "memo", title: "仅标题回退随记", detail: "", requires_confirmation: true },
        { kind: "memo", detail: "   ", requires_confirmation: true },
        { kind: "memo", detail: "长".repeat(501), requires_confirmation: true },
      ],
    });

    await asUser(peer);
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 0, 'memo')", [saved.assistantMessageId]),
      "FORBIDDEN",
    );

    await asUser(owner);
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 0, 'todo')", [saved.assistantMessageId]),
      "INVALID_INPUT",
    );
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 2, 'memo')", [saved.assistantMessageId]),
      "INVALID_INPUT",
    );
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 3, 'memo')", [saved.assistantMessageId]),
      "INVALID_INPUT",
    );

    const res = await val<{ state: string; id: string; existing: boolean }>(
      "select public.resolve_agent_draft($1, 0, 'memo') v",
      [saved.assistantMessageId],
    );
    expect(res.state).toBe("saved");
    expect(res.existing).toBe(false);
    expect(res.id).toBeTruthy();

    const replay = await val<{ state: string; id: string; existing: boolean }>(
      "select public.resolve_agent_draft($1, 0, 'memo') v",
      [saved.assistantMessageId],
    );
    expect(replay).toEqual({ state: "saved", id: res.id, existing: true });

    const row = await val<{ kind: string; content: string }>(
      "select jsonb_build_object('kind', kind, 'content', content) v from public.personal_items where id = $1",
      [res.id],
    );
    // Uses detail directly without duplicating the preview title
    expect(row).toEqual({ kind: "memo", content: "周末花市买一束向日葵放餐桌" });

    // Falls back to title when detail is empty
    const resTitleOnly = await val<{ state: string; id: string }>(
      "select public.resolve_agent_draft($1, 1, 'memo') v",
      [saved.assistantMessageId],
    );
    expect(
      await val<string>("select content v from public.personal_items where id = $1", [resTitleOnly.id]),
    ).toBe("仅标题回退随记");
  });

  it("completes and reopens owned todo via todo_complete, preserves context validity, and rejects foreign/memo targets", async () => {
    const owner = await createActor();
    const peer = await createActor();
    const space = await createSpace(owner);

    await asAdmin();
    const todoRow = await val<{ id: string; created_at: string }>(
      "insert into public.personal_items(owner_id, kind, content) values ($1, 'todo', '寄出体检报告') returning jsonb_build_object('id', id, 'created_at', date_trunc('second', created_at)) v",
      [owner],
    );
    const todoId = todoRow.id;
    const memoId = await val<string>(
      "insert into public.personal_items(owner_id, kind, content) values ($1, 'memo', '体检心得备忘') returning id v",
      [owner],
    );
    const peerTodoId = await val<string>(
      "insert into public.personal_items(owner_id, kind, content) values ($1, 'todo', '他人待办') returning id v",
      [peer],
    );

    const turn = await startChat(owner, space, "帮我把体检待办标记完成");
    // Read the todo inside the turn so msg gets a context_dependency on todoId
    await asUser(owner);
    await db.query(
      "select public.chat_related_items($1, $2, 'personal_items_todo', array['体检'], 5)",
      [turn.req, turn.token],
    );

    const saved = await finishChat(turn, "已准备好待办完成确认卡", {
      draftActions: [
        { kind: "todo_complete", targetId: todoId, done: true, requires_confirmation: true },
        {
          kind: "todo_complete",
          targetId: null,
          previousTitle: "寄出体检报告",
          previousCreatedAt: todoRow.created_at,
          done: false,
          requires_confirmation: true,
        },
        { kind: "todo_complete", targetId: memoId, done: true, requires_confirmation: true },
        { kind: "todo_complete", targetId: peerTodoId, done: true, requires_confirmation: true },
        { kind: "todo_complete", targetId: randomUUID(), done: true, requires_confirmation: true },
        { kind: "todo_complete", targetId: "not-a-uuid", done: true, requires_confirmation: true },
      ],
    });

    await asUser(owner);
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 2, 'todo_complete')", [saved.assistantMessageId]),
      "STALE_CONTEXT",
    );
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 3, 'todo_complete')", [saved.assistantMessageId]),
      "STALE_CONTEXT",
    );
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 4, 'todo_complete')", [saved.assistantMessageId]),
      "STALE_CONTEXT",
    );
    await expectRejects(
      () => db.query("select public.resolve_agent_draft($1, 5, 'todo_complete')", [saved.assistantMessageId]),
      "INVALID_INPUT",
    );

    // Confirm completion (done = true)
    const doneRes = await val<{ state: string; id: string }>(
      "select public.resolve_agent_draft($1, 0, 'todo_complete') v",
      [saved.assistantMessageId],
    );
    expect(doneRes).toMatchObject({ state: "saved", id: todoId });

    await asAdmin();
    expect(
      await val<boolean>("select completed_at is not null v from public.personal_items where id = $1", [todoId]),
    ).toBe(true);
    // Message remains valid so draft #1 on the same message can still reopen it!
    expect(
      await val<boolean>("select private.chat_history_valid(array[$1::uuid], $2, $3) v", [
        saved.assistantMessageId,
        owner,
        space,
      ]),
    ).toBe(true);

    // Reopen (done = false)
    await asUser(owner);
    const reopenRes = await val<{ state: string; id: string }>(
      "select public.resolve_agent_draft($1, 1, 'todo_complete') v",
      [saved.assistantMessageId],
    );
    expect(reopenRes).toMatchObject({ state: "saved", id: todoId });
    await asAdmin();
    expect(
      await val<boolean>("select completed_at is null v from public.personal_items where id = $1", [todoId]),
    ).toBe(true);
    // Peer todo untouched
    expect(
      await val<boolean>("select completed_at is null v from public.personal_items where id = $1", [peerTodoId]),
    ).toBe(true);
  });
});

describe("Fix 2: chat_related_items SQL pushdown before LIMIT 12 & 1-char CJK terms", () => {
  it("filters status & date bounds in SQL before LIMIT 12 and supports 1-char CJK keywords", async () => {
    const owner = await createActor();
    const peer = await createActor();
    const space = await createSpace(owner);

    await asAdmin();
    // 15 newer DONE todos matching '体检' and 3 older OPEN todos (1 overdue, 2 future)
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at, completed_at, due_at)
       select $1, 'todo', '年度体检复查 ' || i,
              now() - make_interval(hours => i),
              now() - make_interval(hours => i),
              current_date + 2
         from generate_series(1, 15) i`,
      [owner],
    );
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at, due_at) values
         ($1, 'todo', '旧体检预约逾期项', now() - interval '20 days', ((now() at time zone 'Asia/Shanghai')::date - 2)),
         ($1, 'todo', '旧体检待办一', now() - interval '19 days', ((now() at time zone 'Asia/Shanghai')::date + 5)),
         ($1, 'todo', '旧体检待办二', now() - interval '18 days', ((now() at time zone 'Asia/Shanghai')::date + 10)),
         ($2, 'todo', '他人体检待办', now() - interval '1 hour', ((now() at time zone 'Asia/Shanghai')::date - 3))`,
      [owner, peer],
    );
    // 1-char CJK memos + 15 newer vs 2 older for created date pushdown
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at)
       select $1, 'memo', '今天买了一袋猫粮 ' || i, now() - make_interval(hours => i)
         from generate_series(1, 15) i`,
      [owner],
    );
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at) values
         ($1, 'memo', '旧记录：带猫去打疫苗', now() - interval '25 days'),
         ($1, 'memo', '旧记录：给猫剪指甲', now() - interval '24 days'),
         ($2, 'memo', '他人的猫记录', now() - interval '24 days')`,
      [owner, peer],
    );

    const turn = await startChat(owner, space, "查一下待办和猫记录");
    await asUser(owner);

    // Backwards-compatible 5-arg call still works
    const legacy = await val<{ rows: Array<{ content: string }> }>(
      "select public.chat_related_items($1, $2, 'personal_items_todo', array['体检'], 5) v",
      [turn.req, turn.token],
    );
    expect(legacy.rows).toHaveLength(5);

    // Status pushdown BEFORE LIMIT 12: all 3 older open todos are returned despite 15 newer done todos!
    const openRows = await val<{ rows: Array<{ content: string; completed_at: string | null }> }>(
      "select public.chat_related_items($1, $2, 'personal_items_todo', array['体检'], 10, 'open') v",
      [turn.req, turn.token],
    );
    expect(openRows.rows).toHaveLength(3);
    expect(openRows.rows.every((r) => r.completed_at === null)).toBe(true);
    expect(openRows.rows.some((r) => r.content.includes("他人"))).toBe(false);

    // Overdue pushdown
    const overdueRows = await val<{ rows: Array<{ content: string }> }>(
      "select public.chat_related_items($1, $2, 'personal_items_todo', array['体检'], 10, 'overdue') v",
      [turn.req, turn.token],
    );
    expect(overdueRows.rows.map((r) => r.content)).toEqual(["旧体检预约逾期项"]);

    // 1-char CJK keyword + created date bounds pushdown BEFORE LIMIT 12!
    const oldCat = await val<{ rows: Array<{ content: string }> }>(
      `select public.chat_related_items(
         $1, $2, 'personal_items_memo', array['猫'], 10,
         'all', 'created', now() - interval '30 days', now() - interval '20 days'
       ) v`,
      [turn.req, turn.token],
    );
    expect(oldCat.rows).toHaveLength(2);
    expect(oldCat.rows.map((r) => r.content).sort()).toEqual([
      "旧记录：带猫去打疫苗",
      "旧记录：给猫剪指甲",
    ]);

    // Due date pushdown
    const dueRange = await val<{ rows: Array<{ content: string }> }>(
      `select public.chat_related_items(
         $1, $2, 'personal_items_todo', array['体检'], 10,
         'open', 'due', now() + interval '3 days', now() + interval '7 days'
       ) v`,
      [turn.req, turn.token],
    );
    expect(dueRange.rows.map((r) => r.content)).toEqual(["旧体检待办一"]);

    // 1-char ASCII still rejected; memo + status='open' rejected
    await expectRejects(
      () =>
        db.query("select public.chat_related_items($1, $2, 'personal_items', array['a'], 5)", [
          turn.req,
          turn.token,
        ]),
      "INVALID_INPUT",
    );
    await expectRejects(
      () =>
        db.query("select public.chat_related_items($1, $2, 'personal_items_memo', array['猫'], 5, 'open')", [
          turn.req,
          turn.token,
        ]),
      "INVALID_INPUT",
    );
  });
});

describe("Fix 3: Multi-op atomic private.apply_chat_memory via finish_chat_request", () => {
  it("applies up to 3 mixed ops atomically in one turn and rolls back entirely on any failure", async () => {
    const owner = await createActor();
    const space = await createSpace(owner);

    // Turn 1: array of 2 remembers (1 semantic + 1 episodic) in a single turn
    const t1 = await startChat(owner, space, "记住我对芒果过敏，另外这周在准备马拉松");
    const ctx1 = await readContext(t1);
    const gv = ctx1.chat_memory_version!;
    expect(gv).toBe(1);

    const res1 = await finishChat(t1, "都记下啦", {
      memoryAction: [
        { op: "remember", content: "我对芒果过敏", horizon: "long_term", grantVersion: gv },
        { op: "remember", content: "这周在准备马拉松训练", horizon: "recent", grantVersion: gv },
      ],
    });
    expect(res1.status).toBe("completed");

    // Both saved with distinct tiers and visible in turn 2
    const t2 = await startChat(owner, space, "把芒果过敏删掉，马拉松改成下周半马，再记住我爱喝乌龙茶");
    const ctx2 = await readContext(t2);
    expect(ctx2.confirmed_memories).toHaveLength(2);
    const mangoMem = ctx2.confirmed_memories.find((m) => m.content === "我对芒果过敏")!;
    const runMem = ctx2.confirmed_memories.find((m) => m.content === "这周在准备马拉松训练")!;
    expect(mangoMem.memory_tier).toBe("semantic");
    expect(runMem.memory_tier).toBe("episodic");

    // Validation bounds: empty array & >3 array rejected without partial commit
    await expectRejects(() => finishChat(t2, "x", { memoryAction: [] }), "INVALID_INPUT");
    await expectRejects(
      () =>
        finishChat(t2, "x", {
          memoryAction: [
            { op: "remember", content: "第一条测试", grantVersion: gv },
            { op: "remember", content: "第二条测试", grantVersion: gv },
            { op: "remember", content: "第三条测试", grantVersion: gv },
            { op: "remember", content: "第四条测试", grantVersion: gv },
          ],
        }),
      "INVALID_INPUT",
    );

    // Atomicity on failure: valid remember + stale forget rolls back BOTH!
    await expectRejects(
      () =>
        finishChat(t2, "x", {
          memoryAction: [
            { op: "remember", content: "不应该被部分写入的记忆", grantVersion: gv },
            { op: "forget", target: mangoMem.id, version: mangoMem.version + 99, grantVersion: gv },
          ],
        }),
      "STALE_CONTEXT",
    );
    await asAdmin();
    expect(
      await val<number>(
        "select count(*)::int v from private.memory_units where owner_id = $1 and content = '不应该被部分写入的记忆'",
        [owner],
      ),
    ).toBe(0);

    // 3 mixed ops atomically: forget + update + remember!
    const res2 = await finishChat(t2, "已全部更新", {
      memoryAction: [
        { op: "forget", target: mangoMem.id, version: mangoMem.version, grantVersion: gv },
        {
          op: "update",
          target: runMem.id,
          version: runMem.version,
          content: "下周准备参加半程马拉松",
          grantVersion: gv,
        },
        { op: "remember", content: "平时喜欢喝冷泡乌龙茶", grantVersion: gv },
      ],
    });
    expect(res2.status).toBe("completed");

    // Verify turn 3 sees ONLY the updated & newly remembered memories (mangoMem forgotten!)
    const t3 = await startChat(owner, space, "现在还记得什么");
    const ctx3 = await readContext(t3);
    expect(ctx3.confirmed_memories.map((m) => m.content).sort()).toEqual([
      "下周准备参加半程马拉松",
      "平时喜欢喝冷泡乌龙茶",
    ]);

    // Deleting turn 2's thread invalidates BOTH memories written in that multi-op turn
    await asAdmin();
    await db.query("delete from public.agent_threads where id = $1", [res2.threadId]);
    const t4 = await startChat(owner, space, "删掉对话后再看");
    const ctx4 = await readContext(t4);
    expect(ctx4.confirmed_memories).toEqual([]);
  });
});

describe("Fix 4: Consolidation semantic-chat read-only dedup + multi-space 72h rotation", () => {
  it("exposes up to 8 read-only semantic chat memories with 2A scope isolation and refuses conflict-linking against them", async () => {
    const owner = await createActor();
    const peer = await createActor();
    const comp = await createSpace(owner, "solo", true);
    const spaceA = await createSpace(owner, "space-A", false);
    const spaceB = await createSpace(owner, "space-B", false);

    await asUser(owner);
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory', true, null, array['personal_items','private_notes'], now() - interval '2 days')",
    );
    await asUser(peer);
    const peerComp = await createSpace(peer, "peer-solo", true);

    // Companion semantic chat memory (global read-only visible)
    const tComp = await startChat(owner, comp, "我每天早上只喝黑咖啡不加糖");
    await finishChat(tComp, "记住了", {
      memoryAction: { op: "remember", content: "每天早上只喝黑咖啡不加糖", horizon: "long_term", grantVersion: 1 },
    });

    // Space A semantic chat memory (MUST NOT leak into global memo batch or Space B!)
    const tSpaceA = await startChat(owner, spaceA, "在A空间里约定周末一起做饭");
    await finishChat(tSpaceA, "记住了", {
      memoryAction: { op: "remember", content: "在A空间约定周末一起下厨", horizon: "long_term", grantVersion: 1 },
    });

    // Peer semantic chat memory (never visible to owner)
    const tPeer = await startChat(peer, peerComp, "他人的秘密咖啡习惯");
    await finishChat(tPeer, "记住了", {
      memoryAction: { op: "remember", content: "他人的秘密咖啡习惯", horizon: "long_term", grantVersion: 1 },
    });

    // Seed 3 global memos for owner -> global batch (scope = null)
    await asAdmin();
    await db.query(
      `insert into public.personal_items(owner_id, kind, content) values
         ($1, 'memo', '早上七点起床冲了一杯黑咖啡配燕麦'),
         ($1, 'memo', '中午去楼下公园慢走二十分钟放松'),
         ($1, 'memo', '晚上睡前习惯阅读半小时纸质小说')`,
      [owner],
    );

    await asService();
    const batches = await val<
      Array<{
        user_id: string;
        memos: Array<{ id: string; content: string }>;
        existing_memories: Array<{ id: string; version: number; content: string; read_only?: boolean }>;
        existing_memory_refs: Array<{ id: string; version: number }>;
        source_refs: Array<{ table: string; id: string; revision: number }>;
        checkpoint: Record<string, unknown>;
      }>
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v");

    const batch = batches.find((b) => b.user_id === owner)!;
    expect(batch).toBeTruthy();
    expect(batch.checkpoint.scope).toBeNull();
    // Global batch sees ONLY companion semantic chat memory marked read_only=true, NOT spaceA or peer!
    expect(batch.existing_memories).toHaveLength(1);
    expect(batch.existing_memories[0]).toMatchObject({
      content: "每天早上只喝黑咖啡不加糖",
      read_only: true,
    });
    // Read-only chat memory MUST NOT enter existing_memory_refs (portrait_batch_current stays valid!)
    expect(batch.existing_memory_refs).toEqual([]);

    const chatMem = batch.existing_memories[0];
    await asAdmin();
    const peerChatId = await val<string>(
      "select id v from private.memory_units where owner_id = $1 and context_tag = 'chat' limit 1",
      [peer],
    );
    await asService();
    const coffeeMemo = batch.memos.find((m) => m.content.includes("黑咖啡"))!;
    const novelMemo = batch.memos.find((m) => m.content.includes("纸质小说"))!;

    // Pointing related_memory at peer's chat memory MUST still raise STALE_CONTEXT
    await expectRejects(
      () =>
        db.query(
          "select public.finish_cross_source_memory_batch($1, $2::jsonb, $3::jsonb, $4::jsonb, $5::jsonb)",
          [
            owner,
            JSON.stringify([
              {
                memory_type: "habit_pattern",
                content: "睡前习惯阅读半小时纸质小说放松",
                related_memory: peerChatId,
                related_memory_version: 1,
                evidence: [{ table: "personal_items", id: novelMemo.id, quote: "阅读半小时纸质小说" }],
              },
            ]),
            JSON.stringify(batch.source_refs),
            JSON.stringify(batch.existing_memory_refs),
            JSON.stringify(batch.checkpoint),
          ],
        ),
      "STALE_CONTEXT",
    );

    // Pointing related_memory at owner's read-only chat memory succeeds as plain ADD with linked_id = null!
    // And exact-text duplicate of read-only chat memory is deduplicated!
    const inserted = await val<number>(
      "select public.finish_cross_source_memory_batch($1, $2::jsonb, $3::jsonb, $4::jsonb, $5::jsonb) v",
      [
        owner,
        JSON.stringify([
          {
            memory_type: "preference",
            content: "每天早上只喝黑咖啡不加糖",
            evidence: [{ table: "personal_items", id: coffeeMemo.id, quote: "冲了一杯黑咖啡" }],
          },
          {
            memory_type: "habit_pattern",
            content: "睡前习惯阅读半小时纸质小说放松",
            related_memory: chatMem.id,
            related_memory_version: chatMem.version,
            conflict_kind: "factual_conflict",
            conflict_reason: "误指聊天记忆",
            evidence: [{ table: "personal_items", id: novelMemo.id, quote: "阅读半小时纸质小说" }],
          },
        ]),
        JSON.stringify(batch.source_refs),
        JSON.stringify(batch.existing_memory_refs),
        JSON.stringify(batch.checkpoint),
      ],
    );
    expect(inserted).toBe(1);

    await asAdmin();
    const created = await val<{
      operation: string;
      related_memory: string | null;
      conflict_kind: string | null;
    }>(
      `select jsonb_build_object('operation', operation, 'related_memory', related_memory, 'conflict_kind', conflict_kind) v
         from private.memory_units
        where owner_id = $1 and content = '睡前习惯阅读半小时纸质小说放松'`,
      [owner],
    );
    expect(created).toEqual({ operation: "ADD", related_memory: null, conflict_kind: null });

    // Space A batch sees BOTH companion & spaceA semantic chat memories (both read_only=true), while Space B sees only companion!
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content) values
         ($1, $2, 'A空间第一条长一点的情绪记录内容'),
         ($1, $2, 'A空间第二条长一点的情绪记录内容'),
         ($1, $2, 'A空间第三条长一点的情绪记录内容')`,
      [owner, spaceA],
    );
    await asService();
    const batchesA = await val<
      Array<{
        user_id: string;
        existing_memories: Array<{ content: string; read_only?: boolean }>;
        checkpoint: { scope: string | null };
      }>
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v");
    const batchA = batchesA.find((b) => b.user_id === owner)!;
    expect(batchA.checkpoint.scope).toBe(spaceA);
    const readOnlyContents = batchA.existing_memories
      .filter((m) => m.read_only)
      .map((m) => m.content)
      .sort();
    expect(readOnlyContents).toEqual(["在A空间约定周末一起下厨", "每天早上只喝黑咖啡不加糖"]);

    // Complete Space A and verify Space B sees ONLY companion semantic chat memory (NEVER Space A's!)
    const fullBatchesA = await val<
      Array<{
        user_id: string;
        source_refs: unknown[];
        existing_memory_refs: unknown[];
        checkpoint: Record<string, unknown>;
      }>
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v");
    const fullA = fullBatchesA.find((b) => b.user_id === owner)!;
    await db.query(
      "select public.finish_cross_source_memory_batch($1, '[]'::jsonb, $2::jsonb, $3::jsonb, $4::jsonb)",
      [owner, JSON.stringify(fullA.source_refs), JSON.stringify(fullA.existing_memory_refs), JSON.stringify(fullA.checkpoint)],
    );

    await asAdmin();
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content) values
         ($1, $2, 'B空间第一条长一点的情绪记录内容'),
         ($1, $2, 'B空间第二条长一点的情绪记录内容'),
         ($1, $2, 'B空间第三条长一点的情绪记录内容')`,
      [owner, spaceB],
    );
    await asService();
    const batchesB = await val<
      Array<{
        user_id: string;
        existing_memories: Array<{ content: string; read_only?: boolean }>;
        checkpoint: { scope: string | null };
      }>
    >("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v");
    const batchB = batchesB.find((b) => b.user_id === owner)!;
    expect(batchB.checkpoint.scope).toBe(spaceB);
    expect(batchB.existing_memories.filter((m) => m.read_only).map((m) => m.content)).toEqual([
      "每天早上只喝黑咖啡不加糖",
    ]);
  });

  it("rotates across multiple active spaces without 72h blocking Space B while keeping same-space 72h cooldown", async () => {
    const owner = await createActor();
    const spaceA = await createSpace(owner, "rot-A", false);
    const spaceB = await createSpace(owner, "rot-B", false);

    await asUser(owner);
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory', true, null, array['personal_items','private_notes'], now() - interval '2 days')",
    );

    await asAdmin();
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content) values
         ($1, $2, '空间A待整理情绪记录内容一二三四'),
         ($1, $2, '空间A待整理情绪记录内容五六七八'),
         ($1, $2, '空间A待整理情绪记录内容九十十一')`,
      [owner, spaceA],
    );
    await db.query(
      `update private.portrait_changes set queued_at = now() - interval '10 minutes'
        where owner_id = $1 and relationship_id = $2`,
      [owner, spaceA],
    );
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content) values
         ($1, $2, '空间B待整理情绪记录内容一二三四'),
         ($1, $2, '空间B待整理情绪记录内容五六七八'),
         ($1, $2, '空间B待整理情绪记录内容九十十一')`,
      [owner, spaceB],
    );

    type Batch = {
      user_id: string;
      source_refs: unknown[];
      existing_memory_refs: unknown[];
      checkpoint: { scope: string | null };
    };

    // Pass 1 picks Space A (older)
    await asService();
    const pass1 = (await val<Batch[]>("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")).find(
      (b) => b.user_id === owner,
    )!;
    expect(pass1.checkpoint.scope).toBe(spaceA);
    await db.query(
      "select public.finish_cross_source_memory_batch($1, '[]'::jsonb, $2::jsonb, $3::jsonb, $4::jsonb)",
      [owner, JSON.stringify(pass1.source_refs), JSON.stringify(pass1.existing_memory_refs), JSON.stringify(pass1.checkpoint)],
    );

    // Pass 2 IMMEDIATELY rotates to Space B without waiting 72h!
    const pass2 = (await val<Batch[]>("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")).find(
      (b) => b.user_id === owner,
    )!;
    expect(pass2).toBeTruthy();
    expect(pass2.checkpoint.scope).toBe(spaceB);
    await db.query(
      "select public.finish_cross_source_memory_batch($1, '[]'::jsonb, $2::jsonb, $3::jsonb, $4::jsonb)",
      [owner, JSON.stringify(pass2.source_refs), JSON.stringify(pass2.existing_memory_refs), JSON.stringify(pass2.checkpoint)],
    );

    // Adding 3 new notes to Space A right away MUST still obey Space A's 72h cooldown (zero ping-pong!)
    await asAdmin();
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content) values
         ($1, $2, '空间A新写入记录一不应该立刻触发'),
         ($1, $2, '空间A新写入记录二不应该立刻触发'),
         ($1, $2, '空间A新写入记录三不应该立刻触发')`,
      [owner, spaceA],
    );
    await asService();
    const pass3 = (await val<Batch[]>("select public.list_cross_source_candidates(72, 15, 3, 20, 6) v")).find(
      (b) => b.user_id === owner,
    );
    expect(pass3).toBeUndefined();
  });
});

describe("Fix 5: claim_review_job 28-day skipped rollover", () => {
  it("rolls back period_start up to 28 days over a skipped cycle with unreviewed entries and stops at consent/done", async () => {
    const owner = await createActor();
    await asAdmin();
    await db.exec("update public.review_runtime set ready = true");
    await asUser(owner);
    await db.query("select public.configure_review('memo', true)");

    // Anchor two biweekly Saturday 08:00 CST cutoffs: firstEnd (~15-21d ago), secondEnd = firstEnd + 14d
    await asAdmin();
    await db.query(
      `with first as (select private.next_biweekly_review_at('memo', now() - interval '29 days') t)
       update public.ai_permissions
          set next_run_at = first.t,
              processing_since = first.t - interval '14 days'
         from first
        where owner_id = $1 and scope = 'memo'`,
      [owner],
    );

    // Cycle 1: user writes only 2 valid memos (below gate of 4)
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at, updated_at)
       select owner_id, 'memo', v, next_run_at - interval '3 days', next_run_at - interval '3 days'
         from public.ai_permissions,
              unnest(array['第一周期认真记下的一条工作与生活观察备忘', '第一周期第二条稍微长一点的散步和晚餐感想']) v
        where owner_id = $1 and scope = 'memo'`,
      [owner],
    );

    await asService();
    const j1 = await val<{ id: string; token: string }>("select public.claim_review_job() v");
    expect(j1).toBeTruthy();
    const ctx1 = await val<{ records: unknown[]; gate: { eligible: boolean } }>(
      "select public.review_job_context($1, $2) v",
      [j1.id, j1.token],
    );
    expect(ctx1.records).toHaveLength(2);
    expect(ctx1.gate.eligible).toBe(false);
    // Worker skips Cycle 1
    await db.query("select public.finish_review_job($1, $2, null, 0, '{}')", [j1.id, j1.token]);

    // Cycle 2: user writes 2 more memos during the second fortnight
    await asAdmin();
    await db.query(
      `insert into public.personal_items(owner_id, kind, content, created_at, updated_at)
       select owner_id, 'memo', v, next_run_at - interval '2 days', next_run_at - interval '2 days'
         from public.ai_permissions,
              unnest(array['第二周期周末去公园慢跑五公里感觉轻松不少', '第二周期和朋友聚餐聊天聊了很多有趣的新想法']) v
        where owner_id = $1 and scope = 'memo'`,
      [owner],
    );

    await asService();
    const j2 = await val<{ id: string; token: string }>("select public.claim_review_job() v");
    expect(j2).toBeTruthy();

    // Verify j2 rolled period_start back to j1.period_start (28-day window!)
    await asAdmin();
    const rolledBack = await val<boolean>(
      `select j2.period_start = j1.period_start and j2.period_end = j1.period_end + interval '14 days' v
         from public.review_jobs j1, public.review_jobs j2
        where j1.id = $1 and j2.id = $2`,
      [j1.id, j2.id],
    );
    expect(rolledBack).toBe(true);

    // Cycle 2 now sees ALL 4 memos and reaches gate.eligible = true!
    await asService();
    const ctx2 = await val<{ records: unknown[]; gate: { eligible: boolean; valid_records: number } }>(
      "select public.review_job_context($1, $2) v",
      [j2.id, j2.token],
    );
    expect(ctx2.records).toHaveLength(4);
    expect(ctx2.gate.eligible).toBe(true);
    await db.query(
      "select public.finish_review_job($1, $2, $3::jsonb, 4, '{}')",
      [j2.id, j2.token, JSON.stringify({ title: "双周累积来信", summary: "汇总", advice: "休息" })],
    );

    // Cycle 3 after a 'done' job MUST NOT roll back!
    await asAdmin();
    await db.query(
      `update public.ai_permissions set next_run_at = now() - interval '1 hour'
        where owner_id = $1 and scope = 'memo'`,
      [owner],
    );
    await asService();
    const j3 = await val<{ id: string; token: string } | null>("select public.claim_review_job() v");
    if (j3) {
      await asAdmin();
      const contiguousAfterDone = await val<boolean>(
        `select j3.period_start = j2.period_end v
           from public.review_jobs j2, public.review_jobs j3
          where j2.id = $1 and j3.id = $2`,
        [j2.id, j3.id],
      );
      expect(contiguousAfterDone).toBe(true);
    }
  });

  it("caps skipped rollover strictly at 28 days and works for emotion scope too", async () => {
    const owner = await createActor();
    const space = await createSpace(owner, "emo-space", false);
    await asAdmin();
    await db.exec("update public.review_runtime set ready = true");
    await asUser(owner);
    await db.query("select public.configure_review('emotion', true)");

    // Set up an initial skipped emotion window that spans 21 days (> 14d), then advance 14d:
    // total span would be 35d, so rollover MUST clamp to cutoff - 28 days!
    await asAdmin();
    await db.query(
      `with first as (select private.next_biweekly_review_at('emotion', now() - interval '35 days') t)
       update public.ai_permissions
          set next_run_at = first.t + interval '14 days',
              processing_since = first.t - interval '25 days'
         from first
        where owner_id = $1 and scope = 'emotion'`,
      [owner],
    );
    await db.query(
      `insert into public.review_jobs(owner_id, scope, permission_version, period_start, period_end, status)
       select owner_id, 'emotion', version, next_run_at - interval '35 days', next_run_at - interval '14 days', 'skipped'
         from public.ai_permissions
        where owner_id = $1 and scope = 'emotion'`,
      [owner],
    );
    // Insert one emotion note inside [cutoff - 28d, prev.period_end)
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content, mood, created_at, updated_at)
       select owner_id, $2, '前一个跳过周期里的情绪低频记录样本', '平静',
              next_run_at - interval '20 days', next_run_at - interval '20 days'
         from public.ai_permissions
        where owner_id = $1 and scope = 'emotion'`,
      [owner, space],
    );

    await asService();
    const jNext = await val<{ id: string; token: string }>("select public.claim_review_job() v");
    expect(jNext).toBeTruthy();

    await asAdmin();
    const spanDays = await val<number>(
      `select extract(epoch from (period_end - period_start))::int / 86400 v
         from public.review_jobs where id = $1`,
      [jNext.id],
    );
    // Clamped strictly to 28 days (not 35 days!)
    expect(spanDays).toBe(28);
  });
});

describe("Fix 6: Explicit Mango proactive care toggle + delete_advice_playbook_rule", () => {
  it("toggles Mango proactive care cleanly without affecting source_memory or consolidation", async () => {
    const owner = await createActor();
    const comp = await createSpace(owner, "solo", true);

    await asUser(owner);
    expect(await val("select public.get_mango_care_setting() v")).toEqual({ enabled: true });
    await seedMemoryConsent(
      db,
      "select public.set_memory_consent('source_memory', true, null, array['private_notes','personal_items'], now() - interval '7 days')",
    );

    await asAdmin();
    await db.query(
      `insert into public.private_notes(owner_id, relationship_id, content, mood, created_at) values
         ($1, $2, '今天加班到很晚真的好累，压力大到有点崩溃', '疲倦', now() - interval '2 hours'),
         ($1, $2, '最近两天连续熬夜感觉整个人都透支了', '疲倦', now() - interval '3 hours'),
         ($1, $2, '希望周末能好好补个觉把状态调整回来', '平静', now() - interval '4 hours')`,
      [owner, comp],
    );

    // Enabled by default -> appears in list_mango_care_candidates
    await asService();
    const before = await val<Array<{ user_id: string; source_watermark: string; source_refs: unknown[] }>>(
      "select public.list_mango_care_candidates(72, 24, 5) v",
    );
    const ticket = before.find((c) => c.user_id === owner)!;
    expect(ticket).toBeTruthy();

    // Disable Mango proactive care -> immediately blocks listing, reading, and in-flight sending!
    await asUser(owner);
    expect(await val("select public.set_mango_care_setting(false) v")).toEqual({ enabled: false });
    expect(await val("select public.get_mango_care_setting() v")).toEqual({ enabled: false });

    await asService();
    const afterOff = await val<Array<{ user_id: string }>>("select public.list_mango_care_candidates(72, 24, 5) v");
    expect(afterOff.find((c) => c.user_id === owner)).toBeUndefined();
    expect(
      await val("select public.read_mango_care_candidate($1, $2, $3::timestamptz, $4::jsonb) v", [
        owner,
        comp,
        ticket.source_watermark,
        JSON.stringify(ticket.source_refs),
      ]),
    ).toBeNull();
    await expectRejects(
      () =>
        db.query(
          "select public.send_mango_care_card($1, 'message', '辛苦啦，歇一歇。', $2::jsonb, $3, $4::timestamptz)",
          [owner, JSON.stringify(ticket.source_refs), comp, ticket.source_watermark],
        ),
      "STALE_CONTEXT",
    );

    // Personal portrait consolidation (source_memory) remains 100% intact!
    const cons = await val<Array<{ user_id: string }>>(
      "select public.list_cross_source_candidates(72, 15, 3, 20, 6) v",
    );
    expect(cons.find((c) => c.user_id === owner)).toBeTruthy();

    // Re-enable -> immediately eligible again
    await asUser(owner);
    expect(await val("select public.set_mango_care_setting(true) v")).toEqual({ enabled: true });
    await asService();
    const afterOn = await val<Array<{ user_id: string }>>("select public.list_mango_care_candidates(72, 24, 5) v");
    expect(afterOn.find((c) => c.user_id === owner)).toBeTruthy();

    // Reject null input and active deletion_requests
    await asUser(owner);
    await expectRejects(() => db.query("select public.set_mango_care_setting(null)"), "INVALID_INPUT");
    await db.query("select public.request_account_deletion()");
    await expectRejects(() => db.query("select public.get_mango_care_setting()"), "FORBIDDEN");
    await expectRejects(() => db.query("select public.set_mango_care_setting(false)"), "FORBIDDEN");
  });

  it("delete_advice_playbook_rule deletes only caller's matching rule in an active space", async () => {
    const alice = await createActor();
    const bob = await createActor();
    const outsider = await createActor();
    const space = await createSpace(alice, "pair", false);
    await asAdmin();
    await db.query("insert into public.relationship_members(relationship_id, user_id) values ($1, $2)", [
      space,
      bob,
    ]);
    await db.query(
      `insert into private.ace_advice_playbooks(relationship_id, recipient_id, rule_id, section, content, helpful, harmful, neutral) values
         ($1, $2, 'r_alice_1', 'tone', '保持简短温和', 3, 0, 0),
         ($1, $2, 'r_alice_2', 'timing', '晚间再提醒', 2, 0, 0),
         ($1, $3, 'r_alice_1', 'tone', 'Bob 的同名规则', 4, 0, 0)`,
      [space, alice, bob],
    );

    // Outsider rejected
    await asUser(outsider);
    await expectRejects(
      () => db.query("select public.delete_advice_playbook_rule($1, 'r_alice_1')", [space]),
      "FORBIDDEN",
    );

    // Alice deletes her own 'r_alice_1'
    await asUser(alice);
    await expectRejects(
      () => db.query("select public.delete_advice_playbook_rule($1, '   ')", [space]),
      "INVALID_INPUT",
    );
    expect(
      await val("select public.delete_advice_playbook_rule($1, 'r_alice_1') v", [space]),
    ).toEqual({ deleted: true });
    // Second delete returns deleted=false
    expect(
      await val("select public.delete_advice_playbook_rule($1, 'r_alice_1') v", [space]),
    ).toEqual({ deleted: false });

    // Alice still has 'r_alice_2' and Bob's 'r_alice_1' is completely untouched!
    const aliceRules = await val<Array<{ id: string }>>(
      "select public.get_my_ace_playbook($1) v",
      [space],
    );
    expect(aliceRules.map((r) => r.id)).toEqual(["r_alice_2"]);

    await asUser(bob);
    const bobRules = await val<Array<{ id: string }>>(
      "select public.get_my_ace_playbook($1) v",
      [space],
    );
    expect(bobRules.map((r) => r.id)).toEqual(["r_alice_1"]);
  });
});

describe("Fix 7: chat_request_context exposes owner-isolated style_playbook on companion space", () => {
  it("returns up to 4 active high-utility rows for solo companion space and [] for two-person space or empty state", async () => {
    const owner = await createActor();
    const peer = await createActor();
    const comp = await createSpace(owner, "solo", true);
    const pair = await createSpace(owner, "pair", false);

    // Empty state on companion space -> []
    const tEmpty = await startChat(owner, comp, "你好猫狗");
    const ctxEmpty = await readContext(tEmpty);
    expect(ctxEmpty.is_companion).toBe(true);
    expect(ctxEmpty.style_playbook).toEqual([]);
    await finishChat(tEmpty, "你好");

    // Seed personal_style_playbooks for owner (across 4 dims + competing option + harmful option) & peer
    await asService();
    await db.query(
      "select public.upsert_personal_style_utility($1, 'verbosity', 'concise', $2::jsonb)",
      [owner, JSON.stringify({ weighted_pos: 5, weighted_neg: 0, covered: 5 })],
    );
    await db.query(
      "select public.upsert_personal_style_utility($1, 'verbosity', 'detailed', $2::jsonb)",
      [owner, JSON.stringify({ weighted_pos: 1, weighted_neg: 0, covered: 1 })],
    );
    await db.query(
      "select public.upsert_personal_style_utility($1, 'empathy_ratio', 'empathy_first', $2::jsonb)",
      [owner, JSON.stringify({ weighted_pos: 3, weighted_neg: 1, covered: 4 })],
    );
    await db.query(
      "select public.upsert_personal_style_utility($1, 'recap_tone', 'gentle_postcard', $2::jsonb)",
      [owner, JSON.stringify({ weighted_pos: 0, weighted_neg: 4, covered: 4 })], // harmful-dominant -> excluded!
    );
    await db.query(
      "select public.upsert_personal_style_utility($1, 'proactive_timing', 'evening_unwind', $2::jsonb)",
      [owner, JSON.stringify({ weighted_pos: 2, weighted_neg: 0, covered: 2 })],
    );
    await db.query(
      "select public.upsert_personal_style_utility($1, 'recap_tone', 'structured_brief', $2::jsonb)",
      [peer, JSON.stringify({ weighted_pos: 9, weighted_neg: 0, covered: 9 })], // peer -> never leaks!
    );

    // Solo companion space gets top active high-utility rows (1 per dim, excluding harmful & peer)
    const tComp = await startChat(owner, comp, "今天有点累");
    const ctxComp = await readContext(tComp);
    expect(ctxComp.is_companion).toBe(true);
    expect(ctxComp.style_playbook).toHaveLength(3);
    expect(ctxComp.style_playbook.map((r) => `${r.dimension}:${r.option_key}`)).toEqual([
      "verbosity:concise",
      "empathy_ratio:empathy_first",
      "proactive_timing:evening_unwind",
    ]);
    expect(ctxComp.style_playbook[0]).toMatchObject({
      dimension: "verbosity",
      option_key: "concise",
      helpful: 5,
      harmful: 0,
    });
    expect(ctxComp.style_playbook[0].content).toContain("精简");
    expect(ctxComp.style_playbook.some((r) => r.dimension === "recap_tone")).toBe(false);

    // Two-person space returns is_companion=false and empty style_playbook=[]
    const tPair = await startChat(owner, pair, "聊聊周末计划");
    const ctxPair = await readContext(tPair);
    expect(ctxPair.is_companion).toBe(false);
    expect(ctxPair.style_playbook).toEqual([]);
  });
});
