import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";

let db: PGlite;
let owner: string, peer: string, rid: string;
type Claim = { claimed: boolean; status: string; mode: string; token: string };
type Context = {
  confirmed_memories: { id: string; field: string; content: string }[];
  history: { role: string; content: string }[];
};
async function root() {
  await db.exec("reset role");
}
it("向量任务只允许所属用户领取，旧票据不能确认后续编辑", async () => {
  await root();
  const user = crypto.randomUUID();
  const other = crypto.randomUUID();
  const claim = (uid: string) =>
    v<{ id: string; ticket: string }[]>(
      "select public.claim_vector_changes($1,32) v",
      [uid],
    );
  await db.exec("begin");
  try {
    await db.query("insert into auth.users(id) values($1),($2)", [user, other]);
    const id = await v<string>(
      `insert into private.memory_units(scope_type,owner_id,memory_type,content,
        confirmation_state,lifecycle_state,authorization_snapshot)
       values('personal',$1,'pattern','fixture','confirmed','active','{}') returning id v`,
      [user],
    );
    expect(await claim(other)).toEqual([]);
    const [first] = await claim(user);
    expect(first.id).toBe(id);
    expect(await claim(user)).toEqual([]);
    await db.query("update private.memory_units set version=version+1 where id=$1", [id]);
    const ack = (ticket: string) =>
      v<number>("select public.ack_vector_changes(array[$1::uuid]) v", [ticket]);
    expect(await ack(first.ticket)).toBe(0);
    const [next] = await claim(user);
    expect(next.id).toBe(id);
    expect(next.ticket).not.toBe(first.ticket);
    expect(await ack(next.ticket)).toBe(1);
    expect(await claim(user)).toEqual([]);
  } finally {
    await db.exec("rollback");
  }
});
async function as(uid = owner) {
  await root();
  await db.exec("set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [uid]);
}
async function v<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}
async function fixture(enabled = true) {
  await root();
  owner = crypto.randomUUID();
  peer = crypto.randomUUID();
  await db.query("insert into auth.users(id) values($1),($2)", [owner, peer]);
  // These P2 fixtures exercise manual preferences independently of P3 defaults.
  await db.query(
    "delete from public.ai_permissions where owner_id=any($1::uuid[])",
    [[owner, peer]],
  );
  await db.query(
    "update private.memory_consents set enabled=false,is_default=false where owner_id=any($1::uuid[]) and purpose='source_memory'",
    [[owner, peer]],
  );
  await as();
  rid = (
    await v<{ id: string }>(
      `select public.relationship_action('create','{"name":"synthetic","type":"friend"}') v`,
    )
  ).id;
  await v("select public.set_personal_preference_analysis($1) v", [enabled]);
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    {
      care: "先听我说",
      conflict: "暂停片刻",
      tone: "简洁",
      avoid: "不要说教",
      focus: "规律休息",
    },
  ]);
  await root();
  await db.query(
    "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
    [rid, peer],
  );
  await db.query(
    "update private.memory_consents set enabled=false,is_default=false where relationship_id=$1 and purpose='space_memory'",
    [rid],
  );
}
async function begin(
  id = crypto.randomUUID(),
  thread: string | null = null,
  message = "synthetic question",
) {
  await as();
  return {
    id,
    claim: await v<Claim>("select public.begin_chat_request($1,$2,$3,$4) v", [
      id,
      rid,
      thread,
      message,
    ]),
  };
}
async function context(req: { id: string; claim: Claim }) {
  await root();
  return v<Context>("select public.chat_request_context($1,$2,$3) v", [
    owner,
    req.id,
    req.claim.token,
  ]);
}
async function finish(
  req: { id: string; claim: Claim },
  text = "synthetic answer",
) {
  await root();
  return v<{
    status: string;
    threadId: string;
    answer: string;
    userMessageId: string;
    assistantMessageId: string;
  }>("select public.finish_chat_request($1,$2,$3,'synthetic question',$4) v", [
    owner,
    req.id,
    req.claim.token,
    text,
  ]);
}
async function status(id: string) {
  await as();
  return v<{ status: string; answer?: string }>(
    "select public.chat_request_status($1,$2) v",
    [id, rid],
  );
}
async function nextBudget() {
  await root();
  await db.query("delete from private.ai_usage where user_id=$1", [owner]);
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("off grant never enters the memory-body branch; original chat still commits", async () => {
  await fixture(false);
  await root();
  await db.exec(
    `begin;alter table private.memory_units rename to unavailable_memory_bodies;`,
  );
  try {
    expect(
      await v(
        "select private.capture_personal_memory($1,$2,'personal_chat',now()+interval '1 minute') v",
        [owner, rid],
      ),
    ).toEqual({ snapshot_id: null, memories: [] });
  } finally {
    await db.exec("rollback");
  }
  const request = await begin();
  expect(request.claim.mode).toBe("stream");
  expect((await context(request)).confirmed_memories).toEqual([]);
  expect((await finish(request)).status).toBe("completed");
});
it("only this owner's confirmed questionnaire entries enter chat; request replays do not charge or expose lease", async () => {
  await fixture();
  await as(peer);
  await v("select public.set_personal_preference_analysis(true) v");
  await v("select public.save_personal_preference_answers($1,0,true) v", [
    { care: "PEER SECRET" },
  ]);
  const request = await begin();
  expect(request.claim.mode).toBe("buffered");
  const ctx = await context(request);
  expect(ctx.confirmed_memories).toHaveLength(5);
  expect(JSON.stringify(ctx)).not.toContain("PEER SECRET");
  const second = await begin(request.id);
  expect(second.claim).toMatchObject({ claimed: false, status: "running" });
  expect(second.claim.token).toBeUndefined();
  await root();
  expect(
    await v(
      "select count(*)::int v from private.chat_requests where owner_id=$1",
      [owner],
    ),
  ).toBe(1);
  expect(
    await v("select count(*)::int v from private.ai_usage where user_id=$1", [
      owner,
    ]),
  ).toBe(0);
});
it("same key cannot be rebound to changed text, thread or space; status is owner/space authenticated", async () => {
  await fixture();
  const request = await begin();
  await expect(begin(request.id, null, "changed")).rejects.toThrow(
    "REQUEST_MISMATCH",
  );
  await as();
  const other = (
    await v<{ id: string }>(
      `select public.relationship_action('create','{"name":"other","type":"friend"}') v`,
    )
  ).id;
  await expect(
    v("select public.chat_request_status($1,$2) v", [request.id, other]),
  ).rejects.toThrow("FORBIDDEN");
  await as(peer);
  expect(
    await v("select public.chat_request_status($1,$2) v", [request.id, rid]),
  ).toEqual({ status: "missing" });
  await expect(
    v("select public.chat_request_context($1,$2,$3) v", [
      owner,
      request.id,
      request.claim.token,
    ]),
  ).rejects.toThrow();
});
it("commit is idempotent and a lost done can recover the newly created thread and exact message IDs", async () => {
  await fixture();
  const request = await begin();
  const first = await finish(request);
  expect(await finish(request)).toEqual(first);
  expect(await status(request.id)).toMatchObject(first);
  const replay = await begin(request.id);
  expect(replay.claim).toMatchObject({
    claimed: false,
    status: "completed",
    threadId: first.threadId,
  });
  await root();
  expect(
    await v(
      "select count(*)::int v from public.agent_messages where owner_id=$1",
      [owner],
    ),
  ).toBe(2);
});
it.each(["edit", "revoke-reopen", "forget", "membership", "grace"])(
  "%s during generation blocks the old memory commit",
  async (action) => {
    await fixture();
    const request = await begin();
    const ctx = await context(request);
    await as();
    if (action === "edit")
      await v("select public.save_personal_preference_answers($1,1,true) v", [
        { care: "changed" },
      ]);
    if (action === "revoke-reopen") {
      await v("select public.set_personal_preference_analysis(false) v");
      await v("select public.set_personal_preference_analysis(true) v");
    }
    if (action === "forget")
      await v("select public.manage_memory($1,'forget') v", [
        ctx.confirmed_memories[0].id,
      ]);
    if (action === "membership") {
      await root();
      await db.query(
        "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
        [rid, peer],
      );
      await db.query(
        "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
        [rid, peer],
      );
    }
    if (action === "grace")
      await v("select public.request_account_deletion() v");
    await expect(finish(request)).rejects.toThrow(/STALE_CONTEXT|FORBIDDEN/);
    await root();
    expect(
      await v(
        "select count(*)::int v from public.agent_messages where owner_id=$1",
        [owner],
      ),
    ).toBe(0);
  },
);
it("withdrawal invalidates memory-derived history and descendants without deleting historical display", async () => {
  await fixture();
  const first = await begin();
  const result = await finish(first);
  await as();
  await v("select public.set_personal_preference_analysis(false) v");
  await nextBudget();
  const next = await begin(undefined, result.threadId);
  expect((await context(next)).history.map((x) => x.role)).toEqual(["user"]);
  await finish(next, "unrelated answer");
  await root();
  expect(
    await v(
      "select count(*)::int v from public.agent_messages where owner_id=$1",
      [owner],
    ),
  ).toBe(4);
  expect(
    await v("select private.context_artifact_valid('agent_message',$1) v", [
      result.assistantMessageId,
    ]),
  ).toBe(false);
});
it("cancel before commit prevents writes; cancel after commit returns the saved result", async () => {
  await fixture();
  const first = await begin();
  await as();
  expect(
    await v("select public.cancel_chat_request($1,$2) v", [first.id, rid]),
  ).toMatchObject({ status: "cancelled" });
  await expect(finish(first)).rejects.toThrow();
  expect((await begin(first.id)).claim).toMatchObject({
    claimed: false,
    status: "cancelled",
  });
  await nextBudget();
  const second = await begin();
  const result = await finish(second);
  await as();
  expect(
    await v("select public.cancel_chat_request($1,$2) v", [second.id, rid]),
  ).toMatchObject(result);
});
it("a cancellation arriving before claim reserves the key without charging", async () => {
  await fixture();
  const id = crypto.randomUUID();
  await as();
  expect(
    await v("select public.cancel_chat_request($1,$2) v", [id, rid]),
  ).toMatchObject({ status: "cancelled" });
  expect((await begin(id)).claim).toMatchObject({
    status: "cancelled",
    claimed: false,
  });
  await root();
  expect(
    await v("select count(*)::int v from private.ai_usage where user_id=$1", [
      owner,
    ]),
  ).toBe(0);
});
it("expired leases cannot be resumed or regenerated with the same ID", async () => {
  await fixture();
  const request = await begin();
  await root();
  await db.query(
    "update private.chat_requests set lease_until=now()-interval '1 second' where owner_id=$1",
    [owner],
  );
  expect(await status(request.id)).toMatchObject({
    status: "failed",
    code: "REQUEST_EXPIRED",
  });
  await expect(finish(request)).rejects.toThrow();
  expect((await begin(request.id)).claim.claimed).toBe(false);
});
it("deleted threads cannot be resurrected through result recovery", async () => {
  await fixture();
  const request = await begin();
  const result = await finish(request);
  await as();
  await db.query("select public.delete_chat_thread($1,$2)", [
    rid,
    result.threadId,
  ]);
  expect(await status(request.id)).toMatchObject({ status: "unavailable" });
  expect((await begin(request.id)).claim.claimed).toBe(false);
});
it("service callers cannot forge a chat snapshot or read private ledgers", async () => {
  await fixture();
  const request = await begin();
  await root();
  await db.exec("set role service_role");
  await expect(
    db.query("select * from private.chat_requests"),
  ).rejects.toThrow();
  await expect(
    db.query("select public.save_chat_with_context(gen_random_uuid(),'x','y')"),
  ).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query("select public.begin_chat_request($1,$2,null,'x')", [
      request.id,
      rid,
    ]),
  ).rejects.toThrow();
});
it("private erasure makes a completed reply unavailable and never regenerates its request ID", async () => {
  await fixture();
  const request = await begin();
  await finish(request);
  await as();
  await v("select public.erase_private_data() v");
  expect(await status(request.id)).toMatchObject({ status: "unavailable" });
  expect((await begin(request.id)).claim.claimed).toBe(false);
});
it("formal account deletion removes request ledgers and preference snapshots", async () => {
  await fixture();
  const request = await begin();
  await finish(request);
  await as();
  await v("select public.request_account_deletion() v");
  await root();
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 second' where user_id=$1",
    [owner],
  );
  await v("select public.execute_account_deletion($1) v", [owner]);
  expect(
    await v(
      "select count(*)::int v from private.chat_requests where owner_id=$1",
      [owner],
    ),
  ).toBe(0);
  expect(
    await v(
      "select count(*)::int v from private.memory_context_snapshots where owner_id=$1",
      [owner],
    ),
  ).toBe(0);
});
it("successful memory-derived reviews acquire dependencies and an invalid previous letter is excluded", async () => {
  await fixture();
  await root();
  await db.query(
    "insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled) values($1,'memo',true,true)",
    [owner],
  );
  const job = (
    await db.query<{ id: string; token: string }>(
      `insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until)
    values($1,'memo',1,now()-interval '7 days',now()+interval '1 minute','running',gen_random_uuid(),now()+interval '5 minutes') returning id,lease_token token`,
      [owner],
    )
  ).rows[0];
  await db.query(
    "insert into public.personal_items(owner_id,kind,content) values($1,'memo','synthetic cycle')",
    [owner],
  );
  await v("select public.review_job_context($1,$2) v", [job.id, job.token]);
  await v("select public.finish_review_job($1,$2,$3,1,'{}') v", [
    job.id,
    job.token,
    { title: "synthetic", summary: "synthetic", advice: "synthetic" },
  ]);
  const review = await v<string>(
    "select id v from public.personal_reviews where job_id=$1",
    [job.id],
  );
  expect(
    await v("select private.context_artifact_valid('personal_review',$1) v", [
      review,
    ]),
  ).toBe(true);
  expect(
    await v(
      "select count(*)::int v from private.context_dependencies where artifact_id=$1 and dependency_kind='memory'",
      [review],
    ),
  ).toBe(3);
  await as();
  await v("select public.set_personal_preference_analysis(false) v");
  await root();
  expect(
    await v("select private.context_artifact_valid('personal_review',$1) v", [
      review,
    ]),
  ).toBe(false);
  const next = (
    await db.query<{ id: string; token: string }>(
      `insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until)
    select owner_id,scope,permission_version,period_end,period_end+interval '7 days','running',gen_random_uuid(),now()+interval '5 minutes' from public.review_jobs where id=$1 returning id,lease_token token`,
      [job.id],
    )
  ).rows[0];
  const ctx = await v<{
    previous_review: unknown;
    confirmed_memories: unknown[];
  }>("select public.review_job_context($1,$2) v", [next.id, next.token]);
  expect(ctx.previous_review).toBeNull();
  expect(ctx.confirmed_memories).toEqual([]);
  expect(
    await v(
      "select count(*)::int v from public.personal_reviews where job_id=$1",
      [job.id],
    ),
  ).toBe(1);
});

it.each(["memo", "emotion"])(
  "%s review selects relevant confirmed fields and rejects a changed preference at commit",
  async (scope) => {
    await fixture();
    await root();
    await db.query(
      "insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled) values($1,$2,true,true)",
      [owner, scope],
    );
    const job = (
      await db.query<{ id: string; token: string }>(
        `insert into public.review_jobs(owner_id,scope,permission_version,period_start,period_end,status,lease_token,lease_until)
    values($1,$2,1,now()-interval '7 days',now()+interval '1 minute','running',gen_random_uuid(),now()+interval '5 minutes') returning id,lease_token token`,
        [owner, scope],
      )
    ).rows[0];
    if (scope === "memo")
      await db.query(
        "insert into public.personal_items(owner_id,kind,content) values($1,'memo','synthetic cycle')",
        [owner],
      );
    else
      await db.query(
        "insert into public.private_notes(owner_id,relationship_id,content) values($1,$2,'synthetic cycle')",
        [owner, rid],
      );
    const ctx = await v<Context & { records: unknown[] }>(
      "select public.review_job_context($1,$2) v",
      [job.id, job.token],
    );
    expect(ctx.records).toHaveLength(1);
    expect(ctx.confirmed_memories.map((x) => x.field).sort()).toEqual(
      (scope === "memo"
        ? ["focus", "tone", "avoid"]
        : ["care", "tone", "avoid"]
      ).sort(),
    );
    await as();
    await v("select public.set_personal_preference_analysis(false) v");
    await root();
    await expect(
      v("select public.finish_review_job($1,$2,$3,1,$4) v", [
        job.id,
        job.token,
        { title: "synthetic", summary: "synthetic", advice: "synthetic" },
        scope === "memo" ? [] : [rid],
      ]),
    ).rejects.toThrow("STALE_CONTEXT");
  },
);
