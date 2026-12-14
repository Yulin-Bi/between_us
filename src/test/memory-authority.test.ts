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
  existing_memory_refs: unknown[];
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
async function fixture(kind: string) {
  const owner = await newOwner(),
    a = await space(),
    b = await space();
  await db.query(
    "select public.set_memory_consent('source_memory',true,null,array['personal_items','private_notes'],now()-interval '1 hour')",
  );
  for (let i = 0; i < 3; i++) {
    const text = "Synthetic evening stretching habit " + i;
    if (kind === "memos" || (kind === "mixed" && i === 0))
      await db.query(
        "insert into public.personal_items(kind,content) values('memo',$1)",
        [text],
      );
    else
      await db.query(
        "insert into public.private_notes(relationship_id,mood,content) values($1,'平静',$2)",
        [kind === "two" && i === 2 ? b : a, text],
      );
  }
  return { owner, a, b };
}
async function newPortrait(kind: string) {
  const { owner, a, b } = await fixture(kind);
  const batch = (await batches()).find((x) => x.user_id === owner)!;
  expect(await check(batch)).toBe(true);
  expect(
    await finish(batch, [
      {
        content: "You like to stretch in the evening",
        memory_type: "habit_pattern",
      },
    ]),
  ).toBe(1);
  expect(await check(batch)).toBe(false);
  const id = await v<string>(
    "select id v from private.memory_units where owner_id=$1 and private.memory_unit_valid(id)",
    [owner],
  );
  await asUser(owner);
  expect(
    await v("select jsonb_array_length(public.get_memory_sources($1)) v", [id]),
  ).toBe(3);
  await db.query("select public.manage_memory($1,'confirm')", [id]);
  return { id, owner, a, b };
}
const page = (archived: boolean) =>
  v<number>(
    "select jsonb_array_length(public.personal_portraits($1,null,null,null)->'memories') v",
    [archived],
  );
it.each(["mixed", "notes", "memos", "two"])(
  "097 projects %s portraits only into matching chat scopes",
  async (kind) => {
    const { id, owner, a, b } = await newPortrait(kind);
    expect(await page(false)).toBe(1);
    const req = uuid(),
      claim = await v<{ token: string }>(
        "select public.begin_chat_request($1,$2,null,'what are my habits?') v",
        [req, a],
      );
    await admin();
    const ctx = await v<{
      confirmed_memories: { id: string; updated_at: string }[];
    }>("select public.chat_request_context($1,$2,$3) v", [
      owner,
      req,
      claim.token,
    ]);
    expect(ctx.confirmed_memories.map((m) => m.id)).toEqual(
      kind === "two" ? [] : [id],
    );
    if (kind !== "two")
      expect(ctx.confirmed_memories[0].updated_at).toBeTruthy();
    expect(
      await v("select jsonb_array_length(public.chat_recall_ledger($1,$2)) v", [
        owner,
        b,
      ]),
    ).toBe(kind === "memos" ? 1 : 0);
    await asUser(owner);
    await db.query(
      "select public.set_memory_consent('source_memory',false,null,'{}')",
    );
    expect(await page(false)).toBe(0);
    await admin();
    expect(
      await v("select jsonb_array_length(public.chat_recall_ledger($1,$2)) v", [
        owner,
        a,
      ]),
    ).toBe(0);
  },
);
it.each([true, false])(
  "097 mixed archive=%s survives a reversible processing pause",
  async (archived) => {
    const { id } = await newPortrait("mixed");
    if (archived)
      await db.query("select public.manage_memory($1,'archive')", [id]);
    expect(await page(archived)).toBe(1);
    await db.query("select public.request_account_deletion()");
    await db.query("select public.withdraw_account_deletion()");
    expect(await page(archived)).toBe(1);
    if (archived)
      await db.query("select public.manage_memory($1,'restore')", [id]);
    expect(await page(false)).toBe(1);
    await db.query("delete from public.private_notes");
    expect(await page(false)).toBe(0);
  },
);
it("097 invalid output preserves progress and deferral yields to another owner", async () => {
  await fixture("memos");
  await fixture("notes");
  const [a, b] = await batches();
  await db.exec("savepoint rejected");
  await expect(finish(a, [{ content: "x" }])).rejects.toThrow("INVALID_MEMORY");
  await db.exec("rollback to rejected");
  expect(await check(a)).toBe(true);
  expect(await check(a, true)).toBe(true);
  expect((await batches()).map((x) => x.user_id)).toEqual([b.user_id]);
  expect(await finish(b, [])).toBe(0);
  expect(await batches()).toHaveLength(0);
});
it("097 onboarding preferences do not enqueue vector tasks", async () => {
  await newOwner();
  await db.query("select public.save_personal_preference_answers($1,0,true)", [
    { care: "synthetic" },
  ]);
  await admin();
  expect(await v("select public.worker_due()->'vectors' v")).toBe(false);
});
async function reviewFixture() {
  const owner = await newOwner(),
    rid = await space(),
    closed = await space();
  await admin();
  await db.query("select public.set_review_runtime_ready(true)");
  await db.query(
    "update public.ai_permissions set processing_since=now()-interval '4 days' where owner_id=$1",
    [owner],
  );
  await db.query(
    "update public.relationships set status='closed' where id=$1",
    [closed],
  );
  await db.query(
    "insert into public.personal_items(owner_id,kind,content,created_at,updated_at) select $1,'memo','Synthetic active evidence '||i,now()-interval '2 days',now()-interval '2 days' from generate_series(1,4) i",
    [owner],
  );
  await db.query(
    "insert into public.personal_items(owner_id,kind,content,created_at,updated_at) values($1,'memo','outside grant',now()-interval '7 days',now()-interval '7 days')",
    [owner],
  );
  await db.query(
    "insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status) select owner_id,scope,version,now()-interval '30 days',now()-interval '15 days','done' from public.ai_permissions where owner_id=$1 and scope='memo'",
    [owner],
  );
  const job = (
    await db.query<{ id: string; token: string }>(
      "insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until) select owner_id,scope,version,now()-interval '4 days',now(),'running',gen_random_uuid(),now()+interval '5 minutes' from public.ai_permissions where owner_id=$1 and scope='memo' returning id,lease_token token",
      [owner],
    )
  ).rows[0];
  for (const [r, d] of [
    [rid, 7],
    [closed, 2],
    [rid, 3],
  ]) {
    await db.query(
      "insert into public.private_notes(owner_id,relationship_id,content,created_at,updated_at) values($1,$2,$3,now()-make_interval(days=>$4::int),now()-make_interval(days=>$4::int))",
      [owner, r, "fixture " + d, d],
    );
  }
  const parameters = [job.id, job.token];
  const ctx = await v<{ records: unknown[]; relationship_ids: string[] }>(
    "select public.review_job_context($1,$2) v",
    parameters,
  );
  expect(ctx.records).toHaveLength(4);
  expect(ctx.relationship_ids).toEqual([rid]);
  const enrich = () =>
    v<{ companion_records: { content: string }[] }>(
      "select public.review_job_cross_domain_enrichment($1,$2) v",
      parameters,
    );
  expect((await enrich()).companion_records.map((x) => x.content)).toEqual([
    "fixture 3",
  ]);
  const publish = () =>
    db.query("select public.finish_review_job($1,$2,$3,4,'{}')", [
      ...parameters,
      { title: "test", summary: "summary", advice: "example" },
    ]);
  return { owner, rid, enrich, publish, job };
}
it.each(["revoke", "edit", "leave"])(
  "097 rejects a %s in companion evidence before dispatch and publication",
  async (change) => {
    const { owner, rid, enrich, publish } = await reviewFixture();
    if (change === "revoke") {
      await asUser(owner);
      await db.query("select public.configure_review('emotion',false)");
      await admin();
    }
    if (change === "edit")
      await db.query(
        "delete from public.private_notes where relationship_id=$1",
        [rid],
      );
    if (change === "leave")
      await db.query(
        "update public.relationships set status='closed' where id=$1",
        [rid],
      );
    await db.exec("savepoint denied");
    await expect(enrich()).rejects.toThrow("STALE_CONTEXT");
    await db.exec("rollback to denied");
    await expect(publish()).rejects.toThrow("STALE_CONTEXT");
  },
);
it("097 keeps the complete source and membership dependencies after publication", async () => {
  const { rid, publish, job } = await reviewFixture();
  await publish();
  const review = await v<string>(
    "select id v from public.personal_reviews where job_id=$1 and relationship_ids=array[$2::uuid]",
    [job.id, rid],
  );
  const allowed = () =>
    v("select private.context_artifact_valid('personal_review',$1) v", [
      review,
    ]);
  expect(await allowed()).toBe(true);
  expect(
    await v(
      "select count(*)::int v from private.context_dependencies where artifact_id=$1 and dependency_kind='source'",
      [review],
    ),
  ).toBe(5);
  await db.query("delete from public.private_notes where relationship_id=$1", [
    rid,
  ]);
  expect(await allowed()).toBe(false);
});
async function adviceFixture() {
  const owner = await newOwner(),
    rel = await space(),
    peer = await newOwner();
  await admin();
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [rel, peer],
  );
  await asUser(owner);
  await db.query("select public.set_advice_setting($1,true)", [rel]);
  await admin();
  await db.query(
    "update private.advice_setting_epochs set changed_at=now()-interval '5 days' where owner_id=$1 and relationship_id=$2",
    [owner, rel],
  );
  await db.query(
    "update private.membership_epochs set changed_at=now()-interval '5 days' where relationship_id=$1",
    [rel],
  );
  await db.query(
    "update private.advice_runtime set introduced_at=now()-interval '5 days', window_hour=extract(hour from clock_timestamp() at time zone 'Asia/Shanghai')::int,window_minutes=60",
  );
  for (let i = 0; i < 3; i++) {
    const nid = await v<string>(
      "insert into public.private_notes(owner_id,relationship_id,content,created_at) values($1,$2,$3,clock_timestamp()-make_interval(days=>$4::int)) returning id v",
      [owner, rel, "synthetic" + i, i % 2],
    );
    await db.query(
      "insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type) select relationship_id,owner_id,id,revision,'upsert' from public.private_notes where id=$1 on conflict do nothing",
      [nid],
    );
  }
  return { owner, rel, peer };
}
it("097 uses the relationship's rules and rechecks shared facts when publishing", async () => {
  const { owner, rel, peer } = await adviceFixture();
  await asUser(owner);
  const other = await space();
  await admin();
  await db.query(
    "insert into private.ace_advice_playbooks(relationship_id,rule_id,section,content) values($1,'here','tone','one'),($2,'other','tone','two')",
    [rel, other],
  );
  const card = await v<string>(
    "insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at) values(gen_random_uuid(),$1,$2,$3,'synthetic shared',clock_timestamp()) returning id v",
    [rel, owner, peer],
  );
  const task = await v<{ id: string; token: string }>(
    "select public.claim_extraction_job() v",
  );
  const { records } = await v<{ records: { content: string }[] }>(
    "select public.extraction_job_context($1,$2) v",
    [task.id, task.token],
  );
  await db.query("select public.finish_extraction_job($1,$2,$3)", [
    task.id,
    task.token,
    {
      type: "shared_fact",
      concise_content: records[0].content,
      factual_basis: [{ source_id: card, quote: records[0].content }],
    },
  ]);
  expect(await v("select public.worker_due()->'advice' v")).toBe(true);
  const job = await v<{ id: string; token: string; relationship_id: string }>(
    "select public.claim_advice_job(50) v",
  );
  expect(job.relationship_id).toBe(rel);
  expect(
    await v("select public.get_ace_playbook($1)#>>'{0,id}' v", [
      job.relationship_id,
    ]),
  ).toBe("here");
  const params = [job.id, job.token];
  await db.query("select public.advice_job_context($1,$2)", params);
  expect(
    await v(
      "select jsonb_array_length(public.advice_job_enrichment($1,$2)->'shared_memories') v",
      params,
    ),
  ).toBe(1);
  await asUser(peer);
  await db.query(
    "select public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'])",
    [rel],
  );
  await admin();
  await expect(
    db.query(
      "select public.publish_evolved_relationship_advice($1,$2,'offer_company','test','example','{}')",
      params,
    ),
  ).rejects.toThrow("STALE_CONTEXT");
});
it("097 does not schedule stale work and retires obsolete revisions", async () => {
  const { rel } = await adviceFixture();
  await db.query("delete from public.private_notes where relationship_id=$1", [
    rel,
  ]);
  await db.query(
    "update private.advice_source_events set created_at=now()-interval '35 days',retry_at=now()-interval '35 days' where relationship_id=$1",
    [rel],
  );
  expect(await v("select public.worker_due()->'advice' v")).toBe(false);
  const age = "select public.worker_due()->'advice_oldest_pending_seconds' v";
  expect(await v(age)).toBe(35 * 86400);
  expect(await v("select public.claim_advice_job() v")).toBeNull();
  await db.query("select public.maintain_memory_batch()");
  expect(await v(age)).toBeNull();
  expect(
    await v(
      "select count(*)::int v from private.advice_source_events where relationship_id=$1 and processed_at is null",
      [rel],
    ),
  ).toBe(0);
});
