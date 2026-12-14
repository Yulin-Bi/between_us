import { spawn } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
// --legacy-daily is a historical regression suite for the last daily producer.
const legacyDaily = process.argv.includes("--legacy-daily");
const container = process.env.P3_TEST_CONTAINER || "between-p3-validation",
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
const scalar = async (text) => JSON.parse((await sql(text)) || "null");
const user = (uid, text) =>
  `begin;set local role authenticated;set local "request.jwt.claim.sub"=${lit(uid)};${text};commit;`;
async function fixture(shared = false, reset = true) {
  if (reset)
    await sql(
      "update private.memory_outbox set status='cancelled' where status in ('pending','running');" +
        (legacyDaily ? "delete from private.extraction_usage" : ""),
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
        `reset role;select public.set_memory_consent(${lit(shared ? "space_memory" : "source_memory")},true,${shared ? lit(rid) : "null"},${shared ? "array['relationship_wish_cards']" : "array['personal_items']"},'2000-01-01')`,
      ),
    );
  return { owner, peer, rid, shared };
}
async function source(f, text = "synthetic evidence", n = 0, old = false) {
  const id = randomUUID();
  await sql(
    f.shared
      ? `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,created_at) values(${lit(id)},${lit(f.rid)},${lit(f.owner)},${lit(f.peer)},${lit(text)},'2026-10-${20 + n}T12:00:00Z')`
      : `insert into public.personal_items(id,owner_id,kind,content,created_at) values(${lit(id)},${lit(f.owner)},'memo',${lit(text)},now()-interval '${old ? 31 : 0} days')`,
  );
  return id;
}
async function claim() {
  const fact = await scalar("select public.claim_extraction_job()");
  if (fact || !legacyDaily) return fact;
  // Synthetic event metadata is moved into the current window; production
  // keeps the real timestamps and waits for the daily cutoff.
  await sql(
    "update private.source_revisions v set changed_at=private.memory_daily_cutoff()-interval '1 minute' where changed_at>private.memory_daily_cutoff() and exists(select 1 from private.memory_outbox q where q.status='pending' and q.source_table=v.source_table and q.source_id=v.source_id);update private.memory_outbox set created_at=private.memory_daily_cutoff()-interval '1 minute',retry_at=now()-interval '1 second' where status='pending'",
  );
  return scalar("select public.claim_daily_memory_job()");
}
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
      .slice(0, 12)
      .map((r) => ({
        source_id: r.source_id,
        quote: r.content.slice(0, 80),
      })),
  };
}
const finish = (j, p) =>
  p.type === "shared_fact"
    ? `select to_jsonb(public.finish_extraction_job(${lit(j.id)},${lit(j.token)},${lit(JSON.stringify(p))}::jsonb))`
    : `select to_jsonb((public.finish_daily_memory_job(${lit(j.id)},${lit(j.token)},${lit(JSON.stringify(p.operation === "NO_OP" ? [] : [p]))}::jsonb))[1])`;
async function prepared(shared = false) {
  const f = await fixture(shared);
  f.source = await source(f);
  f.job = await claim();
  f.context = await context(f.job);
  assert.equal(f.context.root_id, f.source);
  return f;
}
async function preparedComparison() {
  const f = await fixture();
  f.source = await source(f, "synthetic evidence", 0, true);
  f.job = await claim();
  f.context = await context(f.job);
  f.previous = await scalar(finish(f.job, plan(f.context)));
  for (let n = 0; n < 7; n++) await source(f, `comparison support ${n}`);
  f.job = await claim();
  f.context = await context(f.job);
  assert(!f.context.records.some((r) => r.source_id === f.source));
  assert.equal(f.context.comparisons[0].id, f.previous);
  return f;
}
const dailyClaim = () => scalar("select public.claim_daily_memory_job()");
const dailyFinish = (f, plans) =>
  `select to_jsonb(public.finish_daily_memory_job(${lit(f.job.id)},${lit(f.job.token)},${lit(JSON.stringify(plans))}::jsonb))`;
async function dailyPrepared() {
  const f = await fixture();
  f.source = await source(f, "daily concurrent source one");
  await source(f, "daily concurrent source two");
  await source(f, "daily concurrent source three");
  await sql(
    `update private.source_revisions set changed_at=private.memory_daily_cutoff()-interval '1 minute' where owner_id=${lit(f.owner)};update private.memory_outbox set created_at=private.memory_daily_cutoff()-interval '1 minute',retry_at=now()-interval '1 second' where status='pending'`,
  );
  f.job = await dailyClaim();
  assert(f.job);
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
async function loses(f, mutation, proposed = plan(f.context)) {
  const p = await held(mutation),
    result = sql(finish(f.job, proposed), "p3-waiting-finish").then(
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
  const migrations = readdirSync("supabase/migrations")
    .sort()
    .filter(
      (f) =>
        !legacyDaily ||
        f < "202612110078_retire_legacy_daily_memory_outbox.sql",
    );
  await sql(
    migrations
      .map((file) => readFileSync("supabase/migrations/" + file, "utf8"))
      .join("\n"),
  );
  if (!legacyDaily) {
    const auth = (uid) =>
      `set local role authenticated;set local "request.jwt.claim.sub"=${lit(uid)};`;
    const memo = (id) =>
      `insert into public.personal_items(id,kind,content) values(${lit(id)},'memo','new record')`;
    const note = (f, id) =>
      `select public.create_private_note(${lit(f.owner)},${lit(id)},${lit(f.rid)},'note','fine')`;
    const observe = (task) => task.then((value) => ({ value }), (error) => ({ error }));
    await test("fresh notes allow a different owner to write but serialize same-owner retries", async () => {
      const f = await fixture(), id = randomUUID(), item = randomUUID();
      const p = await held(auth(f.owner) + note(f, id));
      let retry;
      try {
        await sql(user(f.peer, `set local lock_timeout='2s';${memo(item)}`));
        await sql("set lock_timeout='2s';select public.verify_confirmed_memory_versions('[]')");
        retry = observe(sql(user(f.owner, note(f, id)), "p3-same-owner"));
        await locked("p3-same-owner");
      } finally {
        await release(p);
      }
      assert.equal(JSON.parse((await retry).value).revision, 1);
      assert.equal(await scalar(`select to_jsonb(count(*)) from private.source_revisions
        where source_id in (${lit(id)},${lit(item)}) and revision=1 and not deleted`), 2);
    });
    await test("personal inserts wait for membership revocation and then fail closed", async () => {
      const f = await fixture(), id = randomUUID();
      const p = await held(`delete from public.relationship_members where relationship_id=${lit(f.rid)}
        and user_id=${lit(f.owner)}`);
      const insert = observe(sql(user(f.owner, note(f, id)), "p3-waiting-note"));
      try {
        await locked("p3-waiting-note");
      } finally {
        await release(p);
      }
      assert.match((await insert).error?.message ?? "", /row-level security|FORBIDDEN/);
      assert.equal(await scalar(`select to_jsonb(count(*)) from private.source_revisions
        where source_id=${lit(id)}`), 0);
    });
    await test("an edit waits for an independent insert and both personal identity fences still apply", async () => {
      const f = await fixture(), item = await source(f);
      const p = await held(auth(f.peer) + memo(randomUUID()));
      const edit = observe(sql(user(f.owner, `update public.personal_items set content='edited'
        where id=${lit(item)}`), "p3-gated-edit"));
      try {
        await locked("p3-gated-edit");
      } finally {
        await release(p);
      }
      assert.ifError((await edit).error);
      assert.equal(await scalar(`select to_jsonb(revision) from public.personal_items where id=${lit(item)}`), 2);
      await assert.rejects(sql(user(f.owner, `set local "request.headers"='{"x-expected-user-id":"${f.peer}"}';${memo(randomUUID())}`)), /ACCOUNT_CHANGED/);
      await sql(`insert into private.account_deletion_fences(user_id) values(${lit(f.owner)})`);
      await assert.rejects(sql(user(f.owner, note(f, randomUUID()))), /DELETION_IN_PROGRESS/);
    });
    await test("archive waits for a vector write and prunes its committed row", async () => {
      const f = await fixture();
      await source(f, "synthetic evidence for a concurrent vector write");
      const batch = (
        await scalar("select public.list_cross_source_candidates(72,15,1,1,6)")
      ).find((item) => item.user_id === f.owner);
      const json = (value) => `${lit(JSON.stringify(value))}::jsonb`;
      const title = "synthetic memory for vector locking";
      await sql(
        `select public.finish_cross_source_memory_batch(${lit(f.owner)},${json([{ content: title }])},${json(batch.source_refs)},${json(batch.existing_memory_refs)},${json(batch.checkpoint)})`,
      );
      const id = await scalar(
        `select to_jsonb(id) from private.memory_units where owner_id=${lit(f.owner)} and content=${lit(title)}`,
      );
      await sql(
        user(f.owner, `select public.manage_memory(${lit(id)},'confirm')`),
      );
      const version = await scalar(
        `select to_jsonb(version) from private.memory_units where id=${lit(id)}`,
      );
      await sql(
        "create table private.openjiuwen_memory_vectors (doc_id text primary key)",
      );
      const verify = `select public.verify_confirmed_memory_versions(${json([{ id, version }])})`;
      const writer = await held(verify);
      const archive = sql(
        user(f.owner, `select public.manage_memory(${lit(id)},'archive')`),
        "vector-waiting-archive",
      );
      try {
        await locked("vector-waiting-archive");
        writer.child.stdin.end(
          `insert into private.openjiuwen_memory_vectors values(${lit(`ledger:${id}`)});commit;`,
        );
        assert.match(await writer.done, new RegExp(id));
        await archive;
        assert.equal(
          await scalar(
            "select to_jsonb(count(*)::int) from private.openjiuwen_memory_vectors",
          ),
          0,
        );
        assert.deepEqual(await scalar(verify), []);
      } finally {
        if (!writer.child.stdin.writableEnded) await release(writer);
        await archive.catch(() => {});
      }
    });
  } else {
    await test("daily concurrent claims cannot split one scope's active batch", async () => {
      const f = await dailyPrepared();
      assert.deepEqual(await Promise.all([dailyClaim(), dailyClaim()]), [
        null,
        null,
      ]);
      const ids = await scalar(
        dailyFinish(f, [
          plan(f.context),
          { ...plan(f.context), concise_content: "another daily finding" },
        ]),
      );
      assert.equal(new Set(ids).size, 2);
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_outbox where id in(select unnest(event_ids) from private.memory_daily_batches where event_id=${lit(f.job.id)}) and status='done'`,
        ),
        3,
      );
      assert.deepEqual(await scalar(dailyFinish(f, [])), ids);
      assert.equal(
        await scalar(
          `select to_jsonb(calls) from private.extraction_usage where owner_id=${lit(f.owner)}`,
        ),
        1,
      );
    });
    for (const revoke of [false, true]) {
      await test(`daily ${revoke ? "withdrawal" : "source edit"} wins over a waiting multi-candidate commit`, async () => {
        const f = await dailyPrepared();
        const mutation = revoke
          ? `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};reset role;select public.set_memory_consent('source_memory',false,null,array['personal_items'],now())`
          : `update public.personal_items set content='edited during daily model' where id=${lit(f.source)}`;
        const p = await held(mutation);
        const pending = sql(
          dailyFinish(f, [plan(f.context)]),
          "daily-waiting-finish",
        ).then(
          () => null,
          (error) => error,
        );
        await locked("daily-waiting-finish");
        await release(p);
        assert.match((await pending).message, /STALE_CONTEXT/);
        assert.equal(
          await scalar(
            `select to_jsonb(count(*)::int) from private.memory_units where owner_id=${lit(f.owner)}`,
          ),
          0,
        );
      });
    }
    await test("daily invalid second candidate rolls back all earlier writes and event acknowledgements", async () => {
      const f = await dailyPrepared();
      await assert.rejects(
        sql(
          dailyFinish(f, [
            plan(f.context),
            {
              ...plan(f.context),
              concise_content: "invalid second",
              factual_basis: [
                { source_id: f.source, quote: "invented source quote" },
              ],
            },
          ]),
        ),
        /INVALID_EVIDENCE/,
      );
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_units where owner_id=${lit(f.owner)}`,
        ),
        0,
      );
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_outbox where status='running' and lease_token=${lit(f.job.token)}`,
        ),
        3,
      );
    });
    await test("a source edit after a daily commit invalidates every new candidate", async () => {
      const f = await dailyPrepared();
      const p = await held(
        dailyFinish(f, [
          plan(f.context),
          { ...plan(f.context), concise_content: "second derivative" },
        ]),
      );
      const pending = sql(
        `update public.personal_items set content='edited after commit' where id=${lit(f.source)}`,
        "daily-waiting-edit",
      );
      await locked("daily-waiting-edit");
      await release(p);
      await pending;
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_units where owner_id=${lit(f.owner)} and private.memory_unit_valid(id)`,
        ),
        0,
      );
    });
    await test("source withdrawal wins over a waiting extraction commit", async () => {
      const f = await prepared();
      await loses(
        f,
        `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};reset role;select public.set_memory_consent('source_memory',false,null,array['personal_items'],now())`,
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
    for (const action of ["correct", "archive", "delete"]) {
      await test(`comparison ${action} wins over a waiting NO_OP commit`, async () => {
        const f = await preparedComparison();
        const mutation =
          action === "delete"
            ? `delete from private.memory_units where id=${lit(f.previous)}`
            : `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.${action === "correct" ? "correct_memory" : "manage_memory"}(${lit(f.previous)},${action === "correct" ? "1,'corrected interpretation'" : "'archive'"})`;
        await loses(f, mutation, { operation: "NO_OP" });
      });
    }
    await test("a comparison correction invalidates a derivative that committed first", async () => {
      const f = await preparedComparison();
      const proposed = {
        ...plan(f.context),
        concise_content: "new derivative interpretation",
      };
      const p = await held(finish(f.job, proposed));
      const correction = sql(
        user(
          f.owner,
          `select public.correct_memory(${lit(f.previous)},1,'corrected ancestor')`,
        ),
        "p3-waiting-comparison",
      );
      await locked("p3-waiting-comparison");
      await release(p);
      await correction;
      assert.deepEqual(
        await scalar(
          `select jsonb_build_object('valid',private.memory_unit_valid(id),'state',lifecycle_state) from private.memory_units where owner_id=${lit(f.owner)} and content=${lit(proposed.concise_content)}`,
        ),
        { valid: false, state: "inactive" },
      );
      assert(
        (await scalar(
          "select to_jsonb(count(*)::int) from private.memory_outbox where generation_key like '%:comparison:%' and status='pending'",
        )) > 0,
      );
    });
    await test("target confirmation wins over a waiting explicit replacement", async () => {
      const f = await preparedComparison();
      const next = await scalar(
        finish(f.job, {
          ...plan(f.context),
          concise_content: "replacement interpretation",
        }),
      );
      const p = await held(
        `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.owner)};select public.manage_memory(${lit(f.previous)},'confirm')`,
      );
      const replacement = sql(
        user(f.owner, `select public.manage_memory(${lit(next)},'replace')`),
        "p3-waiting-replace",
      ).then(
        () => null,
        (error) => error,
      );
      await locked("p3-waiting-replace");
      await release(p);
      assert.match((await replacement).message, /STALE_CONTEXT/);
      assert.equal(
        await scalar(
          `select to_jsonb(lifecycle_state) from private.memory_units where id=${lit(f.previous)}`,
        ),
        "active",
      );
      assert.equal(
        await scalar(
          `select to_jsonb(private.memory_unit_valid(${lit(next)}))`,
        ),
        true,
      );
    });
  }
  if (!legacyDaily) {
    await test("either shared member can revoke before an index commit", async () => {
      const f = await prepared(true);
      await loses(
        f,
        `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.peer)};select public.apply_memory_consents(auth.uid(), jsonb_build_array(jsonb_build_object('scope','space_memory','relationship_id',${lit(f.rid)},'expected_version',(select c->'version' from jsonb_array_elements(public.list_memory_consents()) c where c->>'purpose'='space_memory' and c->>'relationship_id'=${lit(f.rid)}),'enabled',false)))`,
      );
    });
  } else {
    await test("simultaneous claims coalesce same-scope changes without losing evidence", async () => {
      const f = await fixture();
      await source(f, "synthetic first");
      await source(f, "synthetic second");
      const [a, b] = await Promise.all([claim(), claim()]);
      assert.equal([a, b].filter(Boolean).length, 1);
      const job = a || b;
      const c = await context(job);
      assert.equal(c.records.length, 2);
      const id = await scalar(finish(job, plan(c)));
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_sources where memory_id=${lit(id)}`,
        ),
        2,
      );
    });
    await test("parallel daily contexts meter calls without a global call ceiling", async () => {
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
      assert.equal(outcomes.filter((x) => x.status === "fulfilled").length, 2);
      assert.equal(
        await scalar(
          "select to_jsonb(sum(calls)::int) from private.extraction_usage where day=current_date",
        ),
        41,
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
  }
  if (!legacyDaily) {
    await test("a single shared event has one active lease under concurrent claims", async () => {
      const f = await fixture(true);
      await source(f);
      const claims = (await Promise.all([claim(), claim()])).filter(Boolean);
      assert.equal(claims.length, 1);
      const j = claims[0];
      const [left, right] = await Promise.all([context(j), context(j)]);
      assert.deepEqual(left, right);
      const command = finish(j, plan(left));
      const [first, second] = await Promise.all([
        scalar(command),
        scalar(command),
      ]);
      assert(first);
      assert.equal(first, second);
      assert.equal(
        await scalar(
          `select to_jsonb(count(*)::int) from private.memory_dependencies where memory_id=${lit(first)} and consent_id is not null`,
        ),
        2,
      );
    });
    await test("a retry cannot finish with its predecessor's context", async () => {
      const f = await prepared(true);
      await sql(
        `select public.fail_extraction_job(${lit(f.job.id)},${lit(f.job.token)},'retry'); update private.memory_outbox set retry_at=now() where id=${lit(f.job.id)}`,
      );
      const next = await claim();
      assert.notEqual(next.token, f.job.token);
      await assert.rejects(sql(finish(next, plan(f.context))), /STALE_CONTEXT/);
      const p = await held(
        `select public.extraction_job_context(${lit(next.id)},${lit(next.token)})`,
      );
      const pending = sql(finish(next, plan(f.context)), "p3-context-proof");
      await locked("p3-context-proof");
      await release(p);
      assert(JSON.parse(await pending));
    });
    for (const mode of ["edit", "delete"]) {
      await test(`shared source ${mode} wins over a waiting finish`, async () => {
        const f = await prepared(true);
        await loses(
          f,
          mode === "delete"
            ? `delete from public.relationship_wish_cards where id=${lit(f.source)}`
            : `update public.relationship_wish_cards set public_content='revised source' where id=${lit(f.source)}`,
        );
      });
    }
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
  }
  console.log(`P3 PostgreSQL concurrency: ${passed} passed`);
} finally {
  if (created && /^p3_validation_\d+$/.test(database))
    await sql(
      `drop database ${database} with (force)`,
      "p3-cleanup",
      "postgres",
    );
}
