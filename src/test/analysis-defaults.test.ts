import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";
let db: PGlite;
const legacy = crypto.randomUUID(),
  optedOut = crypto.randomUUID(),
  existingSpace = crypto.randomUUID();
async function root() {
  await db.exec("reset role");
}
async function as(uid: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [uid]);
}
async function v<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}
async function user() {
  await root();
  const id = crypto.randomUUID();
  await db.query("insert into auth.users(id) values($1)", [id]);
  return id;
}
async function pair() {
  const a = await user(),
    b = await user(),
    rid = crypto.randomUUID();
  await db.query(
    "insert into public.relationships(id,created_by,name,type) values($1,$2,'synthetic','friend')",
    [rid, a],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2),($1,$3)",
    [rid, a, b],
  );
  return { a, b, rid };
}
async function sourceSetting(uid: string, sources: string[]) {
  await as(uid);
  await v(
    "select public.set_memory_consent('source_memory',true,null,$1::text[]) v",
    [sources],
  );
  await root();
}
async function sourceStarts(uid: string) {
  await root();
  return v<Record<string, string>>(
    "select source_since v from private.memory_consents where owner_id=$1 and purpose='source_memory'",
    [uid],
  );
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    "create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;",
  );
  await db.query("insert into auth.users(id) values($1),($2)", [
    legacy,
    optedOut,
  ]);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file === "202610290051_analysis_defaults.sql") {
      await db.query(
        "insert into private.memory_consents(owner_id,purpose,enabled,source_tables) values($1,'profile_memory',false,array['profile_entries']),($1,'source_memory',false,array['personal_items','private_notes'])",
        [optedOut],
      );
      await db.query(
        "insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled) values($1,'memo',false,false),($1,'emotion',false,false)",
        [optedOut],
      );
      await db.query(
        "insert into public.relationships(id,created_by,name,type) values($1,$2,'legacy','friend')",
        [existingSpace, legacy],
      );
      await db.query(
        "insert into public.relationship_members(relationship_id,user_id) values($1,$2),($1,$3)",
        [existingSpace, legacy, optedOut],
      );
      await db.query(
        "insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables) values($1,$2,'space_memory',false,array['relationship_wish_cards'])",
        [optedOut, existingSpace],
      );
    }
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("new accounts receive actual enabled preference/source/review settings with fixed schedules", async () => {
  const id = await user();
  await as(id);
  expect(
    await v<{ analysis_enabled: boolean }>(
      "select public.get_personal_memory() v",
    ),
  ).toMatchObject({ analysis_enabled: true });
  const consents = await v<
    { purpose: string; enabled: boolean; source_tables: string[] }[]
  >("select public.list_memory_consents() v");
  expect(consents.find((c) => c.purpose === "source_memory")).toMatchObject({
    enabled: true,
    source_tables: ["personal_items", "private_notes"],
  });
  await root();
  const rows = (
    await db.query<{
      scope: string;
      auto_enabled: boolean;
      enabled: boolean;
      cadence_days: number;
      offset: number;
      isodow: string;
      hour: string;
    }>(
      "select scope,enabled,auto_enabled,cadence_days,(next_run_at at time zone 'Asia/Shanghai')::date-(now() at time zone 'Asia/Shanghai')::date as offset,extract(isodow from next_run_at at time zone 'Asia/Shanghai')::int::text as isodow,extract(hour from next_run_at at time zone 'Asia/Shanghai') as hour from public.ai_permissions where owner_id=$1 order by scope",
      [id],
    )
  ).rows;
  expect(rows).toHaveLength(2);
  expect(rows[0]).toMatchObject({
    scope: "emotion",
    enabled: true,
    auto_enabled: true,
    cadence_days: 14,
    isodow: "7",
    hour: "8",
  });
  expect(rows[1]).toMatchObject({
    scope: "memo",
    enabled: true,
    auto_enabled: true,
    cadence_days: 14,
    isodow: "6",
    hour: "8",
  });
  expect(rows[1].offset).toBeGreaterThanOrEqual(8);
  expect(rows[1].offset).toBeLessThanOrEqual(14);
  expect(rows[0].offset).toBe(rows[1].offset + 1);
  expect(await v("select ready v from public.review_runtime")).toBe(false);
});
it("migration fills missing settings but preserves existing opt-outs and their versions", async () => {
  await root();
  expect(
    await v(
      "select bool_and(enabled) v from private.memory_consents where owner_id=$1",
      [legacy],
    ),
  ).toBe(true);
  expect(
    await v(
      "select bool_and(not enabled) v from private.memory_consents where owner_id=$1",
      [optedOut],
    ),
  ).toBe(true);
  expect(
    await v(
      "select bool_and(version=1 and not is_default) v from private.memory_consents where owner_id=$1",
      [optedOut],
    ),
  ).toBe(true);
  expect(
    await v(
      "select bool_and(not auto_enabled and not enabled) v from public.ai_permissions where owner_id=$1",
      [optedOut],
    ),
  ).toBe(true);
});
it("default source enrolment rejects records from before enablement", async () => {
  const id = await user();
  const old = await v<string>(
    "insert into public.personal_items(owner_id,kind,content,created_at,updated_at) values($1,'memo','older synthetic',now()-interval '1 day',now()-interval '1 day') returning id v",
    [id],
  );
  const fresh = await v<string>(
    "insert into public.personal_items(owner_id,kind,content,created_at) values($1,'memo','new synthetic',clock_timestamp()) returning id v",
    [id],
  );
  expect(
    await v(
      "select private.memory_source_authorization('personal_items',$1) v",
      [old],
    ),
  ).toBeNull();
  expect(
    await v(
      "select private.memory_source_authorization('personal_items',$1) v",
      [fresh],
    ),
  ).not.toBeNull();
});
it("re-enabling one source starts now and preserves the other source's start", async () => {
  const f = await pair(),
    initial = await sourceStarts(f.a);
  await sourceSetting(f.a, ["personal_items"]);
  const older = await v<string>(
    "insert into public.private_notes(owner_id,relationship_id,content,created_at) values($1,$2,'before reenable',clock_timestamp()) returning id v",
    [f.a, f.rid],
  );
  await sourceSetting(f.a, ["personal_items", "private_notes"]);
  const next = await sourceStarts(f.a);
  expect(next.personal_items).toBe(initial.personal_items);
  expect(Date.parse(next.private_notes)).toBeGreaterThan(
    Date.parse(initial.private_notes),
  );
  expect(
    await v(
      "select private.memory_source_authorization('private_notes',$1) v",
      [older],
    ),
  ).toBeNull();
  const fresh = await v<string>(
    "insert into public.private_notes(owner_id,relationship_id,content,created_at) values($1,$2,'after reenable',clock_timestamp()) returning id v",
    [f.a, f.rid],
  );
  expect(
    await v(
      "select private.memory_source_authorization('private_notes',$1) v",
      [fresh],
    ),
  ).not.toBeNull();
});
it("new paired spaces have both current default grants", async () => {
  const f = await pair();
  expect(
    await v(
      "select count(*)::int v from private.memory_consents c join private.membership_epochs e using(relationship_id) where c.relationship_id=$1 and purpose='space_memory' and enabled and is_default and membership_epoch=e.epoch",
      [f.rid],
    ),
  ).toBe(2);
});
it("a changed default membership starts fresh and cannot reuse old shared sources", async () => {
  const f = await pair();
  const card = await v<string>(
    "insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at) values(gen_random_uuid(),$1,$2,$3,'synthetic shared',clock_timestamp()) returning id v",
    [f.rid, f.a, f.b],
  );
  expect(
    await v(
      "select private.memory_source_authorization('relationship_wish_cards',$1) v",
      [card],
    ),
  ).not.toBeNull();
  await db.query(
    "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
    [f.rid, f.b],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [f.rid, f.b],
  );
  expect(
    await v(
      "select private.memory_source_authorization('relationship_wish_cards',$1) v",
      [card],
    ),
  ).toBeNull();
});
it("explicitly disabled space memory is never re-enabled by membership defaults", async () => {
  const f = await pair();
  await as(f.a);
  await v(
    "select public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards']) v",
    [f.rid],
  );
  await root();
  await db.query(
    "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
    [f.rid, f.b],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [f.rid, f.b],
  );
  expect(
    await v(
      "select enabled v from private.memory_consents where owner_id=$1 and relationship_id=$2",
      [f.a, f.rid],
    ),
  ).toBe(false);
});
it("explicit shared grants remain stale on a membership change until owner renewal", async () => {
  const f = await pair();
  await as(f.a);
  await v(
    "select public.set_memory_consent('space_memory',true,$1,array['relationship_wish_cards']) v",
    [f.rid],
  );
  await root();
  await db.query(
    "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
    [f.rid, f.b],
  );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [f.rid, f.b],
  );
  await as(f.a);
  const rows = await v<
    { relationship_id: string; effective_enabled: boolean }[]
  >("select public.list_memory_consents() v");
  expect(rows.find((r) => r.relationship_id === f.rid)?.effective_enabled).toBe(
    false,
  );
});
it("review defaults stay idle before scheduler readiness and the first window excludes old records", async () => {
  const id = await user();
  await db.exec(
    "update public.review_jobs set status='cancelled' where status in ('pending','running');update public.review_runtime set ready=false",
  );
  await db.query(
    "insert into public.personal_items(owner_id,kind,content,created_at,updated_at) values($1,'memo','before enable',now()-interval '1 day',now()-interval '1 day'),($1,'memo','after enable',clock_timestamp(),clock_timestamp())",
    [id],
  );
  const jid = await v<string>(
    "insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end) select $1,'memo',version,clock_timestamp()-interval '1 day',clock_timestamp() from public.ai_permissions where owner_id=$1 and scope='memo' returning id v",
    [id],
  );
  expect(await v("select public.claim_review_job() v")).toBeNull();
  await as(id);
  await expect(
    v("select public.configure_review('memo',true) v"),
  ).rejects.toThrow("SCHEDULER_UNAVAILABLE");
  await root();
  await db.exec("update public.review_runtime set ready=true");
  const claim = await v<{ id: string; token: string }>(
    "select public.claim_review_job() v",
  );
  expect(claim.id).toBe(jid);
  const ctx = await v<{ records: { content: string }[] }>(
    "select public.review_job_context($1,$2) v",
    [jid, claim.token],
  );
  expect(ctx.records.map((r) => r.content)).toEqual(["after enable"]);
});
it("a default review can be disabled and explicit re-enable starts a new period", async () => {
  const id = await user();
  await db.exec("update public.review_runtime set ready=true");
  await as(id);
  await v("select public.configure_review('memo',false) v");
  await root();
  const before = await v<Date>("select clock_timestamp() v");
  await as(id);
  await v("select public.configure_review('memo',true) v");
  await root();
  const since = await v<Date>(
    "select processing_since v from public.ai_permissions where owner_id=$1 and scope='memo'",
    [id],
  );
  expect(new Date(since).getTime()).toBeGreaterThanOrEqual(
    new Date(before).getTime(),
  );
});
it("default initializers are private and cannot be used to overwrite another owner", async () => {
  const id = await user();
  await as(id);
  await expect(
    v("select private.seed_analysis_defaults($1) v", [optedOut]),
  ).rejects.toThrow();
  await expect(
    v("select private.seed_space_analysis_defaults($1) v", [existingSpace]),
  ).rejects.toThrow();
});
