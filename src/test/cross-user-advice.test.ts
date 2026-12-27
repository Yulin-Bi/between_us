import { changeAdvice } from "./consent-fixtures";
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, beforeEach, it, expect } from "vitest";
let db: PGlite, a: string, b: string, c: string, rid: string, other: string;
type Job = { id: string; token: string };
const uuid = () => crypto.randomUUID();
async function root() {
  await db.exec("reset role");
}
async function as(uid: string) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [uid]);
}
async function v<T = unknown>(sql: string, params: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, params)).rows[0]?.v;
}
async function consent(on = true, user = a) {
  await as(user);
  await changeAdvice(db, rid, on);
  await root();
}
async function notes(count = 3, space = rid, owner = a, multiDay = true) {
  await root();
  const ids: string[] = [];
  for (let i = 0; i < count; i++) {
    const id = await v<string>(
      "insert into public.private_notes(owner_id,relationship_id,content,created_at) values($1,$2,$3,clock_timestamp()-make_interval(days=>$4::int)) returning id v",
      [
        owner,
        space,
        `虚构事件-${i}，有点累，绝密人物周甲与金额七万`,
        multiDay ? i % 2 : 0,
      ],
    );
    ids.push(id);
    await db.query(
      "insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type) select relationship_id,owner_id,id,revision,'upsert' from public.private_notes where id=$1 on conflict do nothing",
      [id],
    );
  }
  return ids;
}
async function ready() {
  await consent();
  // Synthetic timeline: the single advice setting and membership predate the records.
  await db.query(
    "update private.advice_setting_epochs set changed_at=now()-interval '5 days' where owner_id=$1 and relationship_id=$2",
    [a, rid],
  );
  await db.query(
    "update private.membership_epochs set changed_at=now()-interval '5 days' where relationship_id=$1",
    [rid],
  );
  await db.exec(
    "update private.advice_runtime set introduced_at=now()-interval '5 days'",
  );
  await notes();
}
async function claim() {
  await root();
  return v<Job | null>("select public.claim_advice_job() v");
}
async function context(j: Job) {
  await root();
  return v<Record<string, unknown>>(
    "select public.advice_job_context($1,$2) v",
    [j.id, j.token],
  );
}
const signal = { shouldSuggest: true, action: "offer_company", tone: "gentle" };
async function finish(j: Job, s: unknown = signal) {
  await root();
  return v<boolean>("select public.publish_relationship_advice($1,$2,$3) v", [
    j.id,
    j.token,
    JSON.stringify(s),
  ]);
}
async function prepared() {
  await ready();
  const j = (await claim())!;
  expect(j).toBeTruthy();
  await context(j);
  return j;
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    "create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;",
  );
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
}, 30000);
beforeEach(async () => {
  await root();
  await db.exec(
    "update public.relationship_advice_settings set enabled=false;update private.advice_source_events set processed_at=now();update private.advice_jobs set status='invalid' where status='running';update private.advice_runtime set policy_version='p4a-template-v1',window_hour=extract(hour from clock_timestamp() at time zone 'Asia/Shanghai')::int,window_minutes=60,min_interval_hours=48,repeat_days=7;",
  );
  a = uuid();
  b = uuid();
  c = uuid();
  rid = uuid();
  other = uuid();
  await db.query("insert into auth.users(id) values($1),($2),($3)", [a, b, c]);
  for (const id of [rid, other])
    await db.query(
      "insert into public.relationships(id,created_by,name,type) values($1,$2,'synthetic','friend')",
      [id, a],
    );
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2),($1,$3),($4,$2),($4,$5)",
    [rid, a, b, other, c],
  );
  await db.query(
    "insert into private.profile_entries(owner_id,field,value) values($1,'care','听我说完，再一起想办法'),($1,'focus','虚构秘密目标，不得泄露')",
    [a],
  );
});
afterAll(async () => {
  await db?.close();
});

it("one default-on advice switch controls both paths without an additional consent", async () => {
  expect(
    await v("select private.advice_subject_allowed($1,$2) v", [a, rid]),
  ).toBe(true);
  await as(a);
  await changeAdvice(db, rid, false);
  await root();
  expect(
    await v("select private.advice_subject_allowed($1,$2) v", [a, rid]),
  ).toBe(false);
  await as(c);
  await expect(
    changeAdvice(db, rid, true),
  ).rejects.toThrow("FORBIDDEN");
  await consent();
  expect(
    await v("select private.advice_subject_allowed($1,$2) v", [a, rid]),
  ).toBe(true);
});
it("no retroactive raw input, single record or same-day burst", async () => {
  await consent(false);
  await notes();
  await consent();
  expect(await claim()).toBeNull();
  await db.query(
    "update private.advice_setting_epochs set changed_at=now()-interval '5 days' where owner_id=$1 and relationship_id=$2",
    [a, rid],
  );
  await db.query(
    "update private.membership_epochs set changed_at=now()-interval '5 days' where relationship_id=$1",
    [rid],
  );
  await db.exec(
    "update private.advice_runtime set introduced_at=now()-interval '5 days'",
  );
  await db.query(
    "update private.advice_source_events set processed_at=now() where owner_id=$1",
    [a],
  );
  await notes(1);
  expect(await claim()).toBeNull();
  await notes(3, rid, a, false);
  expect(await claim()).toBeNull();
});
it("the same window applies with or without preferences", async () => {
  await ready();
  await db.exec(
    "update private.advice_runtime set window_hour=(window_hour+1)%24",
  );
  expect(await claim()).toBeNull();
  expect(await v("select public.claim_advice_job() v")).toBeNull();
  await consent(false);
  expect(await v("select public.claim_advice_job() v")).toBeNull();
  await consent(true);
  await as(a);
  await v("select public.set_personal_preference_analysis(false) v");
  await root();
  expect(await v("select public.claim_advice_job() v")).toBeNull();
});
it("keeps both questionnaires outside the cross-user suggestion prompt", async () => {
  await ready();
  await notes(3, other, a);
  await notes(3, rid, b);
  // b keeps notes in this space, but its advice switch is off so the claim
  // deterministically picks a source that has questionnaire entries.
  await consent(false, b);
  await db.query(
    "insert into private.profile_entries(owner_id,field,value) values($1,'care','绝密接收方答案')",
    [b],
  );
  const j = (await claim())!;
  const input = await context(j);
  expect(Object.keys(input).sort()).toEqual([
    "allowed_actions",
    "emotions",
    "recipient_tone",
    "relationship_type",
  ]);
  expect(input.relationship_type).toBe("friend");
  expect(input.allowed_actions).toEqual([
    "offer_company", "give_space", "light_activity", "gentle_check_in",
  ]);
  expect(input.emotions).toHaveLength(3);
  // The second event was backdated by one day. Recovery must be judged
  // against the last observation, not the last event ID.
  expect(input.emotions).toMatchObject([
    { content: expect.stringContaining("虚构事件-1") },
    { content: expect.stringContaining("虚构事件-0") },
    { content: expect.stringContaining("虚构事件-2") },
  ]);
  expect(JSON.stringify(input)).not.toMatch(/绝密接收方答案|虚构秘密目标|听我说完/);
  expect(await v(
    "select m.items v from private.advice_jobs s join private.memory_context_snapshots m on m.id=s.memory_snapshot where s.id=$1",
    [j.id],
  )).toEqual([]);
  expect(JSON.stringify(input)).not.toContain(a);
  expect(JSON.stringify(input)).not.toContain(rid);
  expect(await v("select public.advice_job_context($1,$2) v",[j.id,j.token])).toEqual(input);
  await expect(
    v("select public.publish_relationship_advice($1,$2,'bad','bad') v", [
      j.id,
      j.token,
    ]),
  ).rejects.toThrow(/does not exist/);
});
it("requires a live, complete snapshot again before sending a draft or rewrite", async () => {
  await ready();
  const j = (await claim())!;
  const canDispatch = () => v("select public.check_advice_dispatch($1,$2) v", [j.id, j.token]);
  expect(await canDispatch()).toBe(false);
  await context(j);
  await db.query("select public.advice_job_enrichment($1,$2)", [j.id, j.token]);
  expect(await canDispatch()).toBe(true);
  await consent(false);
  expect(await canDispatch()).toBe(false);
  await as(b);
  await expect(canDispatch()).rejects.toMatchObject({ code: "42501" });
});
it("rejects a partially retired lease instead of consuming a shorter input", async () => {
  await ready();
  await notes(2);
  const j = (await claim())!;
  await db.query("update private.advice_source_events set processed_at=now() where id=(select event_ids[1] from private.advice_jobs where id=$1)", [j.id]);
  await expect(context(j)).rejects.toThrow("STALE_CONTEXT");
});
it("renders only a template, records private dependencies and publishes only a rounded window time", async () => {
  const j = await prepared();
  expect(await finish(j)).toBe(true);
  expect(await finish(j)).toBe(false);
  const row = await v<Record<string, unknown>>(
    "select to_jsonb(ad) v from public.relationship_advice ad where source_user_id=$1",
    [a],
  );
  expect(row.policy_version).toBe("p4a-template-v1");
  expect(JSON.stringify(row)).not.toMatch(
    /周甲|七万|虚构|秘密目标|source_id|memory_snapshot|shouldSuggest|offer_company/,
  );
  expect(new Date(row.created_at as string).getUTCMinutes()).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.context_dependencies where artifact_id=$1 and dependency_kind='memory'",
      [row.id],
    ),
  ).toBe(0);
  await as(a);
  expect(
    (await db.query("select * from public.relationship_advice")).rows,
  ).toHaveLength(0);
  await as(b);
  expect(
    (await db.query("select * from public.relationship_advice")).rows,
  ).toHaveLength(1);
});
it.each([
  { ...signal, reason: "private" },
  { ...signal, action: "diagnose" },
  { ...signal, shouldSuggest: false },
  { shouldSuggest: true, action: "none", tone: "gentle" },
  { action: "none", tone: "gentle" },
  { ...signal, tone: null },
])("rejects malformed signal %j in the commit gate", async (s) => {
  const j = await prepared();
  await expect(finish(j, s)).rejects.toThrow("INVALID_SIGNAL");
  expect(
    await v(
      "select count(*)::int v from public.relationship_advice where source_user_id=$1",
      [a],
    ),
  ).toBe(0);
});
it("null result consumes the checked batch and window, emits no reverse-state output", async () => {
  const j = await prepared();
  expect(
    await finish(j, { shouldSuggest: false, action: "none", tone: "brief" }),
  ).toBe(false);
  await notes();
  expect(await claim()).toBeNull();
  expect(
    await v(
      "select count(*)::int v from public.relationship_advice where source_user_id=$1",
      [a],
    ),
  ).toBe(0);
});
it.each([
  "withdraw",
  "reopen",
  "source_edit",
  "source_delete",
  "old_switch",
  "membership",
  "deletion",
  "window",
  "policy",
])("in-flight %s prevents even a null result", async (kind) => {
  const j = await prepared();
  if (kind === "withdraw" || kind === "reopen") {
    await consent(false);
    if (kind === "reopen") await consent();
  } else if (kind === "source_edit")
    await db.query(
      "update public.private_notes set content='changed' where owner_id=$1",
      [a],
    );
  else if (kind === "source_delete")
    await db.query("delete from public.private_notes where owner_id=$1", [a]);
  else if (kind === "old_switch") {
    await as(a);
    await changeAdvice(db, rid, false);
  } else if (kind === "membership")
    await db.query(
      "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
      [rid, b],
    );
  else if (kind === "deletion")
    await db.query(
      "insert into public.deletion_requests(user_id,scheduled_at) values($1,now()+interval '7 days')",
      [b],
    );
  else if (kind === "window")
    await db.query(
      "update private.advice_jobs set window_end=now()-interval '1 second' where id=$1",
      [j.id],
    );
  else
    await db.exec(
      "insert into private.advice_policies(version) values('synthetic-'||gen_random_uuid()) returning version;update private.advice_runtime set policy_version=(select version from private.advice_policies where version like 'synthetic-%' limit 1)",
    );
  await expect(
    finish(j, { shouldSuggest: false, action: "none", tone: "gentle" }),
  ).rejects.toThrow("STALE_CONTEXT");
});
it("48h delivery spacing and 7d same-action suppression", async () => {
  const j = await prepared();
  await finish(j);
  await db.query("delete from private.advice_jobs where id=$1", [
    j.id,
  ]);
  await notes();
  expect(await claim()).toBeNull();
  await db.query(
    "update public.relationship_advice set created_at=now()-interval '3 days' where source_user_id=$1",
    [a],
  );
  await db.query(
    "update private.advice_deliveries set delivered_at=now()-interval '3 days' where owner_id=$1",
    [a],
  );
  const next = (await claim())!;
  await context(next);
  expect(await finish(next)).toBe(false);
  expect(
    await v(
      "select count(*)::int v from public.relationship_advice where source_user_id=$1",
      [a],
    ),
  ).toBe(1);
});
it("only the receiver can upsert one feedback, spoofing policy/user and direct writes forbidden", async () => {
  const j = await prepared();
  await finish(j);
  const id = await v<string>(
    "select id v from public.relationship_advice where source_user_id=$1",
    [a],
  );
  await as(a);
  await expect(
    v("select public.submit_advice_feedback($1,'helpful') v", [id]),
  ).rejects.toThrow("FORBIDDEN");
  await as(c);
  await expect(
    v("select public.submit_advice_feedback($1,'helpful') v", [id]),
  ).rejects.toThrow("FORBIDDEN");
  await as(b);
  await v("select public.submit_advice_feedback($1,'helpful') v", [id]);
  await v(
    "select public.submit_advice_feedback($1,'not_now','not_relevant') v",
    [id],
  );
  expect(await v("select count(*)::int v from public.advice_feedback")).toBe(1);
  expect(await v("select policy_version v from public.advice_feedback")).toBe(
    "p4a-template-v1",
  );
  await expect(
    db.query("update public.advice_feedback set user_id=$1", [a]),
  ).rejects.toThrow();
  await expect(
    v("select public.submit_advice_feedback($1,'bad') v", [id]),
  ).rejects.toThrow("INVALID_FEEDBACK");
  await as(a);
  expect(
    (await db.query("select * from public.advice_feedback")).rows,
  ).toHaveLength(0);
});
it("receiver not-now pauses only their enhanced deliveries, without changing A's profile", async () => {
  const j = await prepared();
  await finish(j);
  const id = await v<string>(
    "select id v from public.relationship_advice where source_user_id=$1",
    [a],
  );
  const before = await v(
    "select jsonb_agg(to_jsonb(m)) v from private.memory_units m where owner_id=$1",
    [a],
  );
  await as(b);
  await v("select public.submit_advice_feedback($1,'not_now') v", [id]);
  await root();
  expect(
    await v(
      "select jsonb_agg(to_jsonb(m)) v from private.memory_units m where owner_id=$1",
      [a],
    ),
  ).toEqual(before);
  await db.query("delete from private.advice_jobs where id=$1", [
    j.id,
  ]);
  await db.query(
    "update public.relationship_advice set created_at=now()-interval '3 days' where id=$1",
    [id],
  );
  await notes();
  expect(await claim()).toBeNull();
});
it("roles cannot read private snapshots, signals or operator policy controls", async () => {
  await as(b);
  for (const table of [
    "advice_jobs",
    "advice_deliveries",
    "advice_runtime",
    "advice_policies",
    "advice_recipient_state",
  ])
    await expect(db.query(`select * from private.${table}`)).rejects.toThrow();
  await expect(
    v("select public.claim_advice_job() v"),
  ).rejects.toThrow();
  await expect(
    v("select private.activate_advice_policy('p4a-template-v1','spoofed') v"),
  ).rejects.toThrow();
  await root();
  await db.exec(
    "insert into private.advice_policies(version) values('unreviewed')",
  );
  await expect(
    v("select private.activate_advice_policy('unreviewed','operator') v"),
  ).rejects.toThrow("POLICY_EVIDENCE_REQUIRED");
  await v(
    "select private.activate_advice_policy('p4a-template-v1','operator') v",
  );
});
it("retired enhancement grants neither block advice nor appear as a second control", async () => {
  await db.query(
    "insert into private.memory_consents(owner_id,relationship_id,purpose,enabled,source_tables) values($1,$2,'cross_user_advice',false,array['profile_entries','private_notes'])",
    [a, rid],
  );
  expect(
    await v("select private.advice_subject_allowed($1,$2) v", [a, rid]),
  ).toBe(true);
  await as(a);
  const rows = await v<{ purpose: string; effective_enabled: boolean }[]>(
    "select public.list_memory_consents() v",
  );
  expect(rows.find((x) => x.purpose === "cross_user_advice")).toBeUndefined();
});
it("advice patch only flips the existing switch and creates no second consent", async () => {
  await as(a);
  await changeAdvice(db, rid, false);
  await root();
  expect(
    await v(
      "select enabled v from public.relationship_advice_settings where owner_id=$1 and relationship_id=$2",
      [a, rid],
    ),
  ).toBe(false);
  await as(a);
  await changeAdvice(db, rid, true);
  await root();
  expect(
    await v("select private.advice_subject_allowed($1,$2) v", [a, rid]),
  ).toBe(true);
  expect(
    await v(
      "select count(*)::int v from private.memory_consents where owner_id=$1 and purpose='cross_user_advice'",
      [a],
    ),
  ).toBe(0);
});
it("changes to an unused questionnaire cannot invalidate an in-flight suggestion", async () => {
  const j = await prepared();
  await db.query("update private.profile_entries set value='changed' where owner_id=$1",[a]);
  await as(a);
  await v("select public.set_personal_preference_analysis(false) v");
  await root();
  expect(await finish(j)).toBe(true);
});
it("a missing questionnaire is never added to the prompt", async () => {
  await ready();
  await db.query("delete from private.profile_entries where owner_id=$1", [a]);
  const j=(await claim())!;expect(j).toBeTruthy();
  expect(await context(j)).not.toHaveProperty("confirmed_preferences");
  expect(await finish(j)).toBe(true);
  await consent(false);
  expect(await v("select public.claim_advice_job() v")).toBeNull();
});
it.each(['missing','disabled'])("%s preference permission changes context only, never the task flow",async mode=>{
  await ready();
  if(mode==='missing') await db.query("delete from private.memory_consents where owner_id=$1 and purpose='profile_memory'",[a]);
  else {await as(a);await v("select public.set_personal_preference_analysis(false) v");await root();}
  const j=(await claim())!;expect(j).toBeTruthy();
  expect(await context(j)).not.toHaveProperty("confirmed_preferences");
  expect(await finish(j)).toBe(true);
});
it.each([49,50,51])("selects the only second-day event among %i events",async count=>{
  await ready();
  await db.query("update private.advice_source_events set processed_at=now() where owner_id=$1",[a]);
  await notes(count-2,rid,a,false);
  expect(await claim()).toBeNull();
  const tail = await notes(2);
  expect(await v("select public.worker_due()->'advice' v")).toBe(true);
  const j=(await claim())!;
  expect((await context(j)).emotions).toHaveLength(10);
  expect(await v("select $2::uuid=any(array(select source_id from private.advice_source_events e join private.advice_jobs j on e.id=any(j.event_ids) where j.id=$1)) v",[j.id,tail[1]])).toBe(true);
});
it("checks lease expiry after waiting even when a transaction started before the deadline", async () => {
  await ready();
  const job = (await claim())!;
  await db.exec("begin");
  try {
    await db.query(
      "update private.advice_jobs set lease_until=now()+interval '1 millisecond' where id=$1",
      [job.id],
    );
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(await v(`select lease_until>now() and lease_until<clock_timestamp() v
      from private.advice_jobs where id=$1`, [job.id])).toBe(true);
    expect(await v("select private.advice_input_valid($1,$2) v", [job.id, job.token])).toBe(false);
    await db.query("select public.fail_advice_job($1,$2)", [job.id, job.token]);
    expect(await v("select status v from private.advice_jobs where id=$1", [job.id])).toBe("running");
    await expect(context(job)).rejects.toThrow("STALE_CONTEXT");
  } finally {
    await db.exec("rollback");
  }
});
it.each(["failed", "expired"])(
  "keeps a %s lease through backoff and replaces its window only on a successful retry",
  async (reason) => {
    const old = await prepared();
    if (reason === "expired") {
      await db.query("update private.advice_jobs set lease_until=now()-interval '1 second' where id=$1", [old.id]);
      expect(await v("select public.worker_due()->'advice' v")).toBe(true);
    } else {
      await db.query("select public.fail_advice_job($1,$2)", [old.id, old.token]);
    }
    expect(await claim()).toBeNull();
    expect(await v("select public.worker_due()->'advice' v")).toBe(false);
    const reserved = () => v(`select status='failed' and window_start is not null
      and memory_snapshot is not null v from private.advice_jobs where id=$1`, [old.id]);
    expect(await reserved()).toBe(true);
    expect(await v(`select array_agg(attempts) v from private.advice_source_events
      where owner_id=$1 and processed_at is null`, [a])).toEqual([1, 1, 1]);
    await db.query("update private.advice_source_events set retry_at=now()-interval '1 second' where owner_id=$1", [a]);
    await db.exec("begin");
    try {
      await db.exec(`create function private.simulate_claim_error() returns trigger language plpgsql
        as $$begin raise exception 'TEST_REPLACEMENT_FAILED'; end$$;
        create trigger reject_replacement before insert on private.advice_jobs
        for each row execute function private.simulate_claim_error()`);
      await expect(claim()).rejects.toThrow("TEST_REPLACEMENT_FAILED");
    } finally {
      await db.exec("rollback");
    }
    expect(await reserved()).toBe(true);
    const next = (await claim())!;
    expect(next.id).not.toBe(old.id);
    expect(await v(`select status='failed' and window_start is null and memory_snapshot is null
      and runtime_snapshot is null and cardinality(event_ids)=3 v
      from private.advice_jobs where id=$1`, [old.id])).toBe(true);
    await expect(context(old)).rejects.toThrow("STALE_CONTEXT");
    await expect(finish(old)).rejects.toThrow("STALE_CONTEXT");
    expect(await claim()).toBeNull();
    await context(next);
    expect(await finish(next)).toBe(true);
    expect(await finish(next)).toBe(false);
  },
);
it("retries only leased events and acknowledges exactly the ten inputs of an evolved suggestion",async()=>{
  await ready();
  await notes(10);
  const failed=(await claim())!;
  await context(failed);
  await db.query("select public.fail_advice_job($1,$2)",[failed.id,failed.token]);
  expect(await v("select count(*)::int v from private.advice_source_events where owner_id=$1 and attempts=1 and processed_at is null",[a])).toBe(10);
  // The three remaining records are available, but are below the retry time
  // of the original ten. Put all thirteen back on one synthetic clock.
  await db.query("update private.advice_source_events set retry_at=now()-interval '1 second' where owner_id=$1",[a]);
  const retried=(await claim())!;
  expect((await context(retried)).emotions).toHaveLength(10);
  const params=[retried.id,retried.token];
  await db.query("select public.advice_job_enrichment($1,$2)",params);
  expect(await v("select public.publish_evolved_relationship_advice($1,$2,'give_space','短暂休息','今晚留一点时间给彼此。','{}') v",params)).toBe(true);
  expect(await v(`select bool_and((e.processed_at is not null)=(e.id=any(j.event_ids))) v
    from private.advice_source_events e join private.advice_jobs j on j.owner_id=e.owner_id
    where j.id=$1 and e.event_type='upsert'`,[retried.id])).toBe(true);
  expect(await v("select count(*)::int v from private.advice_source_events where owner_id=$1 and processed_at is null",[a])).toBe(3);
});
it("one protocol preserves unprocessed pages and checked no-output commits",async()=>{
  await ready();await notes(10);
  const j=(await claim())!;expect((await context(j)).emotions).toHaveLength(10);
  expect(await finish(j,{shouldSuggest:false,action:'none',tone:'gentle'})).toBe(false);
  expect(await v("select count(*)::int v from private.advice_source_events where owner_id=$1 and processed_at is null and event_type='upsert'",[a])).toBe(3);
  expect(await claim()).toBeNull();
  await db.query("update private.advice_jobs set window_start=window_start-interval '1 day' where id=$1",[j.id]);
  const next=(await claim())!;expect((await context(next)).emotions).toHaveLength(3);
  expect(await finish(next)).toBe(true);
});
it("the second task protocol and free-text publisher are retired",async()=>{
  await expect(v("select public.claim_enhanced_advice_job() v")).rejects.toThrow(/does not exist/);
  await expect(v("select public.enhanced_advice_context($1,$2) v",[crypto.randomUUID(),crypto.randomUUID()])).rejects.toThrow(/does not exist/);
  await expect(v("select public.publish_relationship_advice($1,$2,'private text','private text') v",[crypto.randomUUID(),crypto.randomUUID()])).rejects.toThrow(/does not exist/);
});
it("post-publish withdrawal invalidates derived context even after the completed job is purged", async () => {
  const j = await prepared();
  await finish(j);
  const id = await v<string>(
    "select id v from public.relationship_advice where source_user_id=$1",
    [a],
  );
  await db.query("delete from private.advice_jobs where id=$1", [
    j.id,
  ]);
  expect(
    await v(
      "select private.context_artifact_valid('relationship_advice',$1) v",
      [id],
    ),
  ).toBe(true);
  await consent(false);
  expect(
    await v(
      "select private.context_artifact_valid('relationship_advice',$1) v",
      [id],
    ),
  ).toBe(false);
});
it("finite templates cover every action/tone and contain no unique event or diagnosis", async () => {
  for (const action of ["offer_company", "give_space", "light_activity"])
    for (const tone of ["gentle", "brief"]) {
      const template = await v<{ title: string; body: string }>(
        "select private.advice_template($1,$2) v",
        [action, tone],
      );
      expect(template.title.length).toBeGreaterThan(0);
      expect(template.body.length).toBeLessThanOrEqual(500);
      expect(JSON.stringify(template)).not.toMatch(
        /周甲|七万|北极|健康|诊断|依恋|\d|刚才|今天|代表.*意愿/,
      );
    }
});
it("operator rollback restores versioned template content; ordinary feedback never activates a candidate", async () => {
  await db.exec(
    "insert into private.advice_policies(version,offline_pass,model_evaluated,reviewed_by,approved_at,evaluation_ref,templates) select 'approved-candidate',true,true,'synthetic-reviewer',now(),'synthetic-previously-reviewed',jsonb_set(templates,'{offer_company,gentle,title}','\"轻松相伴\"') from private.advice_policies where version='p4a-template-v1'",
  );
  await v(
    "select private.activate_advice_policy('approved-candidate','operator') v",
  );
  expect(
    (
      await v<{ title: string }>(
        "select private.advice_template('offer_company','gentle') v",
      )
    ).title,
  ).toBe("轻松相伴");
  await v(
    "select private.activate_advice_policy('p4a-template-v1','operator') v",
  );
  expect(
    (
      await v<{ title: string }>(
        "select private.advice_template('offer_company','gentle') v",
      )
    ).title,
  ).toBe("留一点轻松相伴的时间");
});
it("receiver feedback during generation invalidates even a no-output commit", async () => {
  const j = await prepared();
  const id = await v<string>(
    "insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice,created_at) values($1,$2,$3,'synthetic','synthetic',now()-interval '10 days') returning id v",
    [rid, a, b],
  );
  await as(b);
  await v("select public.submit_advice_feedback($1,'not_now') v", [id]);
  await expect(
    finish(j, { shouldSuggest: false, action: "none", tone: "gentle" }),
  ).rejects.toThrow("STALE_CONTEXT");
});
it("generic feedback changes the action, not the tone, and offensive pauses 14 days", async () => {
  for (let i = 0; i < 3; i++) {
    await root();
    const id = await v<string>(
      "insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice,created_at) values($1,$2,$3,'synthetic','synthetic',now()-interval '10 days') returning id v",
      [rid, a, b],
    );
    await as(b);
    await v(
      "select public.submit_advice_feedback($1,'not_helpful','too_generic') v",
      [id],
    );
  }
  await ready();
  const j = (await claim())!;
  expect((await context(j)).recipient_tone).toBe("gentle");
  await finish(j);
  const id = await v<string>(
    "select id v from public.relationship_advice where source_user_id=$1 and policy_version='p4a-template-v1'",
    [a],
  );
  expect(
    await v("select advice v from public.relationship_advice where id=$1", [
      id,
    ]),
  ).toBe("如果彼此方便，可以留一点轻松相伴的时间。先听听对方愿意分享的内容，也尊重不想聊的选择。");
  await as(b);
  await v(
    "select public.submit_advice_feedback($1,'not_helpful','offensive') v",
    [id],
  );
  await root();
  expect(
    await v(
      "select pause_until>now()+interval '13 days' v from private.advice_recipient_state where user_id=$1 and relationship_id=$2",
      [b, rid],
    ),
  ).toBe(true);
});
it("account deletion clears receiver feedback and new delivery state", async () => {
  const j = await prepared();
  await finish(j);
  const id = await v<string>(
    "select id v from public.relationship_advice where source_user_id=$1",
    [a],
  );
  await as(b);
  await v("select public.submit_advice_feedback($1,'not_now') v", [id]);
  await v("select public.request_account_deletion() v");
  await root();
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 day' where user_id=$1",
    [b],
  );
  await v("select public.execute_account_deletion($1) v", [b]);
  expect(await v("select count(*)::int v from private.advice_jobs where target_id=$1 or owner_id=$1", [b])).toBe(0);
  expect(
    await v(
      "select count(*)::int v from public.advice_feedback where user_id=$1",
      [b],
    ),
  ).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.advice_recipient_state where user_id=$1",
      [b],
    ),
  ).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.advice_deliveries where target_id=$1",
      [b],
    ),
  ).toBe(0);
});
it.each(["membership", "deletion"])(
  "post-publish %s invalidates advice for further AI reuse",
  async (kind) => {
    const j = await prepared();
    await finish(j);
    const id = await v<string>(
      "select id v from public.relationship_advice where source_user_id=$1",
      [a],
    );
    if (kind === "membership")
      await db.query(
        "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
        [rid, b],
      );
    else
      await db.query(
        "insert into public.deletion_requests(user_id,scheduled_at) values($1,now()+interval '7 days')",
        [b],
      );
    expect(
      await v(
        "select private.context_artifact_valid('relationship_advice',$1) v",
        [id],
      ),
    ).toBe(false);
  },
);
