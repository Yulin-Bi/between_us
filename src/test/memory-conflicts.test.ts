import { changeMemory, seedMemoryConsent } from "./consent-fixtures";
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, beforeEach, afterEach, expect, it } from "vitest";

let db: PGlite;
const uuid = () => crypto.randomUUID();
const admin = () => db.exec("reset role");
async function asUser(id: string) {
  await db.exec("reset role;set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id]);
}
async function v<T = unknown>(query: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(query, args)).rows[0].v;
}
async function newOwner() {
  const owner = uuid();
  await admin();
  await db.query("insert into auth.users(id) values ($1)", [owner]);
  await asUser(owner);
  return owner;
}
async function space() {
  return (
    await v<{ id: string }>(
      `select public.relationship_action('create','{"name":"synthetic","type":"friend"}') v`,
    )
  ).id;
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;
 create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
 create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
 grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
  for (const f of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + f, "utf8"));
  }
}, 60000);
beforeEach(async () => {
  await db.exec("begin");
});
afterEach(async () => {
  await db.exec("rollback");
});
afterAll(async () => {
  await db.close();
});
type Batch = {
  user_id: string;
  source_refs: unknown[];
  existing_memory_refs: { id: string; version: number }[];
  checkpoint: unknown;
};
async function batches() {
  await admin();
  return v<Batch[]>(
    "select public.list_cross_source_candidates(72,15,3,60,6) v",
  );
}
const finish = (b: Batch, rows: unknown[]) =>
  v<number>(
    "select public.finish_cross_source_memory_batch($1,$2,$3,$4,$5) v",
    [
      b.user_id,
      JSON.stringify(rows),
      JSON.stringify(b.source_refs),
      JSON.stringify(b.existing_memory_refs),
      JSON.stringify(b.checkpoint),
    ],
  );
const check = (b: Batch, defer = false) =>
  v<boolean>("select public.check_consolidation_batch($1,$2,$3,$4,$5) v", [
    b.user_id,
    JSON.stringify(b.source_refs),
    JSON.stringify(b.existing_memory_refs),
    JSON.stringify(b.checkpoint),
    defer,
  ]);

const original = "你习惯在周末的下午和朋友一起外出散步";
const changed = "你不再习惯在周末的下午和朋友一起外出散步";
const manage = (id: string, action: string) =>
  db.query("select public.manage_memory($1,$2)", [id, action]);

async function fixture() {
  const owner = await newOwner();
  const rid = await space();
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory',true,null,array['personal_items','private_notes'],now()-interval '1 hour')",
  );
  async function sources(text: string) {
    await asUser(owner);
    await db.query(
      "insert into public.personal_items(kind,content) values('memo','近期周末的计划发生一些变化，我把自己习惯的散步时间重新记了下来。')",
    );
    await db.query(
      "insert into public.personal_items(kind,content) values('memo',$1)",
      [text],
    );
    const id = await v<string>(
      "insert into public.private_notes(relationship_id,content) values($1,$2) returning id v",
      [rid, text],
    );
    await admin();
    await db.query(
      "update private.user_worker_state set last_memory_consolidated_at=now()-interval '4 days' where user_id=$1",
      [owner],
    );
    const batch = (await batches()).find((b) => b.user_id === owner)!;
    return { id, batch };
  }
  const prior = await sources(original);
  expect(
    await finish(prior.batch, [
      {
        content: original,
        memory_type: "preference",
        evidence: [{ table: "private_notes", id: prior.id, quote: original }],
      },
    ]),
  ).toBe(1);
  const previous = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and content=$2",
    [owner, original],
  );
  await asUser(owner);
  await manage(previous, "confirm");
  const { id, batch } = await sources(changed);
  expect(batch.existing_memory_refs).toEqual([{ id: previous, version: 2 }]);
  const candidate = {
    content: changed,
    memory_type: "preference",
    related_memory: previous,
    related_memory_version: 2,
    evidence: [{ table: "private_notes", id, quote: "不再习惯" }],
  };
  return { owner, previous, id, batch, candidate, prior };
}

async function replacement() {
  const f = await fixture();
  expect(await finish(f.batch, [f.candidate])).toBe(1);
  const fresh = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and content=$2",
    [f.owner, changed],
  );
  await asUser(f.owner);
  expect(
    await v(
      "select public.personal_portraits(false,null,null,$1)->'memories'->0 v",
      [fresh],
    ),
  ).toMatchObject({
    confirmation_state: "candidate",
    operation: "REVIEW_REQUIRED",
    related_memory: f.previous,
    related_memory_version: 2,
    factual_basis: [{ source_id: f.id, quote: "不再习惯" }],
  });
  return { ...f, fresh };
}

it.each(["confirm", "archive", "replace"])(
  "153 only replaces the compared memory on explicit replace, action %s",
  async (action) => {
    const { fresh, previous, prior, owner } = await replacement();
    await manage(fresh, action);
    await admin();
    expect(
      await v(
        "select lifecycle_state v from private.memory_units where id=$1",
        [previous],
      ),
    ).toBe(action === "replace" ? "archived" : "active");
    expect(await v("select private.memory_unit_valid($1) v", [fresh])).toBe(
      action !== "archive",
    );
    if (action === "replace") {
      expect(
        await v(
          "select count(*)::int v from private.memory_sources where memory_id=$1 and source_authorization is not null",
          [fresh],
        ),
      ).toBe(6);
      await asUser(owner);
      await db.query("delete from public.private_notes where id=$1", [
        prior.id,
      ]);
      await admin();
      expect(await v("select private.memory_unit_valid($1) v", [fresh])).toBe(
        false,
      );
    }
  },
);

it("153 source revocation invalidates a confirmed replacement", async () => {
  const { fresh } = await replacement();
  await manage(fresh, "replace");
  await changeMemory(db, null, { sources: { private_notes: false } });
  await admin();
  expect(await v("select private.memory_unit_valid($1) v", [fresh])).toBe(
    false,
  );
});

it("153 invalid evidence and stale target versions retain all tickets", async () => {
  const { batch, candidate, prior } = await fixture();
  for (const [patch, error] of [
    [
      { evidence: [{ ...candidate.evidence[0], id: prior.id }] },
      "INVALID_MEMORY",
    ],
    [
      { evidence: [{ ...candidate.evidence[0], quote: "杜撰内容" }] },
      "INVALID_MEMORY",
    ],
    [{ evidence: [] }, "INVALID_MEMORY"],
    [{ content: original, evidence: [] }, "INVALID_MEMORY"],
    [{ related_memory: uuid() }, "STALE_CONTEXT"],
    [{ related_memory_version: 1 }, "STALE_CONTEXT"],
  ] as const) {
    await db.exec("savepoint bad");
    await expect(finish(batch, [{ ...candidate, ...patch }])).rejects.toThrow(
      error,
    );
    await db.exec("rollback to bad");
    expect(await check(batch)).toBe(true);
  }
  expect(await finish(batch, [candidate])).toBe(1);
  expect(await check(batch)).toBe(false);
});

it("153 a candidate cannot replace an incompatible comparison", async () => {
  const { owner, batch, candidate } = await fixture();
  expect(
    await finish(batch, [{ ...candidate, memory_type: "life_goal" }]),
  ).toBe(1);
  const fresh = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and content=$2 and related_memory is null",
    [owner, changed],
  );
  await asUser(owner);
  await expect(manage(fresh, "replace")).rejects.toThrow("STALE_CONTEXT");
});

it("153 editing the prior version blocks later replacement", async () => {
  const { previous, fresh } = await replacement();
  await db.query(
    "select public.correct_memory($1,2,'你习惯与朋友一起在周末去公园散步。')",
    [previous],
  );
  await expect(manage(fresh, "replace")).rejects.toThrow("STALE_CONTEXT");
});
