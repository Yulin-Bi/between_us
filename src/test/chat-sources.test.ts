import { PGlite } from "@electric-sql/pglite";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";
import { changeMemory } from "./consent-fixtures";

let db: PGlite;
const owner = crypto.randomUUID(),
  peer = crypto.randomUUID();
let rid: string;
const legacyOwner = crypto.randomUUID();
let legacySpace: string, legacyThread: string;
type Lease = { id: string; token: string };
type Saved = { assistantMessageId: string; threadId: string };
async function value<T>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

async function as(user: string) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [user]);
}
async function claim(thread: string | null = null) {
  await db.exec("reset role; delete from private.ai_usage");
  await as(owner);
  const id = crypto.randomUUID();
  const { token } = await value<{ token: string }>(
    "select public.begin_chat_request($1,$2,$3,'fixture') v",
    [id, rid, thread],
  );
  return { id, token };
}
async function read(req: Lease, name: string) {
  return value<{ content: string; title?: string; [key: string]: unknown }[]>(
    "select public.chat_read_sources($1,$2,$3,12) v",
    [req.id, req.token, name],
  );
}
async function finish(req: Lease, metadata: unknown = null) {
  await db.exec("reset role; set role service_role");
  return value<Saved>(
    "select public.finish_chat_request($1,$2,$3,'fixture','answer',$4) v",
    [owner, req.id, req.token, metadata],
  );
}

async function seedLegacyTurns() {
  await db.query("insert into auth.users(id) values($1)", [legacyOwner]);
  await as(legacyOwner);
  legacySpace = await value<string>(
    `select public.relationship_action('create','{"name":"legacy","type":"friend"}')->>'id' v`,
  );
  await db.exec("reset role");
  legacyThread = await value<string>(
    "insert into public.agent_threads(owner_id,relationship_id) values($1,$2) returning id v",
    [legacyOwner, legacySpace],
  );
  const rows = [
    ["user", "question", "read_my_memos", 1],
    ["assistant", "empty", "read_my_memos", 0],
    ["assistant", "other", "recall_my_memories", 2],
    ["assistant", "memo", "read_my_memos", 1],
    ["assistant", "note", "read_my_emotions", 1],
    ["assistant", "agreement", "read_shared_agreements", 2],
  ] as const;
  for (const [role, content, tool, count] of rows) {
    const id = await value<string>(
      `insert into public.agent_messages(thread_id,owner_id,relationship_id,role,content,metadata)
       values($1,$2,$3,$4,$5,$6) returning id v`,
      [legacyThread, legacyOwner, legacySpace, role, content, { toolCalls: [{ tool, count }] }],
    );
    if (content === "memo")
      await db.query(
        `insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,relationship_id)
         values('agent_message',$1,$2,$3) on conflict do nothing`,
        [id, legacyOwner, legacySpace],
      );
  }
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file === "202612140098_chat_sources.sql") await seedLegacyTurns();
    if (file.endsWith(".sql"))
      await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.query("insert into auth.users(id) values($1),($2)", [owner, peer]);
  await as(owner);
  rid = await value<string>(
    `select public.relationship_action('create','{"name":"synthetic","type":"friend"}')->>'id' v`,
  );
  await db.exec("reset role");
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [rid, peer],
  );
}, 60000);
afterAll(async () => {
  await db?.close();
});

async function context(req: Lease) {
  await db.exec("reset role; set role service_role");
  return value<{ history: { content: string; earlier?: boolean }[]; expanded_history: boolean }>(
    "select public.chat_request_context($1,$2,$3) v",
    [owner, req.id, req.token],
  );
}

it("keeps the selected thread but omits all previous text for a message-only turn",async()=>{
  const first=await finish(await claim());
  await as(owner);
  const id=crypto.randomUUID();
  const {token}=await value<Lease>("select public.begin_chat_request($1,$2,$3,'fixture','{}'::jsonb) v",[id,rid,first.threadId]);
  expect(await context({id,token})).toMatchObject({history:[],confirmed_memories:[]});
  expect((await finish({id,token})).threadId).toBe(first.threadId);
});

it("keeps more than five turns while retaining indirect revocation through compact edges", async () => {
  const first = await finish(await claim());
  let last = first;
  for (let i = 0; i < 11; ++i) last = await finish(await claim(first.threadId));
  const pending = await claim(first.threadId);
  expect((await context(pending)).history).toHaveLength(24);
  await db.exec("reset role");
  expect(
    await value(
      `select count(*)::int v from private.context_dependencies
       where artifact_kind='agent_message' and artifact_id=$1 and dependency_kind='artifact'`,
      [last.assistantMessageId],
    ),
  ).toBe(2);
  await db.query(
    "update private.context_artifacts set context_allowed=false where artifact_id=$1",
    [first.assistantMessageId],
  );
  await expect(finish(pending)).rejects.toThrow("STALE_CONTEXT");
  const next = await claim(first.threadId);
  const { history } = await context(next);
  expect(history.map((m) => m.content)).toEqual(Array(12).fill("fixture"));
  await finish(next);
});

it("retains corrections within the existing digest budget and rechecks the thread",async()=>{
  const req=await finish(await claim());
  await db.exec("reset role");
  const intro="原计划在西门集合。";
  const last="更正，集合改为东门。";
  const long=intro+"旧消息".repeat(150)+last;
  for (const raw of [long,long+"尾注".repeat(200),long+"更正，集合改为东门。"]) {
    const excerpt=await value<string>("select private.chat_history_excerpt($1) v",[raw]);
    expect(excerpt.length).toBeLessThanOrEqual(320);
    expect(excerpt).toContain("东门");
  }
  await db.query("insert into public.agent_messages(owner_id,relationship_id,thread_id,role,content,created_at) values($1,$2,$3,'user',$4,clock_timestamp()-interval '1 minute')",[owner,rid,req.threadId,long]);
  await db.query("insert into public.agent_messages(owner_id,relationship_id,thread_id,role,content,created_at) select $1,$2,$3,'user',repeat('聊',1800),clock_timestamp()+n*interval '1 second' from generate_series(1,40)n",[owner,rid,req.threadId]);
  const pending=await claim(req.threadId);
  const view=await context(pending);
  await finish(pending);
  expect(view.history[0]?.earlier).toBe(true);
  expect(view.history[0].content).toContain("东门");
});

it("rechecks earlier quotes and widens the window only for a review", async () => {
  const first = await finish(await claim());
  await db.exec("reset role");
  await db.query(
    `insert into public.agent_messages(owner_id,relationship_id,thread_id,role,content,created_at)
     select $1,$2,$3,'user',repeat('聊',1800),clock_timestamp()+n*interval '1 second'
     from generate_series(1,40) n`,
    [owner, rid, first.threadId],
  );
  await as(peer);
  await expect(
    value("select public.begin_chat_request($1,$2,$3,'最早') v", [
      crypto.randomUUID(), rid, first.threadId,
    ]),
  ).rejects.toThrow("FORBIDDEN");
  const pending = await claim(first.threadId);
  const view = await context(pending);
  expect(view.expanded_history).toBe(false);
  expect(view.history[1]).toMatchObject({ earlier: true, content: "answer" });
  await db.exec("reset role");
  await db.query(
    "update private.context_artifacts set context_allowed=false where artifact_id=$1",
    [first.assistantMessageId],
  );
  await expect(context(pending)).rejects.toThrow("STALE_CONTEXT");
  await expect(finish(pending)).rejects.toThrow("STALE_CONTEXT");
  await db.exec("reset role; delete from private.ai_usage");
  await as(owner);
  const id = crypto.randomUUID();
  const { token } = await value<Lease>(
    "select public.begin_chat_request($1,$2,$3,'回顾整个对话') v",
    [id, rid, first.threadId],
  );
  const review = await context({ id, token });
  expect(review.expanded_history).toBe(true);
  expect(review.history).toHaveLength(41);
  expect(review.history.some((m) => m.earlier || m.content === "answer")).toBe(false);
});

it("keeps the old transcript but excludes only untracked nonempty live reads from new context", async () => {
  await as(legacyOwner);
  expect(await value("select count(*)::int v from public.agent_messages")).toBe(6);
  const request = crypto.randomUUID();
  const { token } = await value<{ token: string }>(
    "select public.begin_chat_request($1,$2,$3,'next') v",
    [request, legacySpace, legacyThread],
  );
  await db.exec("reset role");
  const history = await value<{ content: string }[]>(
    "select public.chat_request_context($1,$2,$3)->'history' v",
    [legacyOwner, request, token],
  );
  expect(history.map((row) => row.content).sort()).toEqual(["empty", "other", "question"]);
});

it.each(["chat-search", "chat-search-lifecycle", "chat-related-items", "chat-memory-access", "chat-memory-turn"])("checks %s in a rollback-only fixture", async (fixture) => {
  await db.exec("reset role; begin");
  try {
    await db.exec(readFileSync(`src/test/${fixture}.sql`, "utf8"));
  } finally {
    await db.exec("rollback");
  }
}, 60_000);

it("narrows a leased item read before limiting and preserves canonical revocation edges", async () => {
  await db.exec("reset role; begin");
  try {
    const id = await value<string>(
      "insert into public.personal_items(owner_id,kind,content,created_at) values($1,'todo','older',now()-interval '7 days') returning id v",
      [owner],
    );
    await db.query(
      "insert into public.personal_items(owner_id,kind,content) select $1,'memo','unrelated '||i from generate_series(1,16) i",
      [owner],
    );
    const req = await claim();
    await as(peer);
    await db.exec("savepoint foreign_reader");
    await expect(read(req, "personal_items_todo")).rejects.toThrow("FORBIDDEN");
    await db.exec("rollback to foreign_reader");
    await as(owner);
    expect(await read(req, "personal_items_todo")).toEqual([
      expect.objectContaining({ content: "older", kind: "todo" }),
    ]);
    await db.exec("reset role");
    expect(
      await value(
        "select s.tool_sources v from private.chat_requests r join private.chat_input_snapshots s on s.id=r.snapshot_id where r.request_id=$1",
        [req.id],
      ),
    ).toEqual([expect.objectContaining({ table: "personal_items", id })]);
    await as(owner);
    const memos = await read(req, "personal_items_memo");
    expect(memos).toHaveLength(12);
    expect(memos.every((x) => x.content.startsWith("unrelated "))).toBe(true);
    await db.query("delete from public.personal_items where id=$1", [id]);
    await expect(finish(req)).rejects.toThrow("STALE_CONTEXT");
  } finally {
    await db.exec("rollback");
  }
});

it("only the caller can read the live tool source and a subsequent edit rejects commit", async () => {
  await as(owner);
  const id = await value<string>(
    "insert into public.personal_items(kind,content) values('memo','mine') returning id v",
  );
  await as(peer);
  await db.exec(
    "insert into public.personal_items(kind,content) values('memo','other')",
  );
  const req = await claim();
  await as(peer);
  await expect(read(req, "personal_items")).rejects.toThrow("FORBIDDEN");
  await as(owner);
  const items = await read(req, "personal_items");
  expect(items.map((i) => i.content)).toEqual(["mine"]);
  expect(items[0]).not.toHaveProperty("id");
  await db.query(
    "update public.personal_items set content='changed' where id=$1",
    [id],
  );
  await expect(read(req, "personal_items")).rejects.toThrow("STALE_CONTEXT");
  await expect(finish(req)).rejects.toThrow("STALE_CONTEXT");
});

it("155 still fences chat tool snapshots after a todo completion", async () => {
  await db.exec("reset role; begin");
  try {
    await as(owner);
    const id = await value<string>(
      "insert into public.personal_items(kind,content) values('todo','pending task') returning id v",
    );
    const req = await claim();
    await as(owner);
    expect((await read(req, "personal_items")).some((item) => item.content === "pending task")).toBe(true);
    await db.query("select public.toggle_personal_todo($1,true)", [id]);
    await expect(finish(req)).rejects.toThrow("STALE_CONTEXT");
  } finally {
    await db.exec("rollback; reset role");
  }
});

it("deleted notes invalidate answers and exclude their text from the next history", async () => {
  await as(owner);
  const id = await value<string>(
    "insert into public.private_notes(relationship_id,content) values($1,'original') returning id v",
    [rid],
  );
  const req = await claim();
  expect(await read(req, "private_notes")).toMatchObject([
    { content: "original" },
  ]);
  await read(req, "private_notes");
  const saved = await finish(req);
  await db.exec("reset role");
  expect(
    await value(
      "select count(*)::int v from private.context_dependencies where artifact_id=$1 and dependency_kind='source'",
      [saved.assistantMessageId],
    ),
  ).toBe(1);
  const pending = await claim(saved.threadId);
  await db.query("delete from public.private_notes where id=$1", [id]);
  await expect(finish(pending)).rejects.toThrow("STALE_CONTEXT");
  const next = await claim(saved.threadId);
  await db.exec("reset role");
  const history = await value<{ role: string }[]>(
    "select public.chat_request_context($1,$2,$3)->'history' v",
    [owner, next.id, next.token],
  );
  expect(history.some((row) => row.role === "assistant")).toBe(false);
});

it("persists drafts with the turn, atomically resolves each action once and tracks agreement revisions", async () => {
  const req = await claim();
  const metadata = {
    draftActions: ["todo", "invitation", "todo"].map((kind) => ({
      kind,
      title: "fixture title",
      detail: "fixture detail",
      requires_confirmation: true,
    })),
  };
  const saved = await finish(req, metadata);
  expect(await finish(req, null)).toEqual(saved);
  const resolve = (index: number, action: string, card: unknown = null) =>
    value<{ id: string; state: string; existing: boolean }>(
      "select public.resolve_agent_draft($1,$2,$3,$4) v",
      [saved.assistantMessageId, index, action, card],
    );
  await as(peer);
  await expect(resolve(0, "todo")).rejects.toThrow("FORBIDDEN");
  await as(owner);
  await expect(resolve(1, "todo")).rejects.toThrow("INVALID_INPUT");
  const todo = await resolve(0, "todo");
  expect(await resolve(0, "todo")).toEqual({ ...todo, existing: true });
  expect(
    await value(
      "select count(*)::int v from public.personal_items where kind='todo'",
    ),
  ).toBe(1);
  await expect(resolve(0, "dismiss")).rejects.toThrow("CONFLICT");
  expect((await resolve(2, "dismiss")).state).toBe("dismissed");
  await expect(resolve(2, "todo")).rejects.toThrow("CONFLICT");
  const payload = {
    relationshipId: rid,
    confirm: true,
    kind: "invitation",
    content: "invitation",
    requestId: crypto.randomUUID(),
  };
  await expect(
    resolve(1, "invitation", {
      ...payload,
      relationshipId: crypto.randomUUID(),
    }),
  ).rejects.toThrow("INVALID_INPUT");
  await expect(resolve(1, "wish_card", payload)).rejects.toThrow("INVALID_INPUT");
  await expect(resolve(1, "invitation", { ...payload, kind: "message" })).rejects.toThrow("INVALID_INPUT");
  await expect(resolve(1, "invitation", { ...payload, confirm: false })).rejects.toThrow("INVALID_INPUT");
  const card = await resolve(1, "invitation", payload);
  expect(
    (
      await resolve(1, "invitation", {
        ...payload,
        requestId: crypto.randomUUID(),
      })
    ).id,
  ).toBe(card.id);
  expect(
    await value(
      "select count(*)::int v from public.relationship_wish_cards where relationship_id=$1",
      [rid],
    ),
  ).toBe(1);
  await as(peer);
  await db.query("select public.wish_card_action('reply',$1)", [
    { cardId: card.id, decision: "accepted", expectedRevision: 1 },
  ]);
  const readReq = await claim();
  expect(await read(readReq, "lightweight_agreements")).toMatchObject([
    { title: "invitation" },
  ]);
  await db.query("select public.wish_card_action('complete',$1)", [
    { cardId: card.id, done: true },
  ]);
  await expect(finish(readReq)).rejects.toThrow("STALE_CONTEXT");
});

it("resolves confirmable todo create and optimistic-locked update drafts with due dates and drops finish_chat_todo", async () => {
  await db.exec("reset role; set role service_role");
  await expect(
    value("select public.finish_chat_todo($1,$2,$3,'fixture','x',null,'{}'::jsonb) v", [
      owner, crypto.randomUUID(), crypto.randomUUID(),
    ]),
  ).rejects.toThrow(/does not exist/);

  const valid = async (message: Saved) => {
    await db.exec("reset role");
    return value("select private.context_artifact_valid('agent_message',$1) v", [message.assistantMessageId]);
  };
  const resolve = (messageId: string, index: number, action: string) =>
    value<{ id: string; state: string; existing: boolean }>(
      "select public.resolve_agent_draft($1,$2,$3) v",
      [messageId, index, action],
    );

  // 1. Create todo confirmation card persists due_at and rejects invalid calendar dates.
  const body = "送鞋去修";
  const start = await claim();
  const savedCreate = await finish(start, {
    draftActions: [
      { kind: "todo", title: body, detail: "", dueDate: "2027-01-10", requires_confirmation: true },
      { kind: "todo", title: "坏日期", detail: "", dueDate: "2027-02-30", requires_confirmation: true },
    ],
    toolCalls: [{ tool: "draft_new_todo", kind: "todo" }],
  });
  await as(peer);
  await expect(resolve(savedCreate.assistantMessageId, 0, "todo")).rejects.toThrow("FORBIDDEN");
  await as(owner);
  await expect(resolve(savedCreate.assistantMessageId, 1, "todo")).rejects.toThrow("INVALID_INPUT");
  const created = await resolve(savedCreate.assistantMessageId, 0, "todo");
  expect(created.state).toBe("saved");
  expect(await resolve(savedCreate.assistantMessageId, 0, "todo")).toEqual({ ...created, existing: true });
  expect(await value("select due_at::text v from public.personal_items where id=$1", [created.id]))
    .toBe("2027-01-10");
  await as(peer);
  expect(await value("select count(*)::int v from public.personal_items where content=$1", [body])).toBe(0);

  // 2. Update todo confirmation card requires reading the todo on that turn, updates in place, and clears due_at.
  const edit = await claim(savedCreate.threadId);
  const items = (await read(edit, "personal_items_todo")).filter((x) => x.content === body);
  expect(items).toHaveLength(1);
  const row = items[0] as { content: string; created_at: string; due_at: string };
  const createdStamp = row.created_at.replace(/\.\d+/, "");
  const updateDraft = {
    kind: "todo_update",
    title: "送鞋到门口修理店",
    detail: "",
    dueDate: "2027-01-12",
    previousTitle: body,
    previousDueDate: row.due_at,
    previousCreatedAt: createdStamp,
    requires_confirmation: true,
  };
  const unseen = await finish(await claim(), { draftActions: [updateDraft] });
  await as(owner);
  await expect(resolve(unseen.assistantMessageId, 0, "todo_update")).rejects.toThrow("STALE_CONTEXT");

  const revised = await finish(edit, {
    draftActions: [updateDraft],
    toolCalls: [{ tool: "draft_update_todo", kind: "todo_update" }],
  });
  await as(owner);
  const updated = await resolve(revised.assistantMessageId, 0, "todo_update");
  expect(updated).toEqual({ state: "saved", id: created.id, existing: false });
  expect(await resolve(revised.assistantMessageId, 0, "todo_update")).toEqual({ ...updated, existing: true });
  expect(await valid(revised)).toBe(true);
  await as(owner);
  expect(await value("select content v from public.personal_items where id=$1", [created.id]))
    .toBe("送鞋到门口修理店");
  expect(await value("select due_at::text v from public.personal_items where id=$1", [created.id]))
    .toBe("2027-01-12");
  expect(await value("select count(*)::int v from public.personal_items where content=$1", [body])).toBe(0);

  // 3. Clearing dueDate to null works in place, and manual edit before confirm fails with STALE_CONTEXT.
  const clearReq = await claim(savedCreate.threadId);
  const latestRows = (await read(clearReq, "personal_items_todo")).filter((x) => x.content === "送鞋到门口修理店");
  const latest = latestRows[0] as { content: string; created_at: string; due_at: string };
  const clearedMsg = await finish(clearReq, {
    draftActions: [{
      kind: "todo_update",
      title: "送鞋到门口修理店",
      detail: "",
      dueDate: null,
      previousTitle: latest.content,
      previousDueDate: latest.due_at,
      previousCreatedAt: latest.created_at.replace(/\.\d+/, ""),
      requires_confirmation: true,
    }],
  });
  await as(owner);
  expect((await resolve(clearedMsg.assistantMessageId, 0, "todo_update")).id).toBe(created.id);
  expect(await value("select due_at v from public.personal_items where id=$1", [created.id])).toBeNull();

  const conflictReq = await claim();
  const freshRows = (await read(conflictReq, "personal_items_todo")).filter((x) => x.content === "送鞋到门口修理店");
  const fresh = freshRows[0] as { content: string; created_at: string; due_at: string | null };
  const conflictMsg = await finish(conflictReq, {
    draftActions: [{
      kind: "todo_update",
      title: "改坏冲突测试",
      detail: "",
      dueDate: "2027-01-20",
      previousTitle: fresh.content,
      previousDueDate: fresh.due_at,
      previousCreatedAt: fresh.created_at.replace(/\.\d+/, ""),
      requires_confirmation: true,
    }],
  });
  await as(owner);
  await db.query("update public.personal_items set content='自己在页面改过' where id=$1", [created.id]);
  await expect(resolve(conflictMsg.assistantMessageId, 0, "todo_update")).rejects.toThrow("STALE_CONTEXT");
  expect(await valid(clearedMsg)).toBe(false);
  await db.exec("reset role");
  await db.query("delete from public.personal_items where id=$1", [created.id]);
});

it("rejects revoked leases before tool reads and denies old independent metadata writes", async () => {
  const req = await claim();
  await db.query("select public.cancel_chat_request($1,$2)", [req.id, rid]);
  await expect(read(req, "personal_items")).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query("select public.update_agent_message_draft_state($1,0,'saved')", [
      req.id,
    ]),
  ).rejects.toThrow("permission denied");
  await db.exec("reset role;set role service_role");
  await expect(
    db.query("select public.save_agent_message_metadata($1,$2,'{}')", [
      owner,
      req.id,
    ]),
  ).rejects.toThrow("permission denied");
});

it("chat accepts consecutive claims even with other AI features at quota", async () => {
  await db.exec("reset role; delete from private.ai_usage");
  await db.query(
    "insert into private.ai_usage(user_id,calls,last_call) values($1,30,now())",
    [owner],
  );
  await as(owner);
  const begin = () => value<{ claimed: boolean }>(
    "select public.begin_chat_request($1,$2,null,'fixture') v",
    [crypto.randomUUID(), rid],
  );
  expect((await begin()).claimed).toBe(true);
  expect((await begin()).claimed).toBe(true);
  await expect(db.query("select public.charge_ai()")).rejects.toThrow("RATE_LIMITED");
  await db.exec("reset role");
  expect(await value("select sum(calls)::int v from private.ai_usage")).toBe(30);
});

it("fences a delayed POST only when an ID-only recovery is still missing", async () => {
  const missing = crypto.randomUUID();
  await db.exec("reset role; delete from private.ai_usage");
  await as(owner);
  const recover = (id: string) =>
    value("select public.recover_chat_request($1,$2) v", [id, rid]);
  const begin = (id: string) =>
    value("select public.begin_chat_request($1,$2,null,'fixture') v", [
      id,
      rid,
    ]);
  expect(await recover(missing)).toMatchObject({ status: "cancelled" });
  expect(await begin(missing)).toMatchObject({
    status: "cancelled",
    claimed: false,
  });
  const active = crypto.randomUUID();
  const claim = (await begin(active)) as { token: string };
  expect(await recover(active)).toMatchObject({ status: "running" });
  await finish({ id: active, token: claim.token });
  await as(owner);
  expect(await recover(active)).toMatchObject({ status: "completed" });
  await db.exec("reset role");
  expect(await value("select count(*)::int v from private.ai_usage")).toBe(0);
});

it("serializes turns per thread, replays the same claim and allows other threads", async () => {
  const a = await finish(await claim());
  const b = await finish(await claim());
  const first = await claim(a.threadId);
  const begin = (id: string, thread: string) =>
    value<{ token?: string }>(
      "select public.begin_chat_request($1,$2,$3,'fixture') v",
      [id, rid, thread],
    );
  expect(await begin(first.id, a.threadId)).toMatchObject({
    claimed: false,
    status: "running",
  });
  const conflict = crypto.randomUUID();
  expect(await begin(conflict, a.threadId)).toMatchObject({
    claimed: false,
    status: "failed",
    code: "THREAD_BUSY",
  });
  await db.exec("reset role");
  expect(await value("select count(*)::int v from private.ai_usage")).toBe(0);
  await finish(await claim(b.threadId));
  await finish(first);
  await as(owner);
  expect(await begin(conflict, a.threadId)).toMatchObject({
    claimed: false,
    code: "THREAD_BUSY",
  });
  const newer = await claim(a.threadId);
  await db.exec("reset role");
  expect(
    await value(
      "select jsonb_array_length(public.chat_request_context($1,$2,$3)->'history') v",
      [owner, newer.id, newer.token],
    ),
  ).toBe(4);
  await finish(newer);
});

it("clearing a space also fences its first turn but leaves other spaces and owners alone", async () => {
  const existing = await finish(await claim());
  const active = await claim(existing.threadId);
  const first = await claim();
  const other = await value<string>("select public.ensure_companion_space() v");
  await db.exec("reset role; delete from private.ai_usage");
  const otherId = crypto.randomUUID(),
    peerId = crypto.randomUUID();
  await as(owner);
  const otherToken = await value<string>(
    "select public.begin_chat_request($1,$2,null,'fixture')->>'token' v",
    [otherId, other],
  );
  await as(peer);
  const peerToken = await value<string>(
    "select public.begin_chat_request($1,$2,null,'fixture')->>'token' v",
    [peerId, rid],
  );
  await as(owner);
  await db.query("select public.delete_all_chat_threads($1)", [rid]);
  await expect(finish(first)).rejects.toThrow(/FORBIDDEN|STALE_CONTEXT/);
  await expect(finish(active)).rejects.toThrow(/FORBIDDEN|STALE_CONTEXT/);
  await finish({ id: otherId, token: otherToken });
  expect(
    await value(
      "select public.finish_chat_request($1,$2,$3,'fixture','answer')->>'status' v",
      [peer, peerId, peerToken],
    ),
  ).toBe("completed");
  await db.exec("reset role");
  expect(
    await value(
      "select count(*)::int v from public.agent_messages where owner_id=$1 and relationship_id=$2",
      [owner, rid],
    ),
  ).toBe(0);
});

it("only actual recall hits attach portrait dependencies to a turn and its drafts", async () => {
  await as(owner);
  await changeMemory(db, null, {
    sources: { personal_items: true, private_notes: true },
  });
  await db.exec(
    "insert into public.personal_items(kind,content) select 'memo','Synthetic evening stretching habit '||n from generate_series(1,3)n",
  );
  await db.exec("reset role");
  const batch = await value<{
    source_refs: unknown;
    existing_memory_refs: unknown;
    checkpoint: unknown;
  }>(
    "select x v from jsonb_array_elements(public.list_cross_source_candidates(72,15,3,60,6)) x where x->>'user_id'=$1",
    [owner],
  );
  await db.query(
    "select public.finish_cross_source_memory_batch($1,$2,$3,$4,$5)",
    [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern",
          content: "You like to stretch in the evening",
        },
      ]),
      JSON.stringify(batch.source_refs),
      JSON.stringify(batch.existing_memory_refs),
      JSON.stringify(batch.checkpoint),
    ],
  );
  const mid = await value<string>(
    "select id v from private.memory_units where owner_id=$1 and confirmation_state='candidate' limit 1",
    [owner],
  );
  await as(owner);
  await db.query("select public.manage_memory($1,'confirm')", [mid]);
  const draftActions = [
    { title: "walk", kind: "todo", requires_confirmation: true },
  ];
  const arithmetic = await finish(await claim(), { draftActions });
  const actual = await finish(await claim(), {
    draftActions,
    toolCalls: [{ tool: "recall_my_memories", count: 1, mode: "memory" }],
    recalledMemories: [{ id: mid, content: "private source marker" }],
  });
  await expect(
    finish(await claim(), { recalledMemories: [{ id: crypto.randomUUID() }] }),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.exec("reset role");
  const refs = (id: string) =>
    value(
      "select count(*)::int v from private.context_dependencies where artifact_id=$1 and dependency_kind='memory'",
      [id],
    );
  expect(await refs(arithmetic.assistantMessageId)).toBe(0);
  expect(await refs(actual.assistantMessageId)).toBe(1);
  expect(
    await value("select metadata v from public.agent_messages where id=$1", [actual.assistantMessageId]),
  ).toEqual({
    draftActions,
    toolCalls: [{ tool: "recall_my_memories", count: 1, mode: "memory" }],
    recalledMemories: [],
  });
  await as(owner);
  await db.query("select public.manage_memory($1,'archive')", [mid]);
  await expect(
    db.query("select public.resolve_agent_draft($1,0,'todo')", [
      actual.assistantMessageId,
    ]),
  ).rejects.toThrow("STALE_CONTEXT");
  await db.query("select public.resolve_agent_draft($1,0,'todo')", [
    arithmetic.assistantMessageId,
  ]);
  const history = async (thread: string) => {
    const q = await claim(thread);
    await db.exec("reset role");
    return value(
      "select jsonb_array_length(public.chat_request_context($1,$2,$3)->'history') v",
      [owner, q.id, q.token],
    );
  };
  expect(await history(arithmetic.threadId)).toBe(2);
  expect(await history(actual.threadId)).toBe(1);
});

it("cleans deleted graphs in bounded batches without breaking live references or recovery keys", async () => {
  const req = await claim();
  const first = await finish(req);
  const second = await finish(await claim(first.threadId));
  const external = await finish(await claim());
  await db.exec("reset role");
  // Simulate a dependency across threads through an already disabled node.
  // The invalidation must continue past that node into the other thread.
  await db.query(
    "update private.context_artifacts set context_allowed=false where artifact_id=$1",
    [second.assistantMessageId],
  );
  await db.query(
    `insert into private.context_dependencies
      (artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
      values('agent_message',$1,'artifact','agent_message',$2)`,
    [external.assistantMessageId, second.assistantMessageId],
  );
  const remove = async (id: string) => {
    await as(owner);
    expect(await value("select public.delete_chat_thread($1,$2) v", [rid, id])).toBe(true);
    await db.exec("reset role");
  };
  const ids = [first, second, external].map((turn) => turn.assistantMessageId);
  const counts = () => value(
    `select jsonb_build_array(count(*),count(*) filter(where context_allowed)) v
     from private.context_artifacts where artifact_id=any($1::uuid[])`, [ids],
  );
  await remove(first.threadId);
  expect(await counts()).toEqual([3, 0]);
  await db.exec("select public.purge_memory_batch(500)");
  expect(await counts()).toEqual([3, 0]);
  await remove(external.threadId);
  // Even an absent, disabled message is protected while a snapshot needs it.
  const snapshot = await value<string>(
    `insert into private.chat_input_snapshots
      (owner_id,relationship_id,history_ids,membership_epoch,processing_epoch)
      values($1,$2,array[$3]::uuid[],0,0) returning id v`,
    [owner, rid, external.assistantMessageId],
  );
  await db.exec("select public.purge_memory_batch(500)");
  expect(await counts()).toEqual([3, 0]);
  await db.query("update private.chat_input_snapshots set expires_at=now()-interval '8 days' where id=$1", [snapshot]);
  for (let batch = 0; batch < 8; batch++) {
    const n = await value<number>("select private.prune_deleted_chat_context(1) v");
    expect(n).toBeLessThanOrEqual(1);
    if (!n) break;
  }
  expect(await counts()).toEqual([0, 0]);
  await as(owner);
  expect(await value("select public.recover_chat_request($1,$2) v", [req.id, rid]))
    .toMatchObject({ status: "unavailable" });
  expect(await value("select public.begin_chat_request($1,$2,null,'fixture') v", [req.id, rid]))
    .toMatchObject({ status: "unavailable", claimed: false });
});

it("exposes viewer-relative my_done, partner_done and progress on lightweight_agreements without internal IDs", async () => {
  await as(owner);
  const card = await value<{ id: string }>(
    "select public.wish_card_action('send',$1) v",
    [{ relationshipId: rid, requestId: crypto.randomUUID(), kind: "invitation", content: "选窗帘", confirm: true }],
  );
  await as(peer);
  await db.query("select public.wish_card_action('reply',$1)", [
    { cardId: card.id, decision: "accepted", expectedRevision: 1 },
  ]);

  // 1. Neither party completed yet.
  await as(owner);
  const r0 = await claim();
  const rows0 = await read(r0, "lightweight_agreements");
  const cur0 = rows0.find((row) => row.title === "选窗帘");
  expect(cur0).toMatchObject({
    title: "选窗帘",
    status: "open",
    my_done: false,
    partner_done: false,
    progress: "双方均未完成",
  });
  expect(cur0).not.toHaveProperty("id");
  expect(cur0).not.toHaveProperty("sender_id");
  expect(cur0).not.toHaveProperty("recipient_id");

  // 2. Owner completes -> owner sees 本人已完成，对方未完成; peer sees 对方已完成，本人未完成.
  await db.query("select public.wish_card_action('complete',$1)", [
    { cardId: card.id, done: true },
  ]);
  const r1Owner = await claim();
  const cur1Owner = (await read(r1Owner, "lightweight_agreements")).find((row) => row.title === "选窗帘");
  expect(cur1Owner).toMatchObject({
    status: "open",
    my_done: true,
    partner_done: false,
    progress: "本人已完成，对方未完成",
  });

  await as(peer);
  const peerReq = crypto.randomUUID();
  const peerBegin = await value<{ token: string }>(
    "select public.begin_chat_request($1,$2,null,'peer check') v",
    [peerReq, rid],
  );
  const peerSearch = await value<{ rows: Array<Record<string, unknown>> }>(
    "select public.chat_search_sources($1,$2,'lightweight_agreements',$3,10) v",
    [peerReq, peerBegin.token, { status: "open" }],
  );
  const cur1Peer = peerSearch.rows.find((row) => row.title === "选窗帘");
  expect(cur1Peer).toMatchObject({
    status: "open",
    my_done: false,
    partner_done: true,
    progress: "对方已完成，本人未完成",
  });

  // 3. Peer also completes -> both see done / 双方已完成.
  await db.query("select public.wish_card_action('complete',$1)", [
    { cardId: card.id, done: true },
  ]);
  await as(owner);
  const r2Owner = await claim();
  const cur2Owner = (await read(r2Owner, "lightweight_agreements")).find((row) => row.title === "选窗帘");
  expect(cur2Owner).toMatchObject({
    status: "done",
    my_done: true,
    partner_done: true,
    progress: "双方已完成",
  });
});
