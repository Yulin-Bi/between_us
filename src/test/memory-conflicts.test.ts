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
  existing_memories: { id: string; version: number; content: string }[];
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
    const { fresh, previous, prior, owner, id } = await replacement();
    await manage(fresh, action);
    await admin();
    expect(
      await v(
        "select lifecycle_state v from private.memory_units where id=$1",
        [previous],
      ),
    ).toBe(action === "replace" ? "superseded" : "active");
    if (action === "replace") {
      expect(
        await v("select supersedes_id v from private.memory_units where id=$1", [
          fresh,
        ]),
      ).toBe(previous);
    }
    expect(await v("select private.memory_unit_valid($1) v", [fresh])).toBe(
      action !== "archive",
    );
    if (action === "replace") {
      // Under 0191 Fix #4, insert_cross_source_memory_candidates mounts only directly
      // cited evidence sources; replacing materializes the prior memory's cited source
      // without tainting the replacement with uncited memos from either batch (2, not 6).
      const mountedSources = await v<string[]>(
        "select array_agg(source_id order by source_id) v from private.memory_sources where memory_id=$1 and source_authorization is not null",
        [fresh],
      );
      expect(mountedSources).toHaveLength(2);
      expect(mountedSources).toEqual([id, prior.id].sort());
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

it("186 allows same-scope cross-category conflict linking while still blocking profile_entries replacement", async () => {
  const { owner, previous, batch, candidate } = await fixture();
  // B5 fix (0186): cross-category personal portrait (life_goal vs preference)
  // within the same owner & space now binds related_memory and supports explicit replace.
  expect(
    await finish(batch, [{ ...candidate, memory_type: "life_goal" }]),
  ).toBe(1);
  const fresh = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and content=$2 and related_memory=$3",
    [owner, changed, previous],
  );
  await asUser(owner);
  await manage(fresh, "replace");
  await admin();
  expect(
    await v("select lifecycle_state v from private.memory_units where id=$1", [
      previous,
    ]),
  ).toBe("superseded");
  expect(
    await v("select supersedes_id v from private.memory_units where id=$1", [
      fresh,
    ]),
  ).toBe(previous);
});

it("153 editing the prior version blocks later replacement", async () => {
  const { previous, fresh } = await replacement();
  await db.query(
    "select public.correct_memory($1,2,'你习惯与朋友一起在周末去公园散步。')",
    [previous],
  );
  await expect(manage(fresh, "replace")).rejects.toThrow("STALE_CONTEXT");
});

// Most recent first. Seed authorized history separately from the pending
// sources so a test cannot accidentally use the old evidence as a new input.
async function history(owner: string, contents: string[], noteId?: string) {
  await admin();
  const source = !noteId
    ? await v<string>(
        "insert into public.personal_items(owner_id,kind,content) values($1,'memo','历史来源') returning id v",
        [owner],
      )
    : noteId;
  const kind = noteId ? "private_notes" : "personal_items";
  const ids = await v<string[]>(
    `with added as (
       insert into private.memory_units(id,owner_id,scope_type,memory_type,content,
         confirmation_state,updated_at,authorization_snapshot,context_tag)
       select gen_random_uuid(),$1,'personal','preference',body,'confirmed',
          now() + (1000-i)*interval '1 second',
          private.memory_source_authorization($2,$3),'care'
       from unnest($4::text[]) with ordinality as f(body,i)
       returning id,updated_at)
     select array_agg(id order by updated_at desc) v from added`,
    [owner, kind, source, contents],
  );
  await db.query(
    `insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
     select m.id,s.source_table,s.source_id,s.revision,m.authorization_snapshot
       from private.memory_units m cross join private.source_revisions s
       where m.id=any($1::uuid[]) and s.source_table=$2 and s.source_id=$3`,
    [ids, kind, source],
  );
  await db.query(
    "delete from private.portrait_changes where owner_id=$1 and source_table=$2 and source_id=$3",
    [owner, kind, source],
  );
  return ids;
}
const unrelated = (n: number) =>
  Array.from({ length: n }, (_, i) => "独立的旅行记录和植物图鉴编号" + i);
const batchFor = async (owner: string) =>
  (await batches()).find((b) => b.user_id === owner)!;

it("156 includes a negative correction from beyond the latest 25 without granting replacement authority", async () => {
  const { owner, previous, candidate } = await fixture();
  const ids = await history(owner, unrelated(99));
  const batch = await batchFor(owner);
  expect(batch.existing_memory_refs.map((r) => r.id)).toEqual([
    ...ids.slice(0, 24),
    previous,
  ]);
  expect(
    batch.existing_memories.map(({ id, version }) => ({ id, version })),
  ).toEqual(batch.existing_memory_refs);
  expect(batch.existing_memory_refs.at(-1)).toEqual({
    id: previous,
    version: 2,
  });
  expect(await check(batch)).toBe(true);
  await db.exec("savepoint stale");
  await db.query(
    "update private.memory_units set version=version+1 where id=$1",
    [previous],
  );
  await expect(check(batch)).rejects.toThrow("STALE_CONTEXT");
  await db.exec("rollback to stale");
  expect(await finish(batch, [candidate])).toBe(1);
  const state = () =>
    v("select lifecycle_state v from private.memory_units where id=$1", [
      previous,
    ]);
  expect(await state()).toBe("active");
  const fresh = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and related_memory=$2",
    [owner, previous],
  );
  await asUser(owner);
  await manage(fresh, "replace");
  await admin();
  expect(await state()).toBe("superseded");
  expect(
    await v("select supersedes_id v from private.memory_units where id=$1", [
      fresh,
    ]),
  ).toBe(previous);
});

async function oldFacts(sources: string[], older: string[]) {
  const owner = await newOwner();
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory',true,null,array['personal_items','private_notes'],now()-interval '1 hour')",
  );
  const ids = await history(owner, [...unrelated(25), ...older]);
  await db.query(
    "insert into public.personal_items(owner_id,kind,content) select $1,'memo',body from unnest($2::text[]) body",
    [owner, sources],
  );
  const batch = await batchFor(owner);
  expect(batch.existing_memory_refs).toHaveLength(25);
  expect(await check(batch)).toBe(true);
  return { owner, ids, batch };
}

it("156 matches a clock and a quantity, skipping other attributes on the same topics", async () => {
  const { ids, batch } = await oldFacts(
    [
      "以后每周六河边公园慢跑时间改为上午09:00，以后始终按这个时间。",
      "以后每天喝黑咖啡调整为两杯，打算坚持这个量。",
      "今天河边公园慢跑又穿了跑鞋，这双鞋的颜色非常好看。",
    ],
    [
      "你在河边公园慢跑时喜欢穿白色的运动鞋。",
      "你对黑咖啡温度的偏好是常温。",
      "你习惯一小时之内喝完黑咖啡。",
      "你习惯下午三点到河边公园慢跑。",
      "你每天喝黑咖啡三杯。",
    ],
  );
  expect(batch.existing_memory_refs.map((r) => r.id)).toEqual([
    ...ids.slice(0, 23),
    ...ids.slice(-2),
  ]);
});

it("156 ranks a short negated preference ahead of other attributes and caps repeated hints", async () => {
  const change = "我现在不再喜欢慢跑了。".repeat(44);
  const { ids, batch } = await oldFacts(
    [change, change, change],
    [
      "你慢跑时喜欢穿白色鞋子。",
      "你慢跑时喜欢穿蓝色上衣。",
      "你慢跑时喜欢听轻音乐。",
      "你慢跑时喜欢戴帽子。",
      "你喜欢慢跑，通常会沿着河岸锻炼。",
    ],
  );
  const refs = batch.existing_memory_refs.map((r) => r.id);
  expect(refs).toContain(ids.at(-1));
  expect(refs.slice(0, 22)).toEqual(ids.slice(0, 22));
  expect(new Set(refs).size).toBe(25);
});

it("156 keeps unrelated items separate, even when only one carries a correction", async () => {
  const { ids, batch } = await oldFacts(
    [
      "现在晚餐后散步改为晚上九点，这个时间更适合我。",
      "今天在河边公园慢跑，偶遇几位过去认识的邻居。",
      "大多数时候我喜欢和家人在周末一起出去游玩。",
    ],
    ["你习惯下午三点到河边公园慢跑。"],
  );
  expect(batch.existing_memory_refs.map((r) => r.id)).toEqual(ids.slice(0, 25));
});

it("156 hidden matches from another space or owner cannot consume a comparison slot", async () => {
  const source = "每周六河边公园慢跑时间改为上午九点，原来的时间不合适了。";
  const { owner, ids, batch } = await oldFacts(
    [
      source,
      "这次重新记录生活习惯，方便以后回顾。",
      "我会坚持这样安排每个周末，希望长期保持。",
    ],
    ["你习惯下午三点到河边公园慢跑。"],
  );
  expect(batch.existing_memory_refs.at(-1)?.id).toBe(ids.at(-1));
  const hidden = Array.from({ length: 4 }, (_, i) => source + i);
  const other = await newOwner();
  await seedMemoryConsent(
    db,
    "select public.set_memory_consent('source_memory',true,null,array['personal_items'],now()-interval '1 hour')",
  );
  await history(other, hidden);
  await asUser(owner);
  const rid = await space();
  const note = await v<string>(
    "insert into public.private_notes(relationship_id,content) values($1,$2) returning id v",
    [rid, source],
  );
  const scoped = await history(owner, hidden, note);
  const expired = await history(owner, hidden);
  await db.query(
    "update private.memory_units set updated_at=now()-interval '1 hour' where id=any($1::uuid[])",
    [[...expired, ...scoped]],
  );
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 hour' where id=any($1::uuid[])",
    [expired],
  );
  expect(
    await v(
      "select private.memory_unit_valid($1) and not private.portrait_in_scope($1,$2,null,'personal_chat') v",
      [scoped[0], owner],
    ),
  ).toBe(true);
  expect(await batchFor(owner)).toEqual(batch);
});
