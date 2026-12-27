import { changeMemory } from "./consent-fixtures";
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
  await changeMemory(db, null, {
    sources: {
      private_notes: sources.includes("private_notes"),
      personal_items: sources.includes("personal_items"),
    },
  });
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
  await changeMemory(db, f.rid, { enabled: false });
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
  await changeMemory(db, f.rid, { enabled: true });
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

it("binds consent batches to the actor and refuses stale source edits and stale spaces atomically", async () => {
  const { a, b, rid } = await pair();
  await as(a);
  const another = await v<{ id: string }>(
    'select public.relationship_action(\'create\',\'{"name":"synthetic","type":"friend"}\') v',
  );
  const get = async () =>
    v<
      {
        version: number;
        relationship_id: string | null;
        purpose: string;
        source_tables: string[];
        enabled: boolean;
      }[]
    >("select public.list_memory_consents() v");
  const initial = await get();
  const change = (owner: string, edit: unknown[]) =>
    db.query("select public.apply_memory_consents($1,$2::jsonb)", [
      owner,
      JSON.stringify(edit),
    ]);
  const source = {
    scope: "source_memory",
    expected_version: initial.find((c) => c.purpose === "source_memory")!
      .version,
  };
  await change(a, [{ ...source, sources: { private_notes: false } }]);
  await expect(
    change(a, [{ ...source, sources: { personal_items: false } }]),
  ).rejects.toThrow("SETTINGS_CONFLICT");
  expect(
    (await get()).find((c) => c.purpose === "source_memory")!.source_tables,
  ).toEqual(["personal_items"]);
  const spaces = [rid, another.id].map((relationship_id) => ({
    scope: "space_memory",
    relationship_id,
    enabled: false,
    expected_version: initial.find(
      (c) =>
        c.purpose === "space_memory" && c.relationship_id === relationship_id,
    )!.version,
  }));
  await change(a, [spaces[1]]);
  await expect(change(a, spaces)).rejects.toThrow("SETTINGS_CONFLICT");
  expect(
    (await get()).find(
      (c) => c.purpose === "space_memory" && c.relationship_id === rid,
    )?.enabled,
  ).toBe(true);
  await as(b);
  await expect(change(a, [spaces[0]])).rejects.toThrow("ACCOUNT_CHANGED");
  await expect(
    db.query("select public.set_memory_consent('space_memory',false,$1)", [
      rid,
    ]),
  ).rejects.toThrow("permission denied");
  expect(
    (await get()).find(
      (c) => c.purpose === "space_memory" && c.relationship_id === rid,
    )?.enabled,
  ).toBe(true);
});

it("preserves omitted advice settings, rejects stale re-enables, and leaves worker timestamps intact", async () => {
  const { a, rid } = await pair();
  await as(a);
  const another = await v<{ id: string }>(
    'select public.relationship_action(\'create\',\'{"name":"synthetic","type":"friend"}\') v',
  );
  const patch = (
    relationship_id: string,
    enabled: boolean,
    expected_version: number,
  ) =>
    db.query("select public.apply_advice_settings(auth.uid(),$1)", [
      JSON.stringify([{ relationship_id, enabled, expected_version }]),
    ]);
  await patch(rid, false, 0);
  await root();
  await db.query(
    "update public.relationship_advice_settings set last_analyzed_at='2026-01-01' where owner_id=$1 and relationship_id=$2",
    [a, rid],
  );
  await as(a);
  await patch(another.id, false, 0);
  await expect(patch(rid, true, 0)).rejects.toThrow("SETTINGS_CONFLICT");
  await expect(
    db.query("select public.set_advice_settings('[]')"),
  ).rejects.toThrow("permission denied");
  expect(
    await v(
      "select count(*)::int v from public.relationship_advice_settings where not enabled",
    ),
  ).toBe(2);
  await patch(rid, true, 1);
  expect(
    await v(
      "select enabled and version=2 and last_analyzed_at='2026-01-01' v from public.relationship_advice_settings where relationship_id=$1",
      [rid],
    ),
  ).toBe(true);
});

it("retrying a committed note does not generate another note or another source event", async () => {
  const { a, b, rid } = await pair();
  const id = crypto.randomUUID();
  const create = (owner: string, noteId: string, content = "synthetic") =>
    v<{ id: string; revision: number }>(
      "select public.create_private_note($1,$2,$3,$4,'fine') v",
      [owner, noteId, rid, content],
    );
  await as(a);
  const first = await create(a, id);
  expect(await create(a, id)).toEqual(first);
  expect(first).toMatchObject({ id, revision: 1 });
  await expect(create(a, id, "changed")).rejects.toThrow("NOTE_CONFLICT");
  await expect(create(b, id)).rejects.toThrow("ACCOUNT_CHANGED");
  expect((await create(a, crypto.randomUUID())).id).not.toBe(id);
  await root();
  expect(
    await v(
      "select count(*)::int v from private.advice_source_events where source_id=$1",
      [id],
    ),
  ).toBe(1);
  await as(a);
  await db.query(
    "update public.private_notes set content='newer' where id=$1",
    [id],
  );
  await expect(create(a, id)).rejects.toThrow("NOTE_CONFLICT");
  await db.query("delete from public.private_notes where id=$1", [id]);
  await expect(create(a, id)).rejects.toThrow("SOURCE_ID_RETIRED");
});
