import { spawn } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
const container = "between-p3-validation",
  database = `p3_validation_${Date.now()}`;
const lit = (x) => `'${String(x).replaceAll("'", "''")}'`;
function launch(app = "p3-test", db = database) {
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
async function sql(text, app = "p3-test", db = database) {
  const p = launch(app, db);
  p.child.stdin.end(text);
  return p.done;
}
const scalar = async (text) => JSON.parse(await sql(text));
const user = (uid, text) =>
  `begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(uid)};${text};commit;`;
async function fixture(shared = false, reset = true) {
  if (reset)
    await sql(
      "update private.memory_outbox set status='cancelled' where status in ('pending','running');delete from private.extraction_usage",
    );
  const owner = randomUUID(),
    peer = randomUUID(),
    rid = randomUUID();
  await sql(
    `insert into auth.users(id) values(${lit(owner)}),(${lit(peer)});insert into public.relationships(id,created_by,name,type) values(${lit(rid)},${lit(owner)},'synthetic','friend');insert into public.relationship_members(relationship_id,user_id) values(${lit(rid)},${lit(owner)}),(${lit(rid)},${lit(peer)});`,
  );
  for (const uid of shared ? [owner, peer] : [owner])
    await sql(
      user(
        uid,
        `select public.set_memory_consent(${lit(shared ? "space_memory" : "source_memory")},true,${shared ? lit(rid) : "null"},${shared ? "array['relationship_wish_cards']" : "array['personal_items']"},'2000-01-01')`,
      ),
    );
  return { owner, peer, rid, shared };
}
async function source(f, text = "synthetic evidence", n = 0) {
  const id = randomUUID();
  await sql(
    f.shared
      ? `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at) values(${lit(id)},${lit(f.rid)},${lit(f.owner)},${lit(f.peer)},${lit(text)},'2026-10-${20 + n}T12:00:00Z')`
      : `insert into public.personal_items(id,owner_id,kind,content) values(${lit(id)},${lit(f.owner)},'memo',${lit(text)})`,
  );
  return id;
}
const claim = () => scalar("select public.claim_extraction_job()");
const context = (j) =>
  scalar(`select public.extraction_job_context(${lit(j.id)},${lit(j.token)})`);
function plan(c, pattern = false) {
  return {
    operation: "ADD",
    type: pattern ? "pattern" : c.scope === "shared" ? "shared_fact" : "goal",
    concise_content: pattern
      ? "joint tentative pattern"
      : c.scope === "shared"
        ? c.records.find((r) => r.source_id === c.root_id).content
        : "synthetic goal",
    context_tag: pattern
      ? "communication"
      : c.scope === "shared"
        ? "joint_fact"
        : "goal",
    confidence: 0.7,
    potential_validity_days: 30,
    factual_basis: c.records
      .filter(
        (r) => pattern || c.scope !== "shared" || r.source_id === c.root_id,
      )
      .map((r) => ({
        source_id: r.source_id,
        quote: r.content.slice(0, 80),
      })),
  };
}
const finish = (j, p) =>
  `select to_jsonb(public.finish_extraction_job(${lit(j.id)},${lit(j.token)},${lit(JSON.stringify(p))}::jsonb))`;
async function prepared(shared = false) {
  const f = await fixture(shared);
  f.source = await source(f);
  f.job = await claim();
  f.context = await context(f.job);
  return f;
}
async function held(text) {
  const p = launch();
  p.child.stdin.write(`begin;${text};select 'HELD';\n`);
  await p.barrier();
  return p;
}
async function release(p) {
  p.child.stdin.end("commit;");
  await p.done;
}
async function locked(app) {
  for (let n = 0; n < 100; n++) {
    if (
      await scalar(
        `select to_jsonb(count(*)::int) from pg_stat_activity where application_name=${lit(app)} and wait_event_type='Lock'`,
      )
    )
      return;
    await new Promise((r) => setTimeout(r, 20));
  }
  throw Error("Expected waiting transaction");
}
async function loses(f, mutation) {
  const p = await held(mutation),
    result = sql(finish(f.job, plan(f.context)), "p3-waiting-finish").then(
      (value) => ({ value }),
      (error) => ({ error }),
    );
  await locked("p3-waiting-finish");
  await release(p);
  const out = await result;
  assert(out.error);
  assert.match(out.error.message, /STALE_CONTEXT|FORBIDDEN/);
}
let created = false,
  passed = 0;
async function test(name, fn) {
  await fn();
  passed++;
  console.log("PASS " + name);
}
try {
  await sql(`create database ${database}`, "p3-bootstrap", "postgres");
  created = true;
  await sql(
    `do $$begin if not exists(select 1 from pg_roles where rolname='anon') then create role anon;end if;if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated;end if;if not exists(select 1 from pg_roles where rolname='service_role') then create role service_role bypassrls;end if;end$$;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;`,
  );
  for (const file of readdirSync("supabase/migrations").sort())
    await sql(readFileSync("supabase/migrations/" + file, "utf8"));
  await test("source withdrawal wins over a waiting extraction commit", async () => {
    const f = await prepared();
    await loses(
      f,
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.set_memory_consent('source_memory',false,null,array['personal_items'])`,
    );
  });
  await test("source edit wins over a waiting extraction commit", async () => {
    const f = await prepared();
    await loses(
      f,
      `update public.personal_items set content='changed evidence' where id=${lit(f.source)}`,
    );
  });
  await test("source deletion wins over a waiting extraction commit", async () => {
    const f = await prepared();
    await loses(
      f,
      `delete from public.personal_items where id=${lit(f.source)}`,
    );
  });
  await test("either shared member can revoke before an index commit", async () => {
    const f = await prepared(true);
    await loses(
      f,
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.peer)};select public.set_memory_consent('space_memory',false,${lit(f.rid)},array['relationship_wish_cards'])`,
    );
  });
  await test("simultaneous claims are disjoint and identical candidate writes merge without lost evidence", async () => {
    const f = await fixture();
    await source(f, "synthetic first");
    await source(f, "synthetic second");
    const [a, b] = await Promise.all([claim(), claim()]);
    assert(a && b && a.id !== b.id);
    const [ca, cb] = await Promise.all([context(a), context(b)]);
    const ids = await Promise.all([
      scalar(finish(a, plan(ca))),
      scalar(finish(b, plan(cb))),
    ]);
    assert.equal(ids[0], ids[1]);
    assert.equal(
      await scalar(
        `select to_jsonb(count(*)::int) from private.memory_sources where memory_id=${lit(ids[0])}`,
      ),
      2,
    );
  });
  await test("parallel model contexts cannot exceed the global 40-call budget", async () => {
    const a = await fixture();
    await source(a);
    const ja = await claim();
    const b = await fixture(false, false);
    await source(b);
    const jb = await claim();
    const extra = randomUUID();
    await sql(
      `insert into auth.users(id) values(${lit(extra)});insert into private.extraction_usage(owner_id,calls) values(${lit(extra)},39)`,
    );
    const outcomes = await Promise.allSettled([context(ja), context(jb)]);
    assert.equal(outcomes.filter((x) => x.status === "fulfilled").length, 1);
    assert.equal(
      await scalar(
        "select to_jsonb(sum(calls)::int) from private.extraction_usage where day=current_date",
      ),
      40,
    );
  });
  await test("joint confirmation serializes two members without treating a duplicate vote as a second member", async () => {
    const f = await fixture(true);
    for (let n = 0; n < 3; n++) await source(f, "synthetic joint " + n, n);
    let j, c;
    for (let n = 0; n < 5; n++) {
      j = await claim();
      c = await context(j);
      if (c.job_kind === "shared_pattern") break;
      await sql(finish(j, plan(c)));
    }
    assert.equal(c.job_kind, "shared_pattern");
    const mid = await scalar(finish(j, plan(c, true)));
    const first = await held(
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.manage_shared_memory(${lit(f.rid)},${lit(mid)},'confirm',1)`,
    );
    const second = sql(
      user(
        f.peer,
        `select public.manage_shared_memory(${lit(f.rid)},${lit(mid)},'confirm',1)`,
      ),
      "p3-waiting-vote",
    );
    await locked("p3-waiting-vote");
    await release(first);
    await second;
    assert.equal(
      await scalar(
        `select to_jsonb(confirmation_state) from private.memory_units where id=${lit(mid)}`,
      ),
      "confirmed",
    );
  });
  await test("preference withdrawal wins over a waiting negotiation publication", async () => {
    const f = await fixture();
    await sql(
      user(
        f.owner,
        `select public.set_personal_preference_analysis(true);select public.save_personal_preference_answers('{"tone":"温柔一点，给我鼓励"}',0,true)`,
      ),
    );
    const nid = randomUUID(),
      request = randomUUID();
    await sql(
      `insert into public.negotiations(id,relationship_id,created_by,topic,status) values(${lit(nid)},${lit(f.rid)},${lit(f.owner)},'synthetic','READY');insert into public.negotiation_contributions(negotiation_id,user_id,approved_brief,approved_at,consent_version) values(${lit(nid)},${lit(f.owner)},'approved A',now(),1),(${lit(nid)},${lit(f.peer)},'approved B',now(),1);`,
    );
    await sql(
      `select public.generation_action('claim',${lit(f.owner)},${lit(nid)},1,${lit(request)})`,
    );
    const p = await held(
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.set_personal_preference_analysis(false)`,
    );
    const pending = sql(
      `select public.generation_action('finish',${lit(f.owner)},${lit(nid)},1,${lit(request)},'{"title":"synthetic","description":"synthetic","rationale_public":"synthetic","tasks":[],"privacy_risk_flag":false}')`,
      "p3-waiting-proposal",
    ).then(
      (value) => ({ value }),
      (error) => ({ error }),
    );
    await locked("p3-waiting-proposal");
    await release(p);
    assert.match((await pending).error.message, /STALE_CONTEXT/);
  });
  await test("concurrent negotiation starts debit only the winning model claim", async () => {
    const f = await fixture(),
      nid = randomUUID(),
      a = randomUUID(),
      b = randomUUID();
    await sql(
      `insert into public.negotiations(id,relationship_id,created_by,topic,status) values(${lit(nid)},${lit(f.rid)},${lit(f.owner)},'synthetic','READY');insert into public.negotiation_contributions(negotiation_id,user_id,approved_brief,approved_at,consent_version) values(${lit(nid)},${lit(f.owner)},'approved A',now(),1),(${lit(nid)},${lit(f.peer)},'approved B',now(),1);`,
    );
    const start = (id) =>
      `select public.start_negotiation_generation(${lit(f.owner)},${lit(nid)},1,${lit(id)})`;
    const first = await held(start(a));
    const second = sql(start(b), "p3-waiting-start").then(
      (value) => ({ value }),
      (error) => ({ error }),
    );
    await locked("p3-waiting-start");
    await release(first);
    assert.match((await second).error.message, /CONFLICT/);
    assert.equal(
      await scalar(
        `select to_jsonb(calls) from private.ai_usage where user_id=${lit(f.owner)}`,
      ),
      1,
    );
    assert.equal(
      await scalar(
        `select to_jsonb(count(*)::int) from private.negotiation_charges where owner_id=${lit(f.owner)}`,
      ),
      1,
    );
    assert.deepEqual(await scalar(start(a)), { existing: true });
  });
  console.log(`P3 PostgreSQL concurrency: ${passed} passed`);
} finally {
  if (created && /^p3_validation_\d+$/.test(database))
    await sql(
      `drop database ${database} with (force)`,
      "p3-cleanup",
      "postgres",
    );
}
