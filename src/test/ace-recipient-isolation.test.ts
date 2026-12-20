import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const db = new PGlite();
const id = () => crypto.randomUUID();

type Rule = { id: string; content: string };
type Lease = { claimed: boolean; token: string; ace_playbook: Rule[] };

async function value<T>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

async function asUser(user: string) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [user]);
}

async function pair() {
  const a = id(),
    b = id(),
    rid = id();
  await db.exec("reset role");
  await db.query("insert into auth.users(id) values ($1),($2)", [a, b]);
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

async function claim(rid: string, sender: string, recipient: string) {
  await db.exec("reset role");
  const advice = await value<string>(
    "insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice) values($1,$2,$3,'synthetic','synthetic') returning id v",
    [rid, sender, recipient],
  );
  // Exercise the compatibility lease on an unsynced pre-165 vote.
  await db.query(
    "insert into public.advice_feedback(advice_id,user_id,feedback,policy_version) select id,target_user_id,'helpful',policy_version from public.relationship_advice where id=$1",
    [advice],
  );
  await asUser(recipient);
  const lease = await value<Lease>(
    "select public.claim_advice_feedback_evolution($1,$2) v",
    [advice, rid],
  );
  expect(lease.claimed).toBe(true);
  return { advice, recipient, ...lease };
}

async function finish(job: Awaited<ReturnType<typeof claim>>, content: string) {
  await db.exec("reset role; set role service_role");
  await db.query(
    "select public.finish_advice_feedback_evolution($1,$2,$3,$4::jsonb)",
    [
      job.advice,
      job.recipient,
      job.token,
      JSON.stringify([{ id: "ace_same", content }]),
    ],
  );
}

async function read(user: string, rid: string) {
  await asUser(user);
  const rules = await value<Rule[]>("select public.get_my_ace_playbook($1) v", [
    rid,
  ]);
  return rules.map((rule) => rule.content);
}

let legacy: Awaited<ReturnType<typeof pair>>;
let oldLease: Awaited<ReturnType<typeof claim>>;

beforeAll(async () => {
  await db.exec(
    "create role anon; create role authenticated; create role service_role bypassrls; create schema auth; create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}'); create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$; grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;",
  );
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file.startsWith("202612190149_")) {
      legacy = await pair();
      oldLease = await claim(legacy.rid, legacy.a, legacy.b);
      await db.exec("reset role");
      await db.query("select public.save_ace_playbook($1,$2::jsonb)", [
        legacy.rid,
        JSON.stringify([{ id: "ace_old", content: "unattributed" }]),
      ]);
    }
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 30000);

afterAll(async () => {
  await db.close();
});

it("isolates both directions even when recipients have the same rule id", async () => {
  const { a, b, rid } = await pair();
  await finish(await claim(rid, a, b), "B-only");
  expect(await read(b, rid)).toEqual(["B-only"]);
  expect.soft(await read(a, rid)).toEqual([]);
  await finish(await claim(rid, b, a), "A-only");
  expect(await read(a, rid)).toEqual(["A-only"]);
  expect.soft(await read(b, rid)).toEqual(["B-only"]);
  expect(await read(id(), rid)).toEqual([]);
});

it("drops unowned legacy state, retires old leases and preserves the original recipient's vote", async () => {
  const { a, b, rid } = legacy;
  expect(await read(a, rid)).toEqual([]);
  expect(await read(b, rid)).toEqual([]);
  await expect(finish(oldLease, "stale")).rejects.toThrow("STALE_CONTEXT");
  await asUser(a);
  expect(
    await value(
      "select count(*)::int v from public.advice_feedback where advice_id=$1",
      [oldLease.advice],
    ),
  ).toBe(0);
  await asUser(b);
  expect(
    await value(
      "select feedback v from public.advice_feedback where advice_id=$1",
      [oldLease.advice],
    ),
  ).toBe("helpful");
  const retry = await value<Lease>(
    "select public.claim_advice_feedback_evolution($1,$2) v",
    [oldLease.advice, rid],
  );
  expect(retry).toMatchObject({ claimed: true, ace_playbook: [] });
});

it("uses separate leases, preserves earlier state on failed replacement and denies a mismatched target", async () => {
  const { a, b, rid } = await pair();
  await finish(await claim(rid, a, b), "B-only");
  const forB = await claim(rid, a, b);
  const forA = await claim(rid, b, a);
  expect(forB.ace_playbook.map((rule) => rule.content)).toEqual(["B-only"]);
  expect(forA.ace_playbook).toEqual([]);
  await expect(finish({ ...forB, recipient: a }, "wrong")).rejects.toThrow(
    "STALE_CONTEXT",
  );
  await expect(finish(forB, " ")).rejects.toThrow("INVALID_PLAYBOOK");
  expect(await read(b, rid)).toEqual(["B-only"]);
  await finish(forA, "A-only");
  await finish(forB, "B-new");
  expect(await read(a, rid)).toEqual(["A-only"]);
  expect(await read(b, rid)).toEqual(["B-new"]);
});

it("makes pending deletion unreadable and removes only the departing recipient's rules", async () => {
  const { a, b, rid } = await pair();
  await finish(await claim(rid, a, b), "B-only");
  await finish(await claim(rid, b, a), "A-only");
  const forB = await claim(rid, a, b);
  await db.query("select public.request_account_deletion()");
  expect(await read(b, rid)).toEqual([]);
  await expect(finish(forB, "stale")).rejects.toThrow("STALE_CONTEXT");
  await db.exec("reset role");
  await db.query(
    "delete from public.relationship_members where relationship_id=$1 and user_id=$2",
    [rid, b],
  );
  expect(
    await value(
      "select array_agg(recipient_id) v from private.ace_advice_playbooks where relationship_id=$1",
      [rid],
    ),
  ).toEqual([a]);
});

it("erases the recipient's derived rules on account deletion", async () => {
  const { a, b, rid } = await pair();
  await finish(await claim(rid, a, b), "B-only");
  await asUser(b);
  await db.query("select public.request_account_deletion()");
  await db.exec("reset role");
  await db.query(
    "update public.deletion_requests set scheduled_at=now()-interval '1 day' where user_id=$1",
    [b],
  );
  await db.query("select public.execute_account_deletion($1)", [b]);
  expect(
    await value(
      "select count(*)::int v from private.ace_advice_playbooks where recipient_id=$1",
      [b],
    ),
  ).toBe(0);
});

it("exposes no raw table, unscoped RPC or helper to API roles", async () => {
  await db.exec("reset role");
  expect(
    await value(`select to_regprocedure('public.get_ace_playbook(uuid)') is null
    and to_regprocedure('public.save_ace_playbook(uuid,jsonb)') is null v`),
  ).toBe(true);
  for (const role of ["anon", "authenticated", "service_role"]) {
    const privileges = await value(
      `select jsonb_build_array(
      has_table_privilege($1,'private.ace_advice_playbooks','SELECT,INSERT,UPDATE,DELETE'),
      has_function_privilege($1,'private.recipient_playbook(uuid,uuid)','EXECUTE'),
      has_function_privilege($1,'public.get_my_ace_playbook(uuid)','EXECUTE'),
      has_function_privilege($1,'public.claim_advice_feedback_evolution(uuid,uuid)','EXECUTE'),
      has_function_privilege($1,'public.finish_advice_feedback_evolution(uuid,uuid,uuid,jsonb)','EXECUTE'),
      has_function_privilege($1,'public.advice_job_enrichment(uuid,uuid)','EXECUTE')
    ) v`,
      [role],
    );
    expect(privileges).toEqual([
      false,
      false,
      role === "authenticated",
      role === "authenticated",
      role === "service_role",
      role === "service_role",
    ]);
  }
});
it.each(["feedback-learning", "review-evidence"])("checks %s in an isolated transaction", async (name) => {
  await db.exec("reset role");
  await db.exec(readFileSync(`src/test/${name}.sql`, "utf8"));
});
