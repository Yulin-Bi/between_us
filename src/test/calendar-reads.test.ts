import { PGlite } from "@electric-sql/pglite";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";
import type { CalendarEvent } from "../features/reviews/service";

const db = new PGlite();
const [owner, peer, outsider, pair] = Array.from({ length: 4 }, () => crypto.randomUUID());
const migration = "202612150129_calendar_reads.sql";
const sql = (file: string) => readFileSync("supabase/migrations/" + file, "utf8");

async function actor(id: string) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id]);
}
async function rows<T>(from: string, params: unknown[]) {
  return (await db.query<{ data: T[] }>(
    "select coalesce(json_agg(t),'[]') as data from public." + from + " t",
    params,
  )).rows[0].data;
}
const month = () => rows<{ day: string; total: number; kinds: string[] }>(
  "life_calendar_month($1)", ["2028-02-01"],
);
const day = (date: string, after: Pick<CalendarEvent, "kind" | "id"> | null = null, limit = 21) =>
  rows<CalendarEvent>("life_calendar_day($1,$2,$3)", [date, after && JSON.stringify(after), limit]);
const active = (source: string, space?: string, filter?: string) =>
  rows<string>("calendar_active_days($1,$2,$3,$4)",
    [source, "2028-02-01", space ?? null, filter ?? null]);

beforeAll(async () => {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file > migration) break;
    await db.exec(sql(file));
  }
  await db.exec(sql(migration));
  await db.exec(`
    set plan_cache_mode = force_generic_plan;
    set timezone = 'America/Los_Angeles';
    insert into auth.users(id) values ('${owner}'), ('${peer}'), ('${outsider}');
    insert into public.relationships(id,created_by,name,type) values ('${pair}','${owner}','pair','friend');
    insert into public.relationship_members(relationship_id,user_id) values ('${pair}','${owner}'), ('${pair}','${peer}');
  `);
}, 60_000);
beforeEach(async () => { await db.exec("begin"); });
afterEach(async () => { await db.exec("rollback"); });
afterAll(async () => { await db.close(); });

it("exposes only read-only invoker RPCs to authenticated users", async () => {
  const functions = (await db.query(`
    select prosecdef, provolatile, has_function_privilege('anon',oid,'execute') as anon,
      has_function_privilege('authenticated',oid,'execute') as member,
      has_function_privilege('service_role',oid,'execute') as worker
    from pg_proc where pronamespace = 'public'::regnamespace
      and proname in ('calendar_active_days','life_calendar_month','life_calendar_day')
  `)).rows;
  expect(functions).toHaveLength(3);
  for (const row of functions) expect(row).toEqual({
    prosecdef: false, provolatile: "s", anon: false, member: true, worker: false,
  });
});

it("keeps Beijing boundaries and distinguishes the todo filter from the due-first agenda", async () => {
  await db.exec(`
    insert into public.personal_items(owner_id,kind,content,created_at,due_at) values
      ('${owner}','memo','before','2028-01-31 15:59:59.999999+00',null),
      ('${owner}','memo','start','2028-01-31 16:00+00',null),
      ('${owner}','memo','last','2028-02-29 15:59:59.999999+00',null),
      ('${owner}','memo','after','2028-02-29 16:00+00',null),
      ('${owner}','todo','from January','2028-01-30 10:00+08','2028-02-01'),
      ('${owner}','todo','to March','2028-02-03 10:00+08','2028-03-01'),
      ('${owner}','todo','undated','2028-02-05 10:00+08',null),
      ('${owner}','todo','both','2028-02-05 12:00+08','2028-02-06'),
      ('${peer}','memo','other owner','2028-02-07 10:00+08',null);
  `);
  await actor(owner);
  expect(await month()).toEqual([
    { day: "2028-02-01", total: 2, kinds: ["memo", "todo"] },
    { day: "2028-02-05", total: 1, kinds: ["todo"] },
    { day: "2028-02-06", total: 1, kinds: ["todo"] },
    { day: "2028-02-29", total: 1, kinds: ["memo"] },
  ]);
  expect((await day("2028-02-01")).map((r) => r.title)).toEqual(["from January", "start"]);
  expect(await day("2028-02-03")).toEqual([]);
  expect(await active("todo")).toEqual(["2028-02-01", "2028-02-03", "2028-02-05", "2028-02-06"]);
  expect(await active("memo")).toEqual(["2028-02-01", "2028-02-29"]);
  await actor(peer);
  expect(await month()).toEqual([{ day: "2028-02-07", total: 1, kinds: ["memo"] }]);
  expect(await day("2028-02-01")).toEqual([]);
  await actor(outsider);
  expect(await month()).toEqual([]);
});

it("sends only markers and one selected day for 300 synthetic 80-character records", async () => {
  await db.exec(`
    insert into public.personal_items(owner_id,kind,content,created_at)
      select '${owner}', 'memo', repeat('记',80), '2028-02-01 00:00+08'::timestamptz
        + (i % 29) * interval '1 day' from generate_series(0,149) i;
    insert into public.private_notes(owner_id,relationship_id,content,created_at)
      select '${owner}', '${pair}', repeat('情',80), '2028-02-01 00:00+08'::timestamptz
        + (i % 29) * interval '1 day' from generate_series(0,149) i;
  `);
  await actor(owner);
  const markers = await month();
  const first = await day("2028-02-01");
  expect(markers).toHaveLength(29);
  expect(markers.reduce((sum, row) => sum + row.total, 0)).toBe(300);
  expect(markers[0]).toEqual({ day: "2028-02-01", total: 12, kinds: ["emotion", "memo"] });
  expect(first).toHaveLength(12);
  const bytes = Buffer.byteLength(JSON.stringify(markers)) + Buffer.byteLength(JSON.stringify(first));
  expect(bytes).toBeLessThan(25_000);
}, 20_000);

it("applies keyset pagination to the merged day, including more than 500 equal timestamps", async () => {
  await db.exec(`
    insert into public.personal_items(owner_id,kind,content,created_at)
      values ('${owner}','todo','one','2028-02-01 10:00+08'), ('${owner}','memo','two','2028-02-01 10:00+08');
    insert into public.private_notes(owner_id,relationship_id,content,created_at)
      select '${owner}', '${pair}', 'note '||i, '2028-02-01 10:00+08' from generate_series(1,519) i;
    insert into public.private_notes(owner_id,relationship_id,content,created_at)
      values ('${owner}','${pair}','other day','2028-02-29 20:00+08');
  `);
  await actor(owner);
  expect(await active("notes", pair)).toEqual(["2028-02-01", "2028-02-29"]);
  expect((await month())[0].total).toBe(521);
  const all: CalendarEvent[] = [];
  for (let page = 0; page < 27; page++) {
    const last = all.at(-1);
    const chunk = await day("2028-02-01", last && { id: last.id, kind: last.kind }, 999);
    expect(chunk).toHaveLength(page === 26 ? 1 : 21);
    all.push(...chunk.slice(0, 20));
  }
  expect(all.slice(0, 2).map((event) => event.kind)).toEqual(["todo", "memo"]);
  expect(new Set(all.map((event) => event.title)).size).toBe(521);
  expect(all.some((event) => event.title === "other day")).toBe(false);
}, 30_000);

it("checks sender/recipient, advice acceptance, review grants and membership on every read", async () => {
  await db.exec(`
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at)
      select gen_random_uuid(),'${pair}','${owner}','${peer}','same day','2028-02-10 10:00+08'
      from generate_series(1,501);
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at)
      values (gen_random_uuid(),'${pair}','${peer}','${owner}','later','2028-02-10 16:00+00');
    insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,advice,accepted,created_at)
      values ('${pair}','${peer}','${owner}','yes',true,'2028-02-10 16:00+00'),
             ('${pair}','${peer}','${owner}','no',false,'2028-02-09 16:00+00');
    insert into public.private_notes(owner_id,relationship_id,content,created_at)
      values ('${owner}','${pair}','private','2028-02-11 00:00+08');
    update public.ai_permissions set enabled=true where owner_id='${owner}';
    insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status)
      select owner_id,scope,version,now()-interval '1 day',now(),'done'
      from public.ai_permissions where owner_id='${owner}';
    insert into public.personal_reviews(job_id,owner_id,scope,title,summary,advice,source_count,
      relationship_ids,period_start,period_end,created_at)
      select id,owner_id,scope,scope,'hidden summary','detail',1,
        case when scope='emotion' then array['${pair}'::uuid] else '{}'::uuid[] end,
        period_start,period_end,'2028-02-11 00:00+08'
      from public.review_jobs where owner_id='${owner}';
  `);
  await actor(owner);
  expect(await active("cards", pair, "all")).toEqual(["2028-02-10", "2028-02-11"]);
  expect(await active("cards", pair, "sent")).toEqual(["2028-02-10"]);
  expect(await active("cards", pair, "received")).toEqual(["2028-02-11"]);
  expect(await active("advice")).toEqual(["2028-02-11"]);
  expect((await month())[0]).toEqual({
    day: "2028-02-11", total: 3, kinds: ["emotion", "emotion-review", "memo-review"],
  });
  const entries = await day("2028-02-11");
  expect(entries.map((r) => r.detail)).toEqual(["detail", "detail", null]);
  expect(JSON.stringify(entries)).not.toContain("hidden summary");
  await actor(peer);
  expect(await active("cards", pair, "sent")).toEqual(["2028-02-11"]);
  expect(await active("advice")).toEqual([]);
  expect(await active("notes", pair)).toEqual([]);
  expect(await month()).toEqual([]);
  await actor(outsider);
  expect(await active("cards", pair, "all")).toEqual([]);
  await db.exec(`reset role;
    update public.ai_permissions set enabled=false where owner_id='${owner}' and scope='memo';`);
  await actor(owner);
  expect((await day("2028-02-11")).map((r) => r.kind)).toEqual(["emotion-review", "emotion"]);
  await db.exec(`reset role;
    delete from public.relationship_members where relationship_id='${pair}' and user_id='${owner}';`);
  await actor(owner);
  expect(await active("cards", pair, "all")).toEqual([]);
  expect(await active("notes", pair)).toEqual([]);
  expect(await month()).toEqual([]);
  expect(await day("2028-02-11")).toEqual([]);
}, 20_000);
