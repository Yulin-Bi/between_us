import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";

let db: PGlite;
const owner = crypto.randomUUID();
const peer = crypto.randomUUID();
const space = crypto.randomUUID();
const sql = (file: string) =>
  readFileSync("supabase/migrations/" + file, "utf8");

async function value<T = unknown>(expr: string, args: unknown[] = []) {
  const result = await db.query<{ v: T }>("select (" + expr + ") v", args);
  return result.rows[0].v;
}
const claim = () => value("public.claim_extraction_job()");
const sweep = () => value("public.maintain_memory_batch()");
const count = (where: string) =>
  value("select count(*)::int from private.memory_outbox where " + where);

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(sql(file));
    if (
      file === "202612150132_memory_queue_work.sql" ||
      file === "202612150134_memory_worker_due.sql" ||
      file === "202612150135_memory_wake.sql"
    )
      await db.exec(sql(file));
  }
  await db.exec(`
    insert into auth.users(id) values('${owner}'),('${peer}');
    insert into public.relationships(id,created_by,name,type)
      values('${space}','${owner}','pair','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${space}','${owner}'),('${space}','${peer}');
  `);
  for (const uid of [owner, peer]) {
    await value("set_config('request.jwt.claim.sub',$1,false)", [uid]);
    await value(
      "public.set_memory_consent('space_memory',true,$1,array['relationship_wish_cards'],'2000-01-01')",
      [space],
    );
  }
}, 30000);

beforeEach(async () => {
  await db.exec("begin");
});
afterEach(async () => {
  await db.exec("rollback");
});
afterAll(async () => {
  await db?.close();
});

// A missing source simulates an event that was valid at enqueue time.
// Keep all timestamps equal to make UUID tie breaking observable.
async function stale(first: number, last: number) {
  await db.query(
    `insert into private.memory_outbox(id,event_type,source_table,source_id,source_version,
       generation_key,authorization_snapshot,created_at)
     select lpad(i::text,32,'0')::uuid,'upsert','relationship_wish_cards',
       gen_random_uuid(),1,i::text,'{"scope_type":"shared"}','2025-01-01'
     from generate_series($1::int,$2::int) i`,
    [first, last],
  );
}

async function card() {
  const id = crypto.randomUUID();
  await db.query(
    `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content)
     values($1,$2,$3,$4,'weekend walk')`,
    [id, space, owner, peer],
  );
  return id;
}

it("coalesces committed shared inserts without sending source details", async () => {
  await db.exec("rollback");
  const notices: string[] = [];
  const stop = await db.listen("zhijian_memory_work", (payload) => {
    notices.push(payload);
  });
  try {
    await db.exec("begin");
    await stale(1, 3);
    await db.exec("rollback");
    expect(notices).toEqual([]);
    await db.exec("begin");
    await stale(1, 3);
    await stale(4, 5);
    expect(notices).toEqual([]);
    // Leave the test database clean after the real COMMIT.
    await db.exec(
      "delete from private.memory_outbox where generation_key in ('1','2','3','4','5'); commit",
    );
    await db.exec("select 1");
    expect(notices).toEqual([""]);
  } finally {
    await stop();
    await db.exec("begin");
  }
});

it("wakes on a new vector and a replacement ticket but not a lease", async () => {
  await db.exec("rollback");
  const notices: string[] = [];
  const stop = await db.listen("zhijian_memory_work", (payload) => {
    notices.push(payload);
  });
  const id = crypto.randomUUID();
  try {
    await db.query(
      `insert into private.memory_units(id,scope_type,owner_id,memory_type,content,confirmation_state,authorization_snapshot)
       values ($1,'personal',$2,'goal','synthetic','confirmed','{}')`,
      [id, owner],
    );
    expect(notices).toEqual([""]);
    await value("public.claim_vector_changes(null,1)");
    expect(notices).toEqual([""]);
    await db.query(
      `update private.vector_changes set available_at=clock_timestamp(),
       ticket=gen_random_uuid() where memory_id=$1`,
      [id],
    );
    expect(notices).toEqual(["", ""]);
  } finally {
    await stop();
    await db.query("delete from private.memory_units where id=$1", [id]);
    await db.exec("begin");
  }
});

it("exposes only the two queue flags to service workers without evaluating advice", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value("has_function_privilege($1,$2,'execute')", [
        role,
        "private.notify_memory_work()",
      ]),
    ).toBe(false);
    for (const rpc of ["memory_worker_due", "worker_due"]) {
      expect(
        await value("has_function_privilege($1,$2,'execute')", [
          role,
          "public." + rpc + "()",
        ]),
      ).toBe(role === "service_role");
    }
  }
  await db.exec(`
    create or replace function private.next_advice_candidate(p_limit integer,t timestamptz)
    returns table(subject uuid,space_id uuid,recipient uuid,since_at timestamptz,window_at timestamptz,
      events bigint[],sources jsonb) language plpgsql stable as $sentinel$
    begin raise exception 'unexpected advice scan'; end $sentinel$;
    set local role service_role;
  `);
  expect(await value("public.memory_worker_due()")).toEqual({
    extract: false,
    vectors: false,
  });
  await expect(value("public.worker_due()")).rejects.toThrow(
    "unexpected advice scan",
  );
});

it("keeps both polls in sync for deferred work, live leases and expired leases", async () => {
  async function check(extract: boolean, vectors: boolean) {
    const expected = { extract, vectors };
    expect(await value("public.memory_worker_due()")).toEqual(expected);
    expect(await value("public.worker_due()")).toMatchObject(expected);
  }
  await card();
  await check(true, false);
  await db.exec(`
    update private.memory_outbox set retry_at=now()+interval '1 hour';
    insert into private.memory_units(scope_type,owner_id,memory_type,content,confirmation_state,authorization_snapshot)
      values ('personal','${owner}','goal','synthetic','confirmed','{}');
  `);
  await check(false, true);
  await db.exec(`
    update private.vector_changes set available_at=now()+interval '1 hour';
    update private.memory_outbox set retry_at=now(),attempts=3;
  `);
  await check(false, false);
  await db.exec("update private.memory_outbox set attempts=0");
  expect(await claim()).toMatchObject({ id: expect.any(String) });
  await check(false, false);
  await db.exec("update private.memory_outbox set lease_until=now()");
  await check(true, false);
});

it("keeps sweep state private even for a role that bypasses RLS", async () => {
  expect(
    await value(
      "select relrowsecurity from pg_class where oid='private.memory_outbox_sweep'::regclass",
    ),
  ).toBe(true);
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value(
        "has_table_privilege($1,'private.memory_outbox_sweep','select,insert,update,delete')",
        [role],
      ),
    ).toBe(false);
    expect(
      await value(
        "has_function_privilege($1,'public.claim_extraction_job()','execute')",
        [role],
      ),
    ).toBe(role === "service_role");
  }
});

it("caps claim work, advances past retries, and checks a valid task after a full page", async () => {
  await stale(1, 34);
  await db.exec(`update private.memory_outbox set retry_at=now()+interval '1 day'
    where generation_key='1'`);
  const source = await card();
  expect(await claim()).toEqual({ skipped: 32 });
  expect(await count("status='cancelled'")).toBe(32);
  expect(await count("status='running'")).toBe(0);
  const job = await claim();
  expect(job).toEqual({ id: expect.any(String), token: expect.any(String) });
  expect(await count("generation_key='1' and status='pending'")).toBe(1);
  expect(await count("status='cancelled'")).toBe(33);
  expect(
    await count(`source_id='${source}' and status='running' and attempts=1`),
  ).toBe(1);
  expect(await claim()).toBeNull();
});

it.each([0, 31, 32])(
  "signals another pass only for a full page of %i stale events",
  async (n) => {
    await stale(1, n);
    expect(await claim()).toEqual(n === 32 ? { skipped: 32 } : null);
    expect(await count("status='cancelled'")).toBe(n);
    expect(await claim()).toBeNull();
  },
);

it.each(["claim", "context", "finish"])(
  "checks revocation before %s after a skipped page",
  async (step) => {
    await stale(1, 32);
    const source = await card();
    expect(await claim()).toEqual({ skipped: 32 });
    const revoke = () =>
      value(
        "public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'],now())",
        [space],
      );
    if (step === "claim") {
      await revoke();
      expect(await claim()).toBeNull();
      return;
    }
    const job = await value<{ id: string; token: string }>(
      "public.claim_extraction_job()",
    );
    const read = () =>
      value("public.extraction_job_context($1,$2)", [job.id, job.token]);
    if (step === "context") {
      await revoke();
      await expect(read()).rejects.toThrow("STALE_CONTEXT");
      return;
    }
    expect(await read()).toMatchObject({ root_id: source });
    await revoke();
    await expect(
      value("public.finish_extraction_job($1,$2,$3)", [
        job.id,
        job.token,
        {
          type: "shared_fact",
          concise_content: "weekend walk",
          factual_basis: [{ source_id: source, quote: "weekend walk" }],
        },
      ]),
    ).rejects.toThrow(/STALE_CONTEXT|FORBIDDEN/);
  },
);

it("continues expired leases in pages without reclaiming a live one", async () => {
  await stale(1, 66);
  await db.exec(`
    update private.memory_outbox set status='running',attempts=3,lease_token=gen_random_uuid(),
      lease_until=now()-interval '1 minute';
    update private.memory_outbox set lease_until=now()+interval '1 hour' where generation_key='66';
    update private.memory_outbox set attempts=2 where generation_key='65';
  `);
  for (const n of [32, 64]) {
    expect(await claim()).toEqual({ skipped: 32 });
    expect(await count("status='failed' and lease_token is null")).toBe(n);
  }
  expect(await claim()).toBeNull();
  expect(await count("generation_key='65' and status='cancelled'")).toBe(1);
  expect(await count("generation_key='66' and status='running'")).toBe(1);
});

it("visits the tail behind a valid page and wraps despite deletions, ties and new work", async () => {
  const source = await card();
  await stale(1, 97);
  await db.query(
    `update private.memory_outbox q set source_id=s.source_id,authorization_snapshot=s.authorization_snapshot
       from private.memory_outbox s where s.source_id=$1 and q.id<=lpad('32',32,'0')::uuid`,
    [source],
  );
  await db.query(
    "delete from private.memory_outbox where source_id=$1 and created_at>'2025-01-01'",
    [source],
  );
  await sweep();
  expect(await count("status='cancelled'")).toBe(0);
  // Delete the next full page including the marker. Append behind the
  // original end. A legacy event before the cursor must wait for wrap.
  await db.exec(
    `delete from private.memory_outbox where generation_key::int between 33 and 64`,
  );
  await stale(98, 145);
  await stale(0, 0);
  await db.exec(`update private.memory_outbox set authorization_snapshot='{"scope_type":"personal"}'
     where generation_key='0'`);
  await sweep();
  expect(await count("status='cancelled'")).toBe(32);
  await stale(146, 190);
  await sweep();
  expect(await count("status='cancelled'")).toBe(33);
  expect(await count("generation_key='97' and status='cancelled'")).toBe(1);
  expect(
    await value("not exists(select from private.memory_outbox_sweep)"),
  ).toBe(true);
  await sweep();
  expect(await count("generation_key='0' and status='cancelled'")).toBe(1);
  expect(await count("generation_key='98' and status='pending'")).toBe(1);
  await db.exec("delete from private.memory_outbox where status='pending'");
  await sweep();
  expect(
    await value("not exists(select from private.memory_outbox_sweep)"),
  ).toBe(true);
});

it("retains seven-day evidence, running lease proof and purge events", async () => {
  await stale(1, 5);
  await db.exec(`
    update private.memory_outbox set context_token=gen_random_uuid(),status='done';
    update private.memory_outbox set created_at=now()-interval '7 days' where generation_key='2';
    update private.memory_outbox set status='running' where generation_key='3';
    update private.memory_outbox set status='failed' where generation_key='4';
    update private.memory_outbox set status='cancelled' where generation_key='5';
    insert into private.memory_outbox(event_type,generation_key) values('purge','to-remove');
  `);
  await sweep();
  expect(await count("context_token is not null")).toBe(2);
  expect(await count("event_type='purge' and status='pending'")).toBe(1);
});
