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
  // A claim, its context and competing sessions must share the same real
  // Shanghai hour. Wait out a nearly closed window before seeding the case.
  await sql(
    `do $$
    declare remaining numeric := 3600 - mod(extract(epoch from clock_timestamp()),3600);
    begin
      if remaining < 10 then perform pg_sleep(remaining + 0.05); end if;
    end $$;
    update private.memory_consents set enabled=false where purpose='cross_user_advice';
    update private.advice_source_events set processed_at=now();
    update private.advice_jobs set status='invalid' where status='running';
    update private.advice_runtime
       set window_hour=extract(hour from clock_timestamp() at time zone 'Asia/Shanghai')::int,
           window_minutes=60`,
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
      `select public.apply_advice_settings(auth.uid(),jsonb_build_array(jsonb_build_object('relationship_id',${lit(rid)},'expected_version',coalesce((select version from public.relationship_advice_settings where owner_id=auth.uid() and relationship_id=${lit(rid)}),0),'enabled',true)))`,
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
  const actor = (id) => `set local role authenticated;set local "request.jwt.claim.sub"=${lit(id)};`;
  async function behind(first, second) {
    const p = await hold(first);
    const result = sql(second, "p4-competing").then(
      (value) => ({ value }), (error) => ({ error }),
    );
    try {
      await waiting("p4-competing");
    } finally {
      await release(p);
    }
    return result;
  }
  await test("space and calendar reads stay scoped across high-volume concurrent page requests", async () => {
    const { a, b, rid } = await fixture();
    const outsider = randomUUID();
    await sql(`insert into auth.users(id) values (${lit(outsider)});
      insert into public.personal_items(owner_id,kind,content,created_at)
        select ${lit(a)},'memo',repeat('日',80),'2003-10-31 16:00:00+00'
        from generate_series(1,605);`);
    const read = (owner, expr) => scalar(user(owner, `select ${expr}`));
    const month = "(select coalesce(jsonb_agg(m),'[]') from public.life_calendar_month('2003-11-01') m)";
    const members = `(select to_jsonb(count(*)) from public.space_member_profiles(${lit(rid)}))`;
    const day = (cursor = "null") =>
      `(select coalesce(jsonb_agg(d),'[]') from public.life_calendar_day('2003-11-01',${cursor},999) d)`;
    const [mine, peer, first, hidden, allowed, denied, directory, page] = await Promise.all([
      read(a, month), read(b, month), read(a, day()), read(b, day()),
      read(a, members), read(outsider, members), read(outsider, "public.space_directory()"),
      read(outsider, `public.wish_card_page(${lit(rid)})`),
    ]);
    assert.deepEqual(mine, [{ day: "2003-11-01", total: 605, kinds: ["memo"] }]);
    assert.deepEqual(peer, []);
    assert.equal(first.length, 21);
    assert.deepEqual(hidden, []);
    assert.equal(allowed, 2);
    assert.equal(denied, 0);
    assert(!directory.spaces.some((row) => row.id === rid));
    assert.deepEqual(page, { items: [], waiting: 0 });
    const cursor = `jsonb_build_object('kind','memo','id',${lit(first[19].id)})`;
    const next = await read(a, day(cursor));
    assert.equal(next[0].id, first[20].id);
    assert.equal(new Set([...first.slice(0, 20), ...next].map((row) => row.id)).size, 41);
    console.log("Native calendar JSON bytes", Buffer.byteLength(JSON.stringify([mine, first])));
  });
  await test("a picker requesting deletion while waiting for their state row cannot draw", async () => {
    const picker = randomUUID(), sender = randomUUID(), bottle = randomUUID();
    await sql(`insert into auth.users(id) values (${lit(picker)}),(${lit(sender)});
      insert into public.drift_user_state(user_id) values (${lit(picker)});
      insert into public.drift_bottles(id,sender_id,sender_alias,mood,body)
      values (${lit(bottle)},${lit(sender)},'海边旅人','平静','测试');`);
    const held = await hold(`select 1 from public.drift_user_state
      where user_id=${lit(picker)} for update`);
    const result = sql(user(picker, "select public.drift_pick_bottle()"), "p4-drift-waiter")
      .then((value) => ({ value }), (error) => ({ error }));
    try {
      await waiting("p4-drift-waiter");
      await sql(user(picker, "select public.request_account_deletion()"));
    } finally {
      await release(held);
    }
    const draw = await result;
    assert.match(String(draw.error), /ACCOUNT_DELETING/);
    assert.equal(await scalar(`select to_jsonb(status) from public.drift_bottles
      where id=${lit(bottle)}`), "floating");
    await sql(user(picker, "select public.withdraw_account_deletion()"));
  });
  await test("two concurrent draws skip locked bottles and select distinct IDs", async () => {
    const a = randomUUID(), b = randomUUID(), sender = randomUUID();
    await sql(`insert into auth.users(id) values (${lit(a)}),(${lit(b)}),(${lit(sender)});
      insert into public.drift_bottles(sender_id,sender_alias,mood,body)
      select ${lit(sender)},'海边旅人','平静','测试' from generate_series(1,2);`);
    const held = await hold(actor(a) + "select public.drift_pick_bottle()");
    try {
      await sql(user(b, "set local lock_timeout='2s';select public.drift_pick_bottle()"));
    } finally {
      await release(held);
    }
    assert.deepEqual(await scalar(`select jsonb_build_array(count(distinct id),count(distinct picker_id))
      from public.drift_bottles where status='pending' and picker_id in (${lit(a)},${lit(b)})`), [2, 2]);
  });
  await test("concurrent posts consume one author budget, independent of comments and other authors", async () => {
    const { a, b } = await fixture();
    const post = "select public.plaza_create_post('synthetic',false)";
    const first = await scalar(user(a, post));
    const held = await hold(actor(a) + post);
    const third = sql(user(a, post), "p4-post").then(() => null, (err) => err);
    try {
      await waiting("p4-post");
      await sql(user(b, "set local lock_timeout='2s';" + post));
      await sql(user(a, `set local lock_timeout='2s';select public.plaza_add_comment(${lit(first.id)},'synthetic')`));
    } finally {
      await release(held);
    }
    assert.match((await third)?.message ?? "", /RATE_LIMITED_POST/);
    assert.equal(await scalar(`select to_jsonb(count(*)) from public.plaza_posts where author_id=${lit(a)}`), 2);
  });
  await test("the fifth comment counts across posts without holding the next post for the waiting writer", async () => {
    const { a, b } = await fixture();
    const x = randomUUID(), y = randomUUID();
    await sql(`insert into public.plaza_posts(id,author_id,body) values
      (${lit(x)},${lit(b)},'x'),(${lit(y)},${lit(b)},'y');
      insert into public.plaza_comments(post_id,author_id,body)
        select ${lit(x)},${lit(a)},'old' from generate_series(1,4)`);
    const comment = (post) => `select public.plaza_add_comment(${lit(post)},'synthetic')`;
    const held = await hold(actor(a) + comment(x));
    const sixth = sql(user(a, comment(y)), "p4-comment").then(() => null, (err) => err);
    try {
      await waiting("p4-comment");
      await sql(user(b, "set local lock_timeout='2s';" + comment(y)));
    } finally {
      await release(held);
    }
    assert.match((await sixth)?.message ?? "", /RATE_LIMITED_COMMENT/);
    assert.deepEqual(await scalar(`select jsonb_build_array(
      (select comment_total from public.plaza_posts where id=${lit(x)}),
      (select comment_total from public.plaza_posts where id=${lit(y)}))`), [5, 1]);
    await sql(`update public.plaza_posts set moderation_status='hidden' where id=${lit(y)}`);
    await assert.rejects(sql(user(a, comment(y))), /POST_NOT_FOUND/);
  });
  await test("a third distinct report counts the second report committed while waiting", async () => {
    const { a, b } = await fixture();
    const c = randomUUID(), d = randomUUID(), post = randomUUID();
    await sql(`insert into auth.users(id) values(${lit(c)}),(${lit(d)});
      insert into public.plaza_posts(id,author_id,body) values(${lit(post)},${lit(a)},'synthetic')`);
    const report = `select public.plaza_report_post(${lit(post)},'spam')`;
    assert.equal((await scalar(user(b, report))).autoHidden, false);
    const third = await behind(actor(c) + report, user(d, report));
    assert.ifError(third.error);
    assert.equal(JSON.parse(third.value).autoHidden, true);
    await sql(user(d, report));
    assert.deepEqual(await scalar(`select jsonb_build_array(moderation_status,
      (select count(*) from public.plaza_reports where post_id=p.id))
      from public.plaza_posts p where id=${lit(post)}`), ["hidden", 3]);
  });
  await test("a late comment commit stays unread after the old page acknowledges its visible IDs", async () => {
    const { a, b } = await fixture();
    const post = randomUUID(), old = randomUUID(), late = randomUUID();
    const comment = (id) => `insert into public.plaza_comments(id,post_id,author_id,body)
      values(${lit(id)},${lit(post)},${lit(b)},'synthetic')`;
    await sql(`insert into public.plaza_posts(id,author_id,body) values(${lit(post)},${lit(a)},'synthetic');${comment(old)}`);
    const p = await hold(comment(late));
    const visible = await scalar(`select jsonb_agg(id) from public.plaza_comments where post_id=${lit(post)}`);
    await release(p);
    assert.deepEqual(visible, [old]);
    const unread = () => scalar(user(a, "select public.plaza_get_activity_summary()->'unreadComments'"));
    assert.equal(await unread(), 2);
    await sql(user(a, `select public.plaza_mark_activity_read(${lit(post)},array[${lit(old)}]::uuid[],'{}')`));
    assert.equal(await unread(), 1);
    assert.equal(await scalar(`select to_jsonb(activity_read_at is null) from public.plaza_comments where id=${lit(late)}`), true);
  });
  await test("a racing first POST cannot outrun the reload cancellation fence", async () => {
    const { a, rid } = await fixture(), key = randomUUID();
    const input = `${lit(key)},${lit(rid)}`;
    const late = await behind(
      actor(a) + `select public.recover_chat_request(${input})`,
      user(a, `select public.begin_chat_request(${input},null,'fixture')`),
    );
    assert.ifError(late.error);
    const state = JSON.parse(late.value);
    assert.equal(state.status, "cancelled");
    assert.equal(state.claimed, false);
  });
  await test("clearing a space cancels a first turn that is already trying to commit", async () => {
    const { a, rid } = await fixture(), key = randomUUID();
    const request = await scalar(user(a,
      `select public.begin_chat_request(${lit(key)},${lit(rid)},null,'fixture')`));
    const late = await behind(
      actor(a) + `select public.delete_all_chat_threads(${lit(rid)})`,
      `select public.finish_chat_request(${lit(a)},${lit(key)},${lit(request.token)},'fixture','late')`,
    );
    assert.match(late.error?.message ?? "", /FORBIDDEN|STALE_CONTEXT/);
    assert.equal(await scalar(`select to_jsonb(count(*)) from public.agent_threads where owner_id=${lit(a)}`), 0);
  });
  await test("simultaneous completion issues just one occurrence and only one source revision", async () => {
    const { a } = await fixture(), item = randomUUID();
    await sql(`insert into public.personal_items(id,owner_id,kind,content,due_at,repeat_rule)
      values(${lit(item)},${lit(a)},'todo','daily',current_date,'daily')`);
    const before = await scalar(`select to_jsonb(revision) from public.personal_items where id=${lit(item)}`);
    const toggle = `select public.toggle_personal_todo(${lit(item)},true)`;
    const second = await behind(actor(a) + toggle, user(a, toggle));
    assert.ifError(second.error);
    assert.equal(JSON.parse(second.value).spawned, null);
    assert.deepEqual(await scalar(`select jsonb_build_array(count(*),max(revision) filter (where id=${lit(item)}))
      from public.personal_items where owner_id=${lit(a)}`), [2, before + 1]);
  });
  await test("agreements filter before paging, preserve equal timestamps, and respect RLS", async () => {
    const f = await fixture();
    await sql(`insert into public.negotiations(relationship_id,created_by,topic,status,created_at)
      select ${lit(f.rid)},${lit(f.a)},'synthetic agreement '||n,'AGREED','2026-11-01T00:00:00Z'
      from generate_series(1,42) as n`);
    const asUser = (owner) => `set role authenticated;set "request.jwt.claim.sub"=${lit(owner)};`;
    const list = (owner, filter, cursor) => scalar(`${asUser(owner)}select public.list_relationship_agreements(
      ${lit(f.rid)},${lit(filter)},${cursor ? `${lit(cursor.created_at)},${lit(cursor.origin)},${lit(cursor.id)}` : "null,null,null"},30);`);
    const first = await list(f.a, "negotiation");
    const second = await list(f.a, "negotiation", first.items.at(-1));
    assert.deepEqual(first.counts, { done: 0, ongoing: 0, negotiation: 42 });
    assert.equal((await list(f.a, "done")).items.length, 0);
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
  await test("concurrent retries replace the failed advice reservation only once", async () => {
    const f = await prepared();
    await sql(`select public.fail_advice_job(${lit(f.job.id)},${lit(f.job.token)});
      update private.advice_source_events set retry_at=now()-interval '1 second'
      where owner_id=${lit(f.a)}`);
    const replacement = await behind("select public.claim_advice_job()", "select public.claim_advice_job()");
    assert.ifError(replacement.error);
    assert.equal(replacement.value, "");
    assert.deepEqual(await scalar(`select jsonb_build_array(
        count(*) filter (where id=${lit(f.job.id)} and status='failed' and window_start is null),
        count(*) filter (where status='running' and window_start is not null),
        count(*))
      from private.advice_jobs where owner_id=${lit(f.a)} and relationship_id=${lit(f.rid)}`),
      [1, 1, 2]);
    await assert.rejects(sql(finish(f)), /STALE_CONTEXT/);
  });
  for (const kind of [
    "withdraw",
    "edit",
    "delete",
    "membership",
    "feedback",
  ])
    await test(`${kind} wins over a waiting publish`, async () => {
      const f = await prepared();
      let mutation;
      if (kind === "withdraw")
        mutation = `set local role authenticated;set local "request.jwt.claim.sub"=${lit(f.a)};select public.apply_advice_settings(auth.uid(),jsonb_build_array(jsonb_build_object('relationship_id',${lit(f.rid)},'expected_version',coalesce((select version from public.relationship_advice_settings where owner_id=auth.uid() and relationship_id=${lit(f.rid)}),0),'enabled',false)))`;
      else if (kind === "edit")
        mutation = `update public.private_notes set content='changed' where owner_id=${lit(f.a)}`;
      else if (kind === "delete")
        mutation = `delete from public.private_notes where owner_id=${lit(f.a)}`;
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
      user(f.a, `select public.apply_advice_settings(auth.uid(),jsonb_build_array(jsonb_build_object('relationship_id',${lit(f.rid)},'expected_version',coalesce((select version from public.relationship_advice_settings where owner_id=auth.uid() and relationship_id=${lit(f.rid)}),0),'enabled',false)))`),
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
