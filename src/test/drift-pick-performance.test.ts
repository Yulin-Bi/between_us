import { PGlite } from "@electric-sql/pglite";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";

const db = new PGlite();
const [picker, sender, deleting, eligible] = Array.from({ length: 4 }, () =>
  crypto.randomUUID(),
);
const migration = "202612150130_drift_pick.sql";
const sql = (name: string) =>
  readFileSync("supabase/migrations/" + name, "utf8");
const signature = () =>
  db.query(`select oid, proowner, proacl::text, proconfig::text, prosecdef,
    provolatile, prorettype from pg_proc
    where oid = 'public.drift_pick_bottle()'::regprocedure`);
async function asPicker() {
  await db.exec(`set local role authenticated;
    select set_config('request.jwt.claim.sub','${picker}',true)`);
}

beforeAll(async () => {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file >= migration) break;
    await db.exec(sql(file));
  }
  const original = (await signature()).rows;
  await db.exec(sql(migration));
  await db.exec(sql(migration));
  expect((await signature()).rows).toEqual(original);
  await db.exec(`
    set plan_cache_mode = force_generic_plan;
    insert into auth.users(id) values ('${picker}'), ('${sender}'), ('${deleting}');
  `);
}, 60_000);

beforeEach(async () => {
  await db.exec("begin");
});
afterEach(async () => {
  await db.exec("rollback");
});
afterAll(async () => {
  await db.close();
});

it("sorts a pool of wide bottles without spilling their contents to disk", async () => {
  await db.exec(`
    set local work_mem = '1MB';
    insert into public.drift_bottles(sender_id,sender_alias,mood,body)
      select '${sender}', '海边旅人', '平静', repeat('文',500)
      from generate_series(1,2000);
    analyze public.drift_bottles;
  `);
  await asPicker();
  type Explain = {
    "QUERY PLAN": { Plan: { "Temp Written Blocks": number } }[];
  };
  const result = await db.query<Explain>(
    "explain (analyze, buffers, timing off, format json) select public.drift_pick_bottle()",
  );
  expect(result.rows[0]["QUERY PLAN"][0].Plan["Temp Written Blocks"]).toBe(0);
  await db.exec("reset role");
  expect(
    (
      await db.query(`select count(*)::int as picked from public.drift_bottles
    where picker_id = '${picker}' and status = 'pending' and pick_id is not null`)
    ).rows,
  ).toEqual([{ picked: 1 }]);
}, 20_000);

it("filters self, non-floating and deleting senders and preserves the pickup contract", async () => {
  await db.exec(`
    insert into public.deletion_requests(user_id) values ('${deleting}');
    insert into public.drift_bottles(sender_id,sender_alias,mood,body,status) values
      ('${picker}','自己','平静','自己','floating'),
      ('${deleting}','注销中','平静','不可见','floating'),
      ('${sender}','过期','平静','已过期','expired');
    savepoint no_candidates;
  `);
  await asPicker();
  await expect(db.exec("select public.drift_pick_bottle()")).rejects.toThrow(
    "SEA_EMPTY",
  );
  await db.exec(`
    rollback to no_candidates;
    insert into public.drift_bottles(id,sender_id,sender_alias,mood,body)
      values ('${eligible}','${sender}','海边旅人','平静','唯一可取');
  `);
  await asPicker();
  const item = (
    await db.query<{ b: { pickedAt: number } }>(
      "select public.drift_pick_bottle() b",
    )
  ).rows[0].b;
  expect(item).toEqual({
    id: eligible,
    pickId: expect.any(String),
    mood: "平静",
    body: "唯一可取",
    alias: "海边旅人",
    status: "pending",
    createdAt: expect.any(Number),
    pickedAt: expect.any(Number),
    deadlineAt: item.pickedAt + 86_400_000,
  });
});

it("rechecks picker deletion after reconciling the user state", async () => {
  // Simulate a deletion becoming visible between the initial check and the draw.
  await db.exec(`
    insert into public.drift_bottles(sender_id,sender_alias,mood,body)
      values ('${sender}','海边旅人','平静','可取');
    create function pg_temp.request_during_reconcile() returns trigger
      language plpgsql as $$
    begin
      insert into public.deletion_requests(user_id) values (new.user_id);
      return new;
    end $$;
    create trigger test_request_during_reconcile after insert on public.drift_user_state
      for each row execute function pg_temp.request_during_reconcile();
  `);
  await asPicker();
  await expect(db.exec("select public.drift_pick_bottle()")).rejects.toThrow(
    "ACCOUNT_DELETING",
  );
});
