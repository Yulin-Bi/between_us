import { spawn } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
const container = process.env.TEST_POSTGRES_CONTAINER || "supabase_db_about_us",
  database = `p4_validation_${Date.now()}`;
const lit = (x) => `'${String(x).replaceAll("'", "''")}'`;
function launch(app = "p4-test", db = database) {
  const child = spawn(
    "docker",
    [
      "exec",
      "-i",
      "-e",
      `PGAPPNAME=${app}`,
      container,
      "psql",
      "-X",
      "-q",
      "-A",
      "-t",
      "-v",
      "ON_ERROR_STOP=1",
      "-U",
      "postgres",
      "-d",
      db,
    ],
    { windowsHide: true },
  );
  let out = "",
    err = "";
  const listeners = new Set();
  child.stdout.on("data", (b) => {
    out += b;
    for (const f of listeners) f(out);
  });
  child.stderr.on("data", (b) => (err += b));
  const done = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      child.kill();
      reject(Error("Local PostgreSQL timeout"));
    }, 30000);
    child.on("error", (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      if (code === 0) resolve(out.trim());
      else reject(Error(err || out));
    });
  });
  return {
    child,
    done,
    barrier: () =>
      new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          listeners.delete(check);
          reject(Error("Missing barrier"));
        }, 10000);
        const check = (s) => {
          if (s.includes("HELD")) {
            clearTimeout(timer);
            listeners.delete(check);
            resolve();
          }
        };
        listeners.add(check);
        check(out);
      }),
  };
}
async function sql(text, app = "p4-test", db = database) {
  const p = launch(app, db);
  p.child.stdin.end(text);
  return p.done;
}
const scalar = async (text) => JSON.parse((await sql(text)) || "null");
const user = (uid, text) =>
  `begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(uid)};${text};commit;`;

async function fixture() {
  await sql(
    "update private.memory_consents set enabled=false where purpose='cross_user_advice';update private.advice_source_events set processed_at=now();update private.advice_jobs set status='invalid' where status='running';update private.advice_runtime set window_hour=extract(hour from clock_timestamp() at time zone 'Asia/Shanghai')::int,window_minutes=60",
  );
  const a = randomUUID(),
    b = randomUUID(),
    rid = randomUUID();
  await sql(
    `insert into auth.users(id) values(${lit(a)}),(${lit(b)});insert into public.relationships(id,created_by,name,type) values(${lit(rid)},${lit(a)},'synthetic','friend');insert into public.relationship_members(relationship_id,user_id) values(${lit(rid)},${lit(a)}),(${lit(rid)},${lit(b)});insert into private.profile_entries(owner_id,field,value) values(${lit(a)},'care','听我说完，再一起想办法');`,
  );
  await sql(
    user(
      a,
      `select public.set_advice_setting(${lit(rid)},true)`,
    ),
  );
  await sql(
    `update private.advice_setting_epochs set changed_at=now()-interval '5 days' where owner_id=${lit(a)} and relationship_id=${lit(rid)};update private.membership_epochs set changed_at=now()-interval '5 days' where relationship_id=${lit(rid)};update private.advice_runtime set introduced_at=now()-interval '5 days';insert into public.private_notes(owner_id,relationship_id,content,created_at) select ${lit(a)},${lit(rid)},'synthetic secret',clock_timestamp()-make_interval(days=>n%2) from generate_series(1,3) n;insert into private.advice_source_events(relationship_id,owner_id,source_id,revision,event_type) select relationship_id,owner_id,id,revision,'upsert' from public.private_notes where owner_id=${lit(a)} on conflict do nothing;`,
  );
  return { a, b, rid };
}
const claim = () => scalar("select public.claim_advice_job()");
async function prepared() {
  const f = await fixture();
  f.job = await claim();
  assert(f.job);
  await sql(
    `select public.advice_job_context(${lit(f.job.id)},${lit(f.job.token)})`,
  );
  return f;
}
const finish = (f) =>
  `select public.publish_relationship_advice(${lit(f.job.id)},${lit(f.job.token)},'{"shouldSuggest":true,"action":"offer_company","tone":"gentle"}')`;
async function hold(text) {
  const p = launch();
  p.child.stdin.write(`begin;${text};select 'HELD';\n`);
  await p.barrier();
  return p;
}
async function release(p) {
  p.child.stdin.end("commit;");
  await p.done;
}
async function waiting(app) {
  for (let i = 0; i < 100; i++) {
    if (
      await scalar(
        `select to_jsonb(count(*)::int) from pg_stat_activity where application_name=${lit(app)} and wait_event_type='Lock'`,
      )
    )
      return;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw Error("expected waiting transaction");
}
let created = false,
  passed = 0;
async function test(name, fn) {
  await fn();
  passed++;
  console.log("PASS " + name);
}
try {
  await sql(`create database ${database}`, "p4-bootstrap", "postgres");
  created = true;
  await sql(
    "do $$begin if not exists(select 1 from pg_roles where rolname='anon') then create role anon;end if;if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated;end if;if not exists(select 1 from pg_roles where rolname='service_role') then create role service_role bypassrls;end if;end$$;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;",
  );
  for (const file of readdirSync("supabase/migrations").sort())
    await sql(readFileSync("supabase/migrations/" + file, "utf8"));
  await test("agreements filter before paging, preserve equal timestamps, and respect RLS", async () => {
    const f = await fixture();
    await sql(`insert into public.negotiations(relationship_id,created_by,topic,status,created_at)
      select ${lit(f.rid)},${lit(f.a)},'synthetic agreement '||n,'AGREED','2026-11-01T00:00:00Z'
      from generate_series(1,42) as n`);
    const asUser = (owner) => `set role authenticated;set "request.jwt.claim.sub"=${lit(owner)};`;
    const list = (owner, filter, cursor) => scalar(`${asUser(owner)}select public.list_relationship_agreements(
      ${lit(f.rid)},${lit(filter)},${cursor ? `${lit(cursor.created_at)},${lit(cursor.origin)},${lit(cursor.id)}` : "null,null,null"},30);`);
    const first = await list(f.a, "done");
    const second = await list(f.a, "done", first.items.at(-1));
    assert.deepEqual(first.counts, { done: 42, ongoing: 0 });
    assert.equal(first.items.length, 30);
    assert.equal(second.items.length, 12);
    assert.equal(new Set([...first.items, ...second.items].map((item) => item.id)).size, 42);
    assert.equal((await list(f.a, "ongoing")).items.length, 0);
    assert.equal((await list(randomUUID(), "all")).items.length, 0);
  });
  await test("stale memo saves cannot reverse a concurrent completion", async () => {
    const f = await fixture();
    const id = randomUUID();
    await sql(`insert into public.personal_items(id,owner_id,kind,content) values(${lit(id)},${lit(f.a)},'todo','synthetic')`);
    const version = await scalar(`select to_jsonb(updated_at) from public.personal_items where id=${lit(id)}`);
    await sql(`set role authenticated;set "request.jwt.claim.sub"=${lit(f.a)};
      update public.personal_items set completed_at=now() where id=${lit(id)};
      update public.personal_items set content='stale' where id=${lit(id)} and updated_at=${lit(version)};`);
    assert.deepEqual(await scalar(`select jsonb_build_object('content',content,'done',completed_at is not null)
      from public.personal_items where id=${lit(id)}`), { content: "synthetic", done: true });
  });
  await test("concurrent workers claim one window exactly once", async () => {
    await fixture();
    const jobs = await Promise.all([claim(), claim()]);
    assert.equal(jobs.filter(Boolean).length, 1);
  });
  for (const kind of [
    "withdraw",
    "edit",
    "delete",
    "profile",
    "membership",
    "feedback",
  ])
    await test(`${kind} wins over a waiting publish`, async () => {
      const f = await prepared();
      let mutation;
      if (kind === "withdraw")
        mutation = `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.a)};select public.set_advice_setting(${lit(f.rid)},false)`;
      else if (kind === "edit")
        mutation = `update public.private_notes set content='changed' where owner_id=${lit(f.a)}`;
      else if (kind === "delete")
        mutation = `delete from public.private_notes where owner_id=${lit(f.a)}`;
      else if (kind === "profile")
        mutation = `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.a)};select public.set_personal_preference_analysis(false)`;
      else if (kind === "legacy")
        mutation = `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.a)};select public.set_advice_setting(${lit(f.rid)},false)`;
      else if (kind === "membership")
        mutation = `delete from public.relationship_members where relationship_id=${lit(f.rid)} and user_id=${lit(f.b)}`;
      else {
        const aid = randomUUID();
        await sql(
          `insert into public.relationship_advice(id,relationship_id,source_user_id,target_user_id,title,advice,created_at) values(${lit(aid)},${lit(f.rid)},${lit(f.a)},${lit(f.b)},'synthetic','synthetic',now()-interval '10 days')`,
        );
        mutation = `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.b)};select public.submit_advice_feedback(${lit(aid)},'not_now')`;
      }
      const p = await hold(mutation);
      const result = sql(finish(f), "p4-waiting").then(
        (value) => ({ value }),
        (error) => ({ error }),
      );
      await waiting("p4-waiting");
      await release(p);
      const output = await result;
      assert(output.error);
      assert.match(output.error.message, /STALE_CONTEXT/);
    });
  await test("concurrent finishes publish once and retain one dependency set", async () => {
    const f = await prepared();
    const output = await Promise.all([sql(finish(f)), sql(finish(f))]);
    assert.deepEqual(output.sort(), ["f", "t"]);
    assert.equal(
      await scalar(
        `select to_jsonb(count(*)::int) from public.relationship_advice where source_user_id=${lit(f.a)}`,
      ),
      1,
    );
  });
  await test("publish first then withdrawal invalidates the derived artifact", async () => {
    const f = await prepared(),
      p = await hold(finish(f));
    const withdrawn = sql(
      user(f.a, `select public.set_advice_setting(${lit(f.rid)},false)`),
      "p4-withdraw",
    );
    await waiting("p4-withdraw");
    await release(p);
    await withdrawn;
    assert.equal(
      await scalar(
        `select to_jsonb(bool_and(not c.context_allowed)) from private.context_artifacts c join public.relationship_advice a on a.id=c.artifact_id where a.source_user_id=${lit(f.a)} and c.artifact_kind='relationship_advice'`,
      ),
      true,
    );
  });
  console.log(`P4 PostgreSQL concurrency: ${passed} passed`);
} finally {
  // The only database removed is the unique disposable one created above.
  if (created && /^p4_validation_\d+$/.test(database))
    await sql(
      `drop database ${database} with (force)`,
      "p4-cleanup",
      "postgres",
    );
}
