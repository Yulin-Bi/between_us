import { PGlite } from "@electric-sql/pglite";
import { createHash, randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, beforeEach, expect, it } from "vitest";

let db: PGlite;
let owner: string, peer: string, space: string, other: string;
type Hit = {
  id: string;
  version: number;
  content: string;
  field: string;
  origin_thread?: string;
  subject_key?: string;
};
type Turn = { args: string[]; rid: string; msg: string };
type Result = { threadId: string; assistantMessageId: string };

async function val<T>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 60_000);
afterAll(async () => {
  await db.close();
});

beforeEach(async () => {
  [owner, peer, space, other] = Array.from({ length: 4 }, () => randomUUID());
  await db.exec(`
    reset role;
    insert into auth.users(id) values('${owner}'),('${peer}');
    insert into public.relationships(id,created_by,name,type)
      values('${space}','${owner}','one','friend'),('${other}','${owner}','two','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${space}','${owner}'),('${space}','${peer}'),('${other}','${owner}');
    set role authenticated;
    set request.jwt.claim.sub='${peer}';
    select public.set_chat_memory_access('${peer}',true,1);
    set request.jwt.claim.sub='${owner}';
    select public.set_chat_memory_access('${owner}',true,1);
    reset role;
  `);
});

async function start(msg: string, uid = owner, rid = space, thread?: string): Promise<Turn> {
  const request = randomUUID();
  await db.exec(`set request.jwt.claim.sub='${uid}'; set role authenticated`);
  try {
    const token = await val<string>(
      "select public.begin_chat_request($1,$2,$3,$4,'{\"personal\":true,\"history\":true}')->>'token' v",
      [request, rid, thread ?? null, msg],
    );
    expect(token).toBeTruthy();
    return { args: [uid, request, token], rid, msg };
  } finally {
    await db.exec("reset role");
  }
}

async function service<T>(sql: string, args: unknown[]) {
  await db.exec("set role service_role");
  try {
    return await val<T>(sql, args);
  } finally {
    await db.exec("reset role");
  }
}
function read(q: Turn) {
  return service<Hit[]>("select public.chat_request_context($1,$2,$3)->'confirmed_memories' v", q.args);
}
function find(q: Turn, term: string) {
  return service<Hit[]>("select public.find_chat_memory($1,$4,$2,$3,array[$5]) v", [...q.args, q.rid, term]);
}
function finish(q: Turn, op: string, target?: Hit, subject?: unknown) {
  const memoryAction = {
    op,
    quote: q.msg,
    grantVersion: 1,
    target: target?.id,
    version: target?.version,
    subject,
  };
  return service<Result>("select public.finish_chat_request($1,$2,$3,$4,'ok',$5) v", [
    ...q.args,
    q.msg,
    { memoryAction },
  ]);
}

const name = "Lantern";
const original = "我的 Lantern 课程原本排在周末";
const corrected = "改到工作日的晚上了";
async function correction() {
  const first = await finish(await start(original), "remember");
  const next = await start(corrected);
  const [target] = await read(next);
  expect(target).toMatchObject({ field: "chat", origin_thread: first.threadId, content: original });
  expect(target.subject_key).toBeUndefined();
  const reply = await finish(next, "update", target, name);
  const key = createHash("sha256").update(`${owner}:${space}:${name.toLowerCase()}`).digest("hex");
  const [item] = await read(await start("还有印象吗"));
  expect(item).toMatchObject({
    field: "chat",
    content: corrected,
    origin_thread: reply.threadId,
    subject_key: key,
  });
  expect(JSON.stringify(item)).not.toContain(name);
  return { first, item, reply, key };
}

it("limits lookup hints to granted service snapshots and the same owner and space", async () => {
  const { item, reply } = await correction();
  expect(
    await val<boolean>(`select
    has_table_privilege('authenticated','private.chat_memory_links','SELECT')
    or has_table_privilege('service_role','private.chat_memory_links','SELECT')
    or has_function_privilege('service_role','private.with_chat_links(jsonb)','EXECUTE')
    or has_function_privilege('authenticated','public.chat_request_context(uuid,uuid,uuid)','EXECUTE') v`),
  ).toBe(false);
  expect(
    await val("select metadata v from public.agent_messages where id=$1", [reply.assistantMessageId]),
  ).toBeNull();
  // Under 0189 1A, standalone owner + same-space extend_chat_recall returns the
  // authorized chat memory while peer and other-space calls still return [].
  expect(
    await val("select public.extend_chat_recall($1,$2,null,null,jsonb_build_array($3::jsonb)) v", [
      owner,
      space,
      item,
    ]),
  ).toEqual([item]);
  expect(
    await val("select public.extend_chat_recall($1,$2,null,null,jsonb_build_array($3::jsonb)) v", [
      peer,
      space,
      item,
    ]),
  ).toEqual([]);
  expect(
    await val("select public.extend_chat_recall($1,$2,null,null,jsonb_build_array($3::jsonb)) v", [
      owner,
      other,
      item,
    ]),
  ).toEqual([]);
  for (const q of [await start("换个地点", peer), await start("换个地点", owner, other)]) {
    expect(await read(q)).toEqual([]);
    expect(await find(q, name)).toEqual([]);
    await expect(finish(q, "update", item, name)).rejects.toThrow("STALE_CONTEXT");
  }
  const q = await start("还记得吗");
  await db.exec(`set role authenticated; select public.set_chat_memory_access('${owner}',false,1); reset role`);
  await expect(read(q)).rejects.toThrow(/STALE_CONTEXT|FORBIDDEN/);
  expect(
    await val(
      "select count(*)::int v from private.chat_memory_links l join private.memory_units m on m.id=l.memory_id where m.owner_id=$1",
      [owner],
    ),
  ).toBe(0);
  await db.exec(`set role authenticated; select public.set_chat_memory_access('${owner}',true,2); reset role`);
  expect(await read(await start("撤权后重新授权"))).toEqual([]);
});

it("requires an exact prior excerpt, preserves the verified key on further updates, and drops it on forget", async () => {
  const { item, key } = await correction();
  const q = await start("下个月起固定改成周二了");
  for (const subject of ["凭空创造", "改", "", null, 123, "x".repeat(21)]) {
    await expect(finish(q, "update", item, subject)).rejects.toThrow("INVALID_INPUT");
  }
  await expect(finish(q, "remember", undefined, name)).rejects.toThrow("INVALID_INPUT");
  await expect(finish(q, "forget", item, name)).rejects.toThrow("INVALID_INPUT");
  await expect(finish(q, "update", { ...item, version: item.version + 1 }, name)).rejects.toThrow(
    "STALE_CONTEXT",
  );
  expect(await read(q)).toEqual([item]);
  await finish(q, "update", item);
  const q2 = await start("新通知说改到清晨了");
  const [updated] = await read(q2);
  expect(updated).toMatchObject({ subject_key: key, content: q.msg });
  await finish(q2, "update", updated, name);
  const q3 = await start("把这条忘掉");
  const [latest] = await read(q3);
  expect(latest).toMatchObject({ subject_key: key, content: q2.msg });
  await finish(q3, "forget", latest);
  expect(await read(await start("能查到吗"))).toEqual([]);
  expect(
    await val("select count(*)::int v from private.chat_memory_links where memory_id=$1", [latest.id]),
  ).toBe(0);
});

it.each(["delete", "rewrite", "edit memory", "purge anchor"])(
  "invalidates a link and stale requests on source change (%s)",
  async (change) => {
    const { first, item } = await correction();
    const q = await start("下次改成下午吧");
    expect(await read(q)).toEqual([item]);
    if (change === "purge anchor") {
      await db.query(
        "delete from private.memory_units where id=(select anchor_id from private.chat_memory_links where memory_id=$1)",
        [item.id],
      );
    } else if (change === "edit memory") {
      await db.query("update private.memory_units set content='手动更正',version=version+1 where id=$1", [
        item.id,
      ]);
    } else {
      const operation = change === "delete" ? "delete from" : "update";
      const changeText = change === "rewrite" ? "set content='改写了来源'" : "";
      await db.query(`${operation} public.agent_messages ${changeText} where thread_id=$1 and role='user'`, [
        first.threadId,
      ]);
    }
    await expect(finish(q, "update", item)).rejects.toThrow("STALE_CONTEXT");
    const [after] = await read(await start("让我再想想"));
    expect(after.id).toBe(item.id);
    expect(after.version).toBeGreaterThan(item.version);
    expect(after.subject_key).toBeUndefined();
  },
);

it("finds an older correction by its exact scoped subject and attaches it to the lease", async () => {
  const { item } = await correction();
  for (let i = 0; i < 33; i++) await finish(await start(`练习项目${i}`), "remember");
  const q = await start("这个课程后来怎么安排的");
  expect(await read(q)).toHaveLength(32);
  expect(await find(q, name.slice(1))).toEqual([]);
  expect(await find(q, name.toUpperCase())).toEqual([item]);
  expect(await read(q)).toHaveLength(33);
  expect(await find(q, name)).toEqual([]);
  await finish(q, "forget", item);
  expect(await find(await start("还有印象吗"), name)).toEqual([]);
}, 30_000);

it("ties each quote to its source thread without transferring a key onto a duplicate", async () => {
  const { item, reply } = await correction();
  const q = await start("在二楼的阅览室集合", owner, space, reply.threadId);
  await finish(q, "remember");
  const both = await read(await start("要带什么"));
  expect(both).toHaveLength(2);
  expect(both.every((row) => row.origin_thread === reply.threadId)).toBe(true);
  await finish(await start(q.msg), "update", item);
  const [remaining] = await read(await start("在哪里集合"));
  expect(remaining.content).toBe(q.msg);
  expect(remaining.subject_key).toBeUndefined();
});

it("replaces an association only when the new subject is grounded in the current quote", async () => {
  const { item, first } = await correction();
  const q = await start("现在集中在早晨了");
  await finish(q, "update", item, "工作日");
  await db.query("delete from public.agent_messages where thread_id=$1 and role='user'", [first.threadId]);
  const [latest] = await read(await start("什么时候"));
  expect(latest.subject_key).toBe(createHash("sha256").update(`${owner}:${space}:工作日`).digest("hex"));
});
