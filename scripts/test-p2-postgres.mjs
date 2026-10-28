import { spawn } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";

// No production credentials, ports or database names are accepted.
const container = "between-p2-validation",
  database = `p2_validation_${Date.now()}`;
const lit = (x) => `'${String(x).replaceAll("'", "''")}'`;
function launch(db = database, application = "p2-test") {
  const child = spawn(
    "docker",
    [
      "exec",
      "-i",
      "-e",
      `PGAPPNAME=${application}`,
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
    for (const fn of listeners) fn(out);
  });
  child.stderr.on("data", (b) => (err += b));
  const done = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      child.kill();
      reject(Error("Local PostgreSQL test timed out"));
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
    waitFor(marker) {
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          listeners.delete(check);
          reject(Error(`Missing barrier: ${marker}`));
        }, 10000);
        const check = (s) => {
          if (s.includes(marker)) {
            clearTimeout(timer);
            listeners.delete(check);
            resolve();
          }
        };
        listeners.add(check);
        check(out);
      });
    },
  };
}
async function sql(text, application = "p2-test", db = database) {
  const p = launch(db, application);
  p.child.stdin.end(text);
  return p.done;
}
const scalar = async (text) => JSON.parse(await sql(text));
const user = (id, text) =>
  `begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(id)};${text};commit;`;
async function fixture() {
  const owner = randomUUID(),
    rid = randomUUID(),
    id = randomUUID();
  await sql(
    `insert into auth.users(id) values(${lit(owner)});insert into public.relationships(id,name,type,created_by) values(${lit(rid)},'synthetic','friend',${lit(owner)});insert into public.relationship_members(relationship_id,user_id) values(${lit(rid)},${lit(owner)});`,
  );
  await sql(
    user(
      owner,
      `select public.save_personal_preferences('{"tone":"synthetic concise"}',true,0)`,
    ),
  );
  return { owner, rid, id };
}
const begin = (f) =>
  user(
    f.owner,
    `select public.begin_chat_request(${lit(f.id)},${lit(f.rid)},null,'synthetic question')`,
  );
const finish = (f) =>
  `select public.finish_chat_request(${lit(f.owner)},${lit(f.id)},${lit(f.token)},'synthetic question','synthetic answer')`;
const cancel = (f) =>
  user(
    f.owner,
    `select public.cancel_chat_request(${lit(f.id)},${lit(f.rid)})`,
  );
async function claimed() {
  const f = await fixture();
  f.token = JSON.parse(await sql(begin(f))).token;
  return f;
}
async function waitForLock(app) {
  for (let n = 0; n < 100; n++) {
    if (
      await scalar(
        `select to_jsonb(count(*)::int) from pg_stat_activity where application_name=${lit(app)} and wait_event_type='Lock'`,
      )
    )
      return;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw Error(`Competing transaction did not wait: ${app}`);
}
async function held(text) {
  const p = launch();
  p.child.stdin.write(`begin;${text};select 'HELD';\n`);
  await p.waitFor("HELD");
  return p;
}
async function release(p) {
  p.child.stdin.end("commit;");
  await p.done;
}
async function losesTo(f, mutation) {
  const p = await held(mutation);
  const pending = sql(finish(f), "p2-waiting-finish");
  // Attach rejection handling immediately; failure is expected after the barrier.
  const outcome = pending.then(
    (value) => ({ value }),
    (error) => ({ error }),
  );
  await waitForLock("p2-waiting-finish");
  await release(p);
  const result = await outcome;
  assert(result.error);
  assert.match(result.error.message, /STALE_CONTEXT|FORBIDDEN/);
  assert.equal(
    await scalar(
      `select to_jsonb(count(*)::int) from public.agent_messages where owner_id=${lit(f.owner)}`,
    ),
    0,
  );
}
let created = false,
  passed = 0;
async function test(name, fn) {
  await fn();
  passed++;
  console.log(`PASS ${name}`);
}
try {
  await sql(`create database ${database}`, "p2-bootstrap", "postgres");
  created = true;
  await sql(`do $$begin if not exists(select 1 from pg_roles where rolname='anon') then create role anon;end if;if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated;end if;if not exists(select 1 from pg_roles where rolname='service_role') then create role service_role bypassrls;end if;end$$;
    create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`);
  for (const file of readdirSync("supabase/migrations").sort())
    await sql(readFileSync(`supabase/migrations/${file}`, "utf8"));
  await test("simultaneous identical request claims charge once and return one lease", async () => {
    const f = await fixture(),
      p = await held(
        begin(f)
          .replace(/^begin;/, "")
          .replace(/;commit;$/, ""),
      );
    const second = sql(begin(f), "p2-waiting-claim");
    await waitForLock("p2-waiting-claim");
    await release(p);
    assert.equal(JSON.parse(await second).claimed, false);
    assert.equal(
      await scalar(
        `select to_jsonb(calls) from private.ai_usage where user_id=${lit(f.owner)}`,
      ),
      1,
    );
  });
  await test("withdrawal committed before finish blocks old preference output", async () => {
    const f = await claimed();
    await losesTo(
      f,
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.set_personal_preference_analysis(false)`,
    );
  });
  await test("source edit committed before finish blocks old preference output", async () => {
    const f = await claimed();
    await losesTo(
      f,
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.save_personal_preference_answers('{"tone":"changed synthetic"}',1,true)`,
    );
  });
  await test("cancel committed before finish blocks output", async () => {
    const f = await claimed();
    await losesTo(
      f,
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.cancel_chat_request(${lit(f.id)},${lit(f.rid)})`,
    );
  });
  await test("cancel arriving before the initial claim reserves the key and prevents a late charge", async () => {
    const f = await fixture(),
      p = await held(
        `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.cancel_chat_request(${lit(f.id)},${lit(f.rid)})`,
      );
    const pending = sql(begin(f), "p2-waiting-initial");
    await waitForLock("p2-waiting-initial");
    await release(p);
    const state = JSON.parse(await pending);
    assert.equal(state.claimed, false);
    assert.equal(state.status, "cancelled");
    assert.equal(
      await scalar(
        `select to_jsonb(count(*)::int) from private.ai_usage where user_id=${lit(f.owner)}`,
      ),
      0,
    );
  });
  await test("finish committed before cancellation remains completed and recoverable", async () => {
    const f = await claimed(),
      p = await held(finish(f));
    const pending = sql(cancel(f), "p2-waiting-cancel");
    await waitForLock("p2-waiting-cancel");
    await release(p);
    const state = JSON.parse(await pending);
    assert.equal(state.status, "completed");
    assert.equal(state.answer, "synthetic answer");
      const legacy=JSON.parse(await sql(user(f.owner,`select public.legacy_chat_context_history(${lit(f.rid)},${lit(state.threadId)})`)));
      assert.deepEqual(legacy.messages.map(x=>x.role),["user"]);
  });
  await test("finish committed before withdrawal remains history while its future context is invalid", async () => {
    const f = await claimed(),
      p = await held(finish(f));
    const pending = sql(
      user(f.owner, `select public.set_personal_preference_analysis(false)`),
      "p2-waiting-revoke",
    );
    await waitForLock("p2-waiting-revoke");
    await release(p);
    await pending;
    const state = JSON.parse(
      await sql(
        user(
          f.owner,
          `select public.chat_request_status(${lit(f.id)},${lit(f.rid)})`,
        ),
      ),
    );
    assert.equal(state.status, "completed");
    assert.equal(
      await scalar(
        `select to_jsonb(private.context_artifact_valid('agent_message',${lit(state.assistantMessageId)}))`,
      ),
      false,
    );
  });
  console.log(`P2 PostgreSQL concurrency: ${passed} passed`);
} finally {
  if (created && /^p2_validation_\d+$/.test(database))
    await sql(
      `drop database ${database} with (force)`,
      "p2-cleanup",
      "postgres",
    );
}
