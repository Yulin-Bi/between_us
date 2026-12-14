import { PGlite } from "@electric-sql/pglite";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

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
  return value<{ content: string }[]>(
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
  await read(req, "personal_items");
  await expect(finish(req)).rejects.toThrow("STALE_CONTEXT");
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
    draftActions: ["todo", "wish_card", "todo"].map((kind) => ({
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
    resolve(1, "wish_card", {
      ...payload,
      relationshipId: crypto.randomUUID(),
    }),
  ).rejects.toThrow("INVALID_INPUT");
  const card = await resolve(1, "wish_card", payload);
  expect(
    (
      await resolve(1, "wish_card", {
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
    { cardId: card.id, decision: "accepted" },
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
