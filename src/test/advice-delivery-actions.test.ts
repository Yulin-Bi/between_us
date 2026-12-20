import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";
import { changeAdvice } from "./consent-fixtures";

let db: PGlite;
const owner = crypto.randomUUID();
const recipient = crypto.randomUUID();
const space = crypto.randomUUID();
const checkIn = "gentle_check_in";

async function value<T>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0]?.v;
}

async function asUser(user: string) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [user]);
}

async function prepare() {
  await db.exec("reset role; set role service_role");
  const job = await value<{ id: string; token: string }>(
    "select public.claim_advice_job() v",
  );
  expect(job).toBeTruthy();
  const args = [job.id, job.token];
  await db.query("select public.advice_job_context($1,$2)", args);
  await db.query("select public.advice_job_enrichment($1,$2)", args);
  expect(
    await value("select public.check_advice_dispatch($1,$2) v", args),
  ).toBe(true);
  return args;
}

function publish(args: string[], action: string) {
  return value<boolean>(
    "select public.publish_evolved_relationship_advice($1,$2,$3,'title','body','{}') v",
    [...args, action],
  );
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
}, 30000);

beforeEach(async () => {
  // Backfill the older day's events explicitly. The insert trigger intentionally
  // ignores historical imports, while live events must span two local dates.
  await db.exec(`
    begin;
    insert into auth.users(id) values('${owner}'),('${recipient}');
    insert into public.relationships(id,created_by,name,type)
      values('${space}','${owner}','synthetic','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${space}','${owner}'),('${space}','${recipient}');
    update private.advice_runtime set introduced_at=now()-interval '5 days',
      window_hour=extract(hour from now() at time zone 'Asia/Shanghai')::int,
      window_minutes=60,min_interval_hours=48,repeat_days=7;
    update private.membership_epochs set changed_at=now()-interval '5 days';
    update private.advice_setting_epochs set changed_at=now()-interval '5 days';
    insert into public.private_notes(owner_id,relationship_id,content,created_at)
      select '${owner}','${space}','synthetic note '||i,now()-make_interval(days=>i%2)
      from generate_series(1,3)i;
    insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type)
      select relationship_id,owner_id,id,revision,'upsert' from public.private_notes
      where owner_id='${owner}' on conflict do nothing;
  `);
});

afterEach(async () => {
  await db.exec("rollback");
});

afterAll(async () => {
  await db?.close();
});

it.each(["offer_company", "give_space", "light_activity", checkIn])(
  "publishes %s exactly once and lets only the recipient accept it",
  async (action) => {
    const args = await prepare();
    expect(await publish(args, action)).toBe(true);
    expect(await publish(args, action)).toBe(false);
    await db.exec("reset role");
    const { rows } = await db.query<{ advice_id: string; action: string }>(
      `select d.advice_id, d.action from private.advice_deliveries d
         join private.advice_jobs j on j.result_id=d.advice_id
        where j.id=$1 and j.status='done' and d.owner_id=$2 and d.target_id=$3`,
      [args[0], owner, recipient],
    );
    expect(rows).toEqual([{ advice_id: expect.any(String), action }]);
    const id = rows[0].advice_id;
    await asUser(owner);
    expect(
      await value("select count(*)::int v from public.relationship_advice"),
    ).toBe(0);
    await db.query("select public.accept_advice($1)", [id]);
    await asUser(recipient);
    const accepted =
      "select accepted and is_read v from public.relationship_advice where id=$1";
    expect(await value(accepted, [id])).toBe(false);
    await db.query("select public.accept_advice($1)", [id]);
    expect(await value(accepted, [id])).toBe(true);
  },
);

it.each(["none", checkIn])(
  "acknowledges %s without sending when skipped or already delivered three days ago",
  async (action) => {
    if (action === checkIn) {
      await db.query(
        `with prior as (
           insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,
                                                  title,advice,created_at)
           values($1,$2,$3,'prior','body',now()-interval '3 days') returning *
         )
         insert into private.advice_deliveries(advice_id,owner_id,target_id,relationship_id,action,delivered_at)
         select id,source_user_id,target_user_id,relationship_id,$4,created_at from prior`,
        [space, owner, recipient, action],
      );
    }
    const args = await prepare();
    const choices = await value<string[]>(
      "select public.advice_job_context($1,$2)->'allowed_actions' v",
      args,
    );
    expect(choices.includes(checkIn)).toBe(action !== checkIn);
    expect(choices).toContain("give_space");
    expect(await publish(args, action)).toBe(false);
    await db.exec("reset role");
    expect(
      await value(
        `select status='done' and result_id is null and
         (select count(*) from private.advice_source_events where processed_at is not null)=3 and
         (select count(*) from public.relationship_advice)=$2 and
         (select count(*) from private.advice_deliveries)=$2 v
       from private.advice_jobs where id=$1`,
        [args[0], action === "none" ? 0 : 1],
      ),
    ).toBe(true);
  },
);

it("keeps invalid actions out of the service RPC", async () => {
  await expect(publish(await prepare(), "unknown")).rejects.toThrow(
    "INVALID_SIGNAL",
  );
});

it("honors the failed job's backoff and delivers a check-in on a fresh lease", async () => {
  const failed = await prepare();
  await db.query("select public.fail_advice_job($1,$2)", failed);
  expect(await value("select public.claim_advice_job() v")).toBeNull();
  await db.exec("reset role");
  expect(
    await value(
      `select count(*)::int v from private.advice_source_events
      where owner_id=$1 and attempts=1 and processed_at is null
        and retry_at >= now()+interval '5 minutes'`,
      [owner],
    ),
  ).toBe(3);
  await db.query(
    "update private.advice_source_events set retry_at=now() where owner_id=$1",
    [owner],
  );
  const retried = await prepare();
  expect(retried[0]).not.toBe(failed[0]);
  expect(await publish(retried, checkIn)).toBe(true);
  await expect(publish(failed, checkIn)).rejects.toThrow("STALE_CONTEXT");
});

it.each(["none", "unknown"])(
  "never stores %s as a delivered action",
  async (action) => {
    expect(await publish(await prepare(), checkIn)).toBe(true);
    await db.exec("reset role");
    await expect(
      db.query("update private.advice_deliveries set action=$1", [action]),
    ).rejects.toMatchObject({
      code: "23514",
      constraint: "advice_deliveries_action_check",
    });
  },
);

it("keeps the publication RPC restricted to the worker", async () => {
  const args = await prepare();
  await asUser(recipient);
  await expect(publish(args, checkIn)).rejects.toMatchObject({ code: "42501" });
});

it("rejects a check-in after the source owner withdraws permission", async () => {
  const args = await prepare();
  await asUser(owner);
  await changeAdvice(db, space, false);
  await db.exec("reset role; set role service_role");
  await expect(publish(args, checkIn)).rejects.toThrow("STALE_CONTEXT");
});
