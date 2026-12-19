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
      file === "202612150135_memory_wake.sql" ||
      file === "202612150136_shared_extraction_rpc.sql" ||
      file === "202612150137_vector_batch_validation.sql" ||
      file === "202612150138_batch_consent_invalidation.sql" ||
      file === "202612150146_shared_extraction_checks.sql" ||
      file === "202612150147_bounded_retention.sql" ||
      file === "202612200157_agreement_vector_reuse.sql"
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

it("157 reuses only authorized, stable agreement embeddings across progress edits", async () => {
  // The same fixture also runs against native pgvector during rehearsal.
  await db.exec(`
    create schema if not exists extensions;
    create domain extensions.vector as real[];
    create function extensions.vector_dims(extensions.vector) returns int
      language sql immutable as $$ select cardinality($1) $$;
    create table private.openjiuwen_vector_collections(
      collection_name text primary key, metadata_json jsonb not null);
    create table private.openjiuwen_memory_vectors(
      collection_name text, doc_id text, scope_id text, user_id text, content text,
      embedding extensions.vector, metadata jsonb, primary key(collection_name,doc_id));
  `);
  await db.exec(readFileSync("src/test/agreement-vector-reuse.sql", "utf8"));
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

async function card(content = "weekend walk") {
  const id = crypto.randomUUID();
  await db.query(
    `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content)
     values($1,$2,$3,$4,$5)`,
    [id, space, owner, peer, content],
  );
  return id;
}

const processShared = () => value("public.process_shared_extraction()");

it("keeps batch validation and formatting private and preserves guarded shared text", async () => {
  for (const name of [
    "private.valid_vector_roots(uuid[])",
    "private.invalidate_consent_memories(uuid[])",
    "private.format_validated_shared_memory(private.memory_units)",
  ]) {
    for (const role of ["anon", "authenticated", "service_role"]) {
      expect(await value("has_function_privilege($1,$2,'execute')", [role, name])).toBe(false);
    }
  }
  await card();
  expect(await processShared()).toEqual({ done: true });
  const id = await value<string>("select result_id from private.memory_outbox where status='done'");
  const text = await value<string>("private.shared_memory_text($1)", [id]);
  expect(text).toContain("weekend walk");
  await db.exec("set local role service_role");
  expect(await value("public.claim_vector_changes(null,1)")).toMatchObject([
    { id, content: text, version: 1 },
  ]);
  await db.exec("reset role");
  await value(
    "public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'],now())",
    [space],
  );
  expect(await value("private.shared_memory_text($1)", [id])).toBeNull();
  expect(await value("public.verify_confirmed_memory_versions($1::jsonb)", [
    JSON.stringify([{ id, version: 1 }]),
  ])).toEqual([]);
});

it("preserves shared comparison re-extraction when both roots lose validity", async () => {
  const ids: string[] = [];
  for (const text of ["parent", "child"]) {
    const source = await card(text);
    expect(await processShared()).toEqual({ done: true });
    ids.push(await value<string>(
      "select result_id from private.memory_outbox where source_id=$1 and status='done'",
      [source],
    ));
  }
  await db.query("insert into private.memory_comparison_dependencies values ($2,$1,1)", ids);
  await db.query("select private.invalidate_consent_memories($1::uuid[])", [ids]);
  expect(await count(`generation_key like '%:comparison:${ids[0]}:2' and event_type='upsert'`)).toBe(1);
  expect(await count("event_type='purge'")).toBe(2);
  expect(await value(`select count(*)::int from private.memory_units
    where lifecycle_state='inactive' and version=2`)).toBe(2);
});

it("covers direct and snapshot-only grants without letting old aggregate snapshots overrule current sources", async () => {
  const ids: string[] = [];
  for (const text of ["direct", "missing edge", "current"]) {
    const source = await card(text);
    expect(await processShared()).toEqual({ done: true });
    ids.push(await value<string>(
      "select result_id from private.memory_outbox where source_id=$1 and status='done'",
      [source],
    ));
  }
  await db.exec(`
    delete from private.memory_dependencies where memory_id in ('${ids[1]}','${ids[2]}');
    update private.memory_sources set source_authorization=case when memory_id='${ids[2]}'
      then private.memory_source_authorization(source_table,source_id) else null end;
    update private.memory_units set authorization_snapshot='{}'
      where id in ('${ids[1]}','${ids[2]}');
    -- Prepare one current source snapshot for the next consent version
    -- without repairing its deliberately stale aggregate snapshot.
    update private.memory_sources s set source_authorization=(
      select jsonb_set(s.source_authorization,'{consents}',jsonb_agg(
        case when e->>'id'=c.id::text then jsonb_set(e,'{version}',to_jsonb(c.version+1))
        else e end order by pos))
      from private.memory_consents c,
        jsonb_array_elements(s.source_authorization->'consents') with ordinality a(e,pos)
      where c.owner_id='${peer}' and c.relationship_id='${space}' and c.purpose='space_memory'
    ) where s.memory_id='${ids[2]}';
    update private.memory_consents set enabled=true
      where owner_id='${peer}' and relationship_id='${space}' and purpose='space_memory';
  `);
  expect(await value(`select array_agg(lifecycle_state order by pos)
    from unnest($1::uuid[]) with ordinality r(id,pos) join private.memory_units using(id)`,
    [ids])).toEqual(["inactive", "inactive", "active"]);
});

it("processes one source per service call and keeps the lease and evidence in PostgreSQL", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value("has_function_privilege($1,$2,'execute')", [
        role,
        "public.process_shared_extraction()",
      ]),
    ).toBe(role === "service_role");
  }
  await stale(1, 32);
  const content = "周末🚲".repeat(65);
  const id = await card(content);
  await card();
  await db.exec("set local role service_role");
  expect(await processShared()).toEqual({ skipped: 32 });
  expect(await processShared()).toEqual({ done: true });
  await db.exec("reset role");
  expect(await count("status='pending'")).toBe(1);
  expect(await processShared()).toEqual({ done: true });
  expect(await processShared()).toBeNull();
  expect(await count("status='done' and context_token=lease_token and attempts=1")).toBe(2);
  expect(
    await value(
      `select m.factual_basis from private.memory_outbox e
       join private.memory_units m on m.id=e.result_id
       where e.source_id=$1 and m.content=$2 and private.memory_unit_valid(m.id)`,
      [id, content],
    ),
  ).toEqual([{ source_id: id, quote: Array.from(content).slice(0, 160).join("") }]);
  expect(await value("select count(*)::int from private.vector_changes")).toBe(2);
  await value(
    "public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'],now())",
    [space],
  );
  expect(await value("exists(select from private.vector_changes)")).toBe(false);
});

it("limits vector rechecks to requested matching IDs and still rejects revoked sources", async () => {
  const source = await card();
  await card("unrelated source");
  expect(await processShared()).toEqual({ done: true });
  expect(await processShared()).toEqual({ done: true });
  const item = await value<{ id: string; version: number }>(
    `select jsonb_build_object('id',m.id,'version',m.version)
     from private.memory_outbox e join private.memory_units m on m.id=e.result_id
     where e.source_id=$1`,
    [source],
  );
  const verify = (items: unknown[]) =>
    value("public.verify_confirmed_memory_versions($1::jsonb)", [JSON.stringify(items)]);
  const staleItem = { ...item, version: item.version + 1 };
  const pruneCheck = { id: item.id, version: null };
  await db.exec("set local role service_role");
  expect(await verify([])).toEqual([]);
  expect(await verify([staleItem])).toEqual([]);
  expect(await verify([item, item, staleItem])).toEqual([item.id]);
  expect(await verify([pruneCheck])).toEqual([item.id]);
  await db.exec("reset role");
  await value(
    "public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'],now())",
    [space],
  );
  expect(await verify([item, pruneCheck])).toEqual([]);
});

it("preserves a live legacy claim and rejects its token after a new worker recovers it", async () => {
  await card();
  const job = await value<{ id: string; token: string }>("public.claim_extraction_job()");
  expect(await processShared()).toBeNull();
  await db.exec("update private.memory_outbox set lease_until=now()-interval '1 second'");
  expect(await processShared()).toEqual({ done: true });
  expect(await count("status='done' and attempts=2")).toBe(1);
  await expect(
    value("public.finish_extraction_job($1,$2,'{}')", [job.id, job.token]),
  ).rejects.toThrow("FORBIDDEN");
});

it("rolls back a partial index, defers the failed event and processes its successor", async () => {
  await card();
  await db.exec(`
    create function private.test_reject_index() returns trigger language plpgsql as $$
      begin raise exception 'INVALID_EVIDENCE'; end $$;
    create trigger test_reject_index before insert on private.memory_sources
      for each row execute function private.test_reject_index();
  `);
  expect(await processShared()).toEqual({ failed: true });
  expect(await value("exists(select from private.memory_units)")).toBe(false);
  expect(await value("exists(select from private.vector_changes)")).toBe(false);
  expect(await count("status='pending' and attempts=1 and retry_at>now() and lease_token is null")).toBe(1);
  expect(await processShared()).toBeNull();
  await db.exec("drop trigger test_reject_index on private.memory_sources");
  await card();
  expect(await processShared()).toEqual({ done: true });
  expect(await count("status='pending' and attempts=1")).toBe(1);
});

it("propagates lock failures without spending a retry", async () => {
  await card();
  await db.exec(`
    create function private.test_lock_failure() returns trigger language plpgsql as $$
      begin raise lock_not_available; end $$;
    create trigger test_lock_failure before insert on private.memory_sources
      for each row execute function private.test_lock_failure();
    savepoint before_call;
  `);
  await expect(processShared()).rejects.toMatchObject({ code: "55P03" });
  await db.exec("rollback to savepoint before_call");
  expect(await count("status='pending' and attempts=0")).toBe(1);
});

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

async function sharedSource(table: string) {
  if (table === "relationship_wish_cards") return card();
  for (const uid of [owner, peer]) {
    await value("set_config('request.jwt.claim.sub',$1,true)", [uid]);
    await value(
      "public.set_memory_consent('space_memory',true,$1,array[$2],'2000-01-01')",
      [space, table],
    );
  }
  const source = crypto.randomUUID();
  const parent = crypto.randomUUID();
  if (table === "lightweight_agreements") {
    await db.query(
      `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status)
       values($1,$2,$3,$4,'weekend walk','accepted')`,
      [parent, space, owner, peer],
    );
    await db.query(
      `insert into public.lightweight_agreements(id,card_id,relationship_id,title)
       values($1,$2,$3,'weekend walk')`,
      [source, parent, space],
    );
  } else {
    await db.query(
      `insert into public.negotiations(id,relationship_id,created_by,topic,status,current_version)
       values($1,$2,$3,'weekend walk','AGREED',1)`,
      [parent, space, owner],
    );
    await db.query(
      `insert into public.proposals(id,negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status)
       values($1,$2,$3,1,'weekend walk','outdoors','sunshine','[]','agreed')`,
      [source, parent, space],
    );
  }
  return source;
}

it.each(["relationship_wish_cards", "lightweight_agreements", "proposals"])(
  "reads live authorization once per %s stage and keeps completed retries idempotent",
  async (table) => {
    const source = await sharedSource(table);
    await db.exec("set local track_functions = 'all'");
    const checks = () =>
      value<number>(`select coalesce(sum(calls),0)::int from pg_stat_xact_user_functions
      where funcid='private.memory_source_authorization(text,uuid)'::regprocedure`);
    const initial = await checks();
    const job = await value<{ id: string; token: string }>(
      "public.claim_extraction_job()",
    );
    expect(await checks()).toBe(initial + 1);
    const args = [job.id, job.token];
    expect(
      await value("public.extraction_job_context($1,$2)", args),
    ).toMatchObject({
      root_id: source,
    });
    expect(await checks()).toBe(initial + 2);
    const finish = () =>
      value("public.finish_extraction_job($1,$2,$3)", [
        ...args,
        {
          type: "shared_fact",
          concise_content: "weekend walk",
          factual_basis: [{ source_id: source, quote: "weekend walk" }],
        },
      ]);
    const memory = await finish();
    expect(memory).toEqual(expect.any(String));
    expect(await checks()).toBe(initial + 3);
    expect(await finish()).toBe(memory);
    expect(await checks()).toBe(initial + 3);
    expect(await value("private.memory_unit_valid($1)", [memory])).toBe(true);
  },
);

it.each(
  (["revocation", "snapshot", "revision", "deletion"] as const).flatMap(
    (reason) =>
      ["claim", "context", "finish"].map((step) => ({ reason, step })),
  ),
)(
  "checks $reason before $step after a skipped page",
  async ({ reason, step }) => {
    await stale(1, 32);
    const source = await card();
    expect(await claim()).toEqual({ skipped: 32 });
    const invalidate = async () => {
      if (reason === "revocation") {
        return value(
          "public.set_memory_consent('space_memory',false,$1,array['relationship_wish_cards'],now())",
          [space],
        );
      }
      const changes = {
        snapshot: `update private.memory_outbox
          set authorization_snapshot=authorization_snapshot||'{"stale":true}'`,
        revision:
          "update private.memory_outbox set source_version=source_version+1",
        deletion: "update private.source_revisions set deleted=true",
      };
      await db.query(changes[reason] + " where source_id=$1", [source]);
    };
    if (step === "claim") {
      await invalidate();
      expect(await claim()).toBeNull();
      expect(await count("status='cancelled'")).toBe(33);
      return;
    }
    const job = await value<{ id: string; token: string }>(
      "public.claim_extraction_job()",
    );
    const read = () =>
      value("public.extraction_job_context($1,$2)", [job.id, job.token]);
    if (step === "context") {
      await invalidate();
      await expect(read()).rejects.toThrow("STALE_CONTEXT");
      return;
    }
    expect(await read()).toMatchObject({ root_id: source });
    await invalidate();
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

const pruneHistory = () => value<number>("public.prune_retention_backlog()");

it("limits retention to service callers and does not expose internal page helpers", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    for (const rpc of [
      "public.prune_retention_backlog()",
      "private.maintain_retention_page()",
      "private.prune_history_page()",
    ]) {
      expect(
        await value("has_function_privilege($1,$2,'execute')", [role, rpc]),
      ).toBe(role === "service_role" && rpc.startsWith("public."));
    }
  }
});

it("bounds terminal evidence and keeps retention independent of the authorization sweep", async () => {
  await stale(1, 540);
  await db.exec(`
    update private.memory_outbox set created_at=now()-interval '31 days';
    update private.memory_outbox set status='done',context_token=gen_random_uuid(),
      created_at=now()-interval '8 days' where generation_key::int<=501;
  `);
  await sweep();
  expect(await count("context_token is not null")).toBe(1);
  const marker = () => value("select next_id from private.memory_outbox_sweep");
  const next = await marker();
  expect(next).toBeTruthy();
  // The sweep cancelled 32 expired invalid events. The history page
  // removes those rows plus one leftover token, without visiting new work.
  expect(await count("status='cancelled'")).toBe(32);
  expect(await pruneHistory()).toBe(33);
  expect(await count("status='cancelled'")).toBe(0);
  expect(await marker()).toBe(next);
  expect(await count("status='pending'")).toBe(7);
  expect(await count("status='done'")).toBe(501);
  expect(await pruneHistory()).toBe(0);
});

it("caps each history page, detaches replay references and preserves exact cutoffs", async () => {
  await db.exec(`
    insert into private.chat_input_snapshots(owner_id,relationship_id,history_ids,
        membership_epoch,processing_epoch,expires_at)
      select '${owner}','${space}','{}',1,1,now()-interval '8 days' from generate_series(1,501);
    insert into private.chat_requests(owner_id,request_id,relationship_id,mode,
        lease_until,snapshot_id,status)
      select owner_id,id,relationship_id,'stream',now(),id,'completed'
      from private.chat_input_snapshots;
    insert into private.memory_context_snapshots(owner_id,scene,items,expires_at)
      values('${owner}','personal_chat','[]',now()-interval '7 days');
    insert into private.memory_audit(operation,status,created_at)
      values ('old','done',now()-interval '366 days'),('boundary','done',now()-interval '365 days');
    insert into private.memory_outbox(event_type,generation_key,status,created_at)
      values ('upsert','running','running',now()-interval '31 days'),
        ('upsert','boundary','failed',now()-interval '30 days'),
        ('upsert','expired','cancelled',now()-interval '31 days');
    set local role service_role;
  `);
  expect(await pruneHistory()).toBe(502);
  expect(await pruneHistory()).toBe(1);
  expect(await pruneHistory()).toBe(0);
  await db.exec("reset role");
  expect(
    await value(
      "select count(*)::int from private.chat_requests where snapshot_id is null",
    ),
  ).toBe(501);
  expect(
    await value("select count(*)::int from private.memory_context_snapshots"),
  ).toBe(1);
  expect(await count("generation_key in ('running','boundary')")).toBe(2);
  expect(
    await value(
      "exists(select from private.memory_audit where operation='boundary')",
    ),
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
