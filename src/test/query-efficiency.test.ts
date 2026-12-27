import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";

let db: PGlite;
const user = randomUUID();
const other = randomUUID();
const priorId = randomUUID();
const priorTicket = randomUUID();

async function value<T>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create role supabase_admin;
    create schema auth;
    create table auth.users (id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const migration of readdirSync("supabase/migrations").sort()) {
    if (migration === "202612140114_query_efficiency.sql") {
      // Upgrade a live queue, including a ticket already leased to a worker.
      await db.exec(`
        insert into auth.users(id) values ('${user}'), ('${other}');
        insert into private.memory_units(id, scope_type, owner_id, memory_type, content,
          authorization_snapshot, confirmation_state)
        values ('${priorId}', 'personal', '${user}', 'pattern', 'old', '{}', 'confirmed');
        update private.vector_changes set ticket='${priorTicket}', available_at='2099-01-01T00:00Z'
        where memory_id='${priorId}';
      `);
    }
    if (migration.endsWith(".sql")) {
      await db.exec(readFileSync(`supabase/migrations/${migration}`, "utf8"));
    }
  }
  await db.exec(`
    set role authenticated;
    set request.jwt.claim.sub = '${user}';
    select public.relationship_action('create', jsonb_build_object('name','test'||i,'type','friend'))
    from generate_series(1, 3) i;
    reset role;
    insert into public.ai_permissions(owner_id,scope,enabled,auto_enabled,processing_since)
    values ('${user}','memo',true,true,now()-interval '1 day')
    on conflict(owner_id,scope) do update set enabled=true,auto_enabled=true,processing_since=now()-interval '1 day';
    select public.set_memory_consent('source_memory', true, null,
      array['personal_items','private_notes'], now() - interval '1 day');
    set role authenticated;
    insert into public.personal_items(kind,content)
    select 'memo', 'source-'||i from generate_series(1, 40) i;
    reset role;
    create temp table samples as
      select gen_random_uuid() as mid, v.source_id as sid, v.revision as rev,
             private.memory_source_authorization(v.source_table, v.source_id) as aa,
             row_number() over (order by v.source_id) as n
      from private.source_revisions v where v.source_table = 'personal_items';
    insert into private.memory_units(id, scope_type, owner_id, memory_type, content,
      authorization_snapshot, context_tag, operation, confirmation_state, lifecycle_state, updated_at)
    select mid, 'personal', '${user}', 'pattern', 'memory-'||n, aa, 'event', 'ADD', 'confirmed',
      'active', now() - interval '1 day' from samples;
    insert into private.memory_sources(memory_id, source_table, source_id, source_version, source_authorization)
    select mid, 'personal_items', sid, rev, aa from samples;
  `);
}, 60000);

beforeEach(async () => {
  await db.exec("begin");
});
afterEach(async () => {
  await db.exec("rollback");
});
afterAll(async () => {
  await db.close();
});

it("builds each visible space once and summarizes its state in membership order", async () => {
  await db.exec(`
      create temp sequence state_calls;
      alter function public.shared_memory_state(uuid) rename to original_state;
      create function public.shared_memory_state(uuid) returns jsonb
      language plpgsql stable security definer set search_path = '' as $$
      begin
        perform nextval('pg_temp.state_calls'::regclass);
        return public.original_state($1) || jsonb_build_object('items', jsonb_build_array(
          jsonb_build_object('confirmation_state','confirmed','updated_at','2026-12-04'),
          jsonb_build_object('confirmation_state','candidate','updated_at','2026-12-02')
        ));
      end $$;
      set local role authenticated;
    `);
  const readSpaces = () =>
    value<{ relationship_id: string }[]>(
      "select public.shared_memory_overview() v",
    );
  const spaces = await readSpaces();
  expect(spaces).toHaveLength(3);
  expect(spaces.map((s) => s.relationship_id)).toEqual(
    await value(
      "select array_agg(id order by created_at,id) v from public.relationships",
    ),
  );
  for (const space of spaces) {
    expect(space).toMatchObject({
      pattern_count: 2,
      pending_count: 1,
      updated_at: "2026-12-04",
    });
    expect(space).not.toHaveProperty("items");
  }
  await db.exec(`set local request.jwt.claim.sub = '${other}'`);
  expect(await readSpaces()).toEqual([]);
  await db.exec("reset role");
  expect(
    (await db.query("select last_value::int n from pg_temp.state_calls")).rows,
  ).toEqual([{ n: 3 }]);
});

it("extracts each approved record once, preserving content, timestamp and ownership checks", async () => {
  const { mid, sid, content } = (
    await db.query<{ mid: string; sid: string; content: string }>(
      "select s.mid, s.sid, p.content from samples s join public.personal_items p on p.id=s.sid where s.n=1",
    )
  ).rows[0];
  await db.exec(`
      create temp sequence source_calls;
      alter function private.extraction_record(text,uuid) rename to original_record;
      create function private.extraction_record(text,uuid) returns jsonb language plpgsql stable
      security definer set search_path = '' as $$
      begin
        perform nextval('pg_temp.source_calls'::regclass);
        return private.original_record($1, $2);
      end $$;
      set local role authenticated;
    `);
  const readSources = () =>
    db.query("select public.get_memory_sources($1) items", [mid]);
  expect((await readSources()).rows).toEqual([
    {
      items: [
        {
          table: "personal_items",
          id: sid,
          content,
          created_at: expect.any(String),
        },
      ],
    },
  ]);
  await db.exec("reset role");
  expect(
    (await db.query("select last_value::int n from pg_temp.source_calls")).rows,
  ).toEqual([{ n: 1 }]);
  await db.exec(
    `set local role authenticated; set local request.jwt.claim.sub = '${other}'`,
  );
  await expect(readSources()).rejects.toThrow("FORBIDDEN");
});

it("checks eligibility before limiting both chat and review, including ties and missing content", async () => {
  const rid = await value<string>(
    "select id v from public.relationships order by id limit 1",
  );
  const expected = await value<string[]>(
    "select array_agg(mid order by mid) v from samples",
  );
  // All 40 authorized memories have the same timestamp. Put 35 invalid rows
  // ahead of those ties so premature limiting would miss the entire page.
  await db.exec(`
    create temp table invalid as select gen_random_uuid() as bad, * from samples where n <= 35;
    insert into private.memory_units(id, scope_type, owner_id, memory_type, content,
      authorization_snapshot, confirmation_state, valid_until)
    select bad, 'personal', '${user}', 'pattern', case when n=1 then null else 'expired' end,
           aa, 'confirmed', case when n>1 then now()-interval '1 hour' end from invalid;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
    select bad,'personal_items',sid,rev,aa from invalid;
  `);
  type Item = { id: string; field: string };
  const chat = () =>
    value<Item[]>("select public.chat_recall_ledger($1,$2) v", [user, rid]);
  const review = () =>
    value<Item[]>(
      "select private.capture_personal_memory($1,null,'memo_review',now()+interval '1 hour')->'memories' v",
      [user],
    );
  expect((await chat()).map((x) => x.id)).toEqual(expected.slice(0, 32));
  expect((await review()).map((x) => x.id)).toEqual(expected.slice(0, 12));
  await db.exec(
    `update private.memory_consents set enabled=false where owner_id='${user}' and purpose='source_memory'`,
  );
  expect(await chat()).toEqual([]);
  expect(await review()).toEqual([]);
  await expect(
    value("select public.chat_recall_ledger($1,$2) v", [other, rid]),
  ).rejects.toThrow("FORBIDDEN");
});

it("bounds checks on the latest portraits in chat, reviews and consolidation", async () => {
  const rid = await value<string>(
    "select id v from public.relationships order by id limit 1",
  );
  await db.exec(`
    create temp table recent as
      select gen_random_uuid() as mid, sid, rev, aa, n+40*i as rank
      from samples cross join generate_series(0,7) i;
    insert into private.memory_units(id,scope_type,owner_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at)
    select mid,'personal','${user}','pattern','portrait '||rank,aa,'confirmed',
           now() - rank*interval '1 second' from recent;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
    select mid,'personal_items',sid,rev,aa from recent;
    analyze private.memory_units;
    analyze private.memory_sources;
    analyze private.source_revisions;
    analyze private.memory_consents;

    -- Count full authorization calls without depending on machine timing.
    create temp sequence validations;
    alter function private.memory_unit_valid(uuid) rename to original_valid;
    create function private.memory_unit_valid(uuid) returns boolean
    language plpgsql stable security definer set search_path='' as $$
    begin
      perform nextval('pg_temp.validations'::regclass);
      return private.original_valid($1);
    end $$;
  `);
  const checks = () =>
    value<number>("select last_value::int v from pg_temp.validations");
  const expected = await value<string[]>(
    "select array_agg(mid order by rank) v from recent",
  );
  const chat = await value<{ id: string }[]>(
    "select public.chat_recall_ledger($1,$2) v",
    [user, rid],
  );
  expect(chat.map((x) => x.id)).toEqual(expected.slice(0, 32));
  // Allow the incremental sort to read ahead, but never validate the entire history.
  expect(await checks()).toBeGreaterThanOrEqual(32);
  expect(await checks()).toBeLessThan(80);
  await db.exec("alter sequence pg_temp.validations restart with 1");
  const review = await value<{ id: string }[]>(
    "select private.capture_personal_memory($1,null,'memo_review',now()+interval '1 hour')->'memories' v",
    [user],
  );
  expect(review.map((x) => x.id)).toEqual(expected.slice(0, 12));
  expect(await checks()).toBeGreaterThanOrEqual(12);
  expect(await checks()).toBeLessThan(80);
  await db.exec("alter sequence pg_temp.validations restart with 1");
  const [batch] = await value<{ existing_memories: { id: string }[] }[]>(
    "select public.list_cross_source_candidates() v",
  );
  expect(batch.existing_memories.map((x) => x.id)).toEqual(
    expected.slice(0, 25),
  );
  expect(await checks()).toBeGreaterThanOrEqual(25);
  expect(await checks()).toBeLessThan(80);
}, 15000);

type Lease = { id: string; ticket: string; content: string | null };
const claim = (owner: string | null, limit = 32) =>
  value<Lease[]>("select public.claim_vector_changes($1,$2) v", [owner, limit]);

const verifyVersions = (ids: string[]) =>
  value<string[]>("select public.verify_confirmed_memory_versions($1::jsonb) v", [
    JSON.stringify(ids.map((id) => ({ id, version: 1 }))),
  ]);

const overviewCount = () => value<number>(
  "select (public.personal_memory_state(true,true)->>'portrait_count')::int v",
);

async function checkCount(expected?: number) {
  const prior = await value<number>(`
    select count(*)::int v from private.memory_units m
     where owner_id=auth.uid() and scope_type='personal' and lifecycle_state='active'
       and content is not null and not exists(
         select from private.memory_sources s where s.memory_id=m.id and s.source_table='profile_entries')
       and private.memory_unit_valid(m.id)`);
  expect(await overviewCount()).toBe(prior);
  if (expected !== undefined) expect(prior).toBe(expected);
}

it("counts visible portraits across pages and reuses only equivalent source grants", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(await value("select has_function_privilege($1,'private.personal_portrait_count(uuid)','execute') v", [role])).toBe(false);
  }
  await db.exec(`
    create temp sequence grant_checks;
    alter function private.memory_source_authorization(text,uuid) rename to original_authorization;
    create function private.memory_source_authorization(p_table text,p_source uuid)
    returns jsonb language plpgsql stable security definer set search_path='' as $$
    begin
      perform nextval('pg_temp.grant_checks'::regclass);
      return private.original_authorization(p_table,p_source);
    end $$;
    set local role authenticated;
  `);
  expect(await value("select public.personal_memory_state(true,false)->'portrait_count' v")).toBeNull();
  expect(await value("select public.personal_memory_state(false,false)->'portrait_count' v")).toBeNull();
  expect(await overviewCount()).toBe(40);
  await db.exec("reset role");
  expect(await value("select last_value::int v from pg_temp.grant_checks")).toBe(1);
  await db.exec(`
    update private.memory_units set valid_until=now()-interval '1 second' where id=(select mid from samples where n=1);
    update private.memory_sources set source_version=source_version+1 where memory_id=(select mid from samples where n=2);
    update private.memory_sources set source_authorization='{}' where memory_id=(select mid from samples where n=3);
    insert into private.memory_suppressions(owner_id,source_table,source_id)
      select '${user}','personal_items',sid from samples where n=4;
    update private.memory_units set confirmation_state='candidate' where id=(select mid from samples where n=5);
    update private.memory_units set lifecycle_state='archived' where id=(select mid from samples where n=6);
    update private.source_revisions set forget_epoch=forget_epoch+1 where source_table='personal_items'
      and source_id=(select sid from samples where n=7);
    update private.source_revisions set deleted=true where source_table='personal_items'
      and source_id=(select sid from samples where n=8);
    update private.source_revisions set origin_at='1990-01-01' where source_table='personal_items'
      and source_id=(select sid from samples where n=9);
  `);
  await checkCount(32);
  const rows = await value<number>(`
    with first_page as (select public.personal_portraits(false,null,null,null)->'memories' as items)
    select jsonb_array_length(items)+jsonb_array_length(public.personal_portraits(
      false,(items->-1->>'updated_at')::timestamptz,(items->-1->>'id')::uuid,null)->'memories') v
    from first_page`);
  expect(rows).toBe(32);
  await db.exec(`set local request.jwt.claim.sub='${other}'`);
  await checkCount(0);
  await db.exec(`set local request.jwt.claim.sub='${user}';
    update private.memory_consents set enabled=false where owner_id='${user}' and purpose='source_memory'`);
  await checkCount(0);
});

it("checks each mixed source even when tables share an ID and comparison inputs expire", async () => {
  await db.exec(`
    insert into public.private_notes(id,owner_id,relationship_id,content)
    select sid,'${user}',r.id,'note' from samples cross join
      (select id from public.relationships where created_by='${user}' limit 1) r where n=1;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select mid,'private_notes',v.source_id,v.revision,private.memory_source_authorization('private_notes',v.source_id)
        from samples cross join private.source_revisions v where n<=3 and v.source_table='private_notes';
    update private.memory_units set authorization_snapshot='{}' where id=(select mid from samples where n=1);
    insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
      select a.mid,b.mid,1 from samples a join samples b on a.n=b.n+1 where a.n in (4,5,6);
  `);
  await checkCount(40);
  await db.exec(`update private.memory_sources set source_authorization='{}'
    where source_table='private_notes' and memory_id=(select mid from samples where n=2)`);
  await checkCount(39);
  await db.exec(`update private.memory_units set valid_until=now()-interval '1 minute'
    where id=(select mid from samples where n=3)`);
  await checkCount(35);
  await db.exec(`insert into private.memory_suppressions(owner_id,source_table,source_id)
    select '${user}','private_notes',sid from samples where n=1`);
  await checkCount(34);
  await db.exec(`insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
    select a.mid,b.mid,1 from samples a,samples b where (a.n,b.n) in ((7,8),(8,7))`);
  await checkCount(32);
});

it("requeues the retained evidence of mixed portraits without revoking unrelated notes", async () => {
  const note = randomUUID();
  await db.exec(`
    insert into public.private_notes(id,owner_id,relationship_id,content)
      select '${note}','${user}',id,'note' from public.relationships where created_by='${user}' limit 1;
    delete from private.memory_sources where memory_id in (select mid from samples where n in (2,3));
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select mid,'private_notes','${note}',v.revision,private.memory_source_authorization('private_notes','${note}')
        from samples cross join private.source_revisions v
       where n<=3 and v.source_table='private_notes' and v.source_id='${note}';
    insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
      select a.mid,b.mid,1 from samples a,samples b where a.n=2 and b.n=1;
    delete from private.portrait_changes where source_id='${note}';
    update private.memory_consents set source_tables=array['private_notes']
      where owner_id='${user}' and purpose='source_memory';
  `);
  expect(await value(`select array_agg(m.lifecycle_state order by n) v
    from samples join private.memory_units m on m.id=mid where n<=3`))
    .toEqual(["inactive", "inactive", "active"]);
  expect(await value(`select count(*)::int v from private.portrait_changes
    where owner_id='${user}' and source_table='private_notes' and source_id='${note}'`)).toBe(1);
  expect(await value(`select count(*)::int v from private.portrait_changes
    where owner_id='${user}' and source_table='personal_items'`)).toBe(0);
});

it("revokes a source in one pass through shared context, blocked bridges and cycles", async () => {
  const [root, bridge, leaf] = [randomUUID(), randomUUID(), randomUUID()];
  await db.exec(`
    insert into private.context_artifacts(artifact_kind,artifact_id,owner_id,context_allowed)
    values ('cache','${root}','${user}',true), ('cache','${bridge}','${user}',false),
           ('cache','${leaf}','${user}',true), ('agent_message','${leaf}','${other}',true);
    insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
      select 'cache','${root}','memory','memory_units',mid from samples;
    insert into private.context_dependencies(artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id)
    values ('cache','${bridge}','artifact','cache','${root}'),
           ('cache','${leaf}','artifact','cache','${bridge}'),
           ('cache','${root}','artifact','cache','${leaf}');
    create temp sequence context_writes;
    create function pg_temp.count_write() returns trigger language plpgsql as $$
      begin perform nextval('pg_temp.context_writes'); return null; end $$;
    create trigger count_write after update on private.context_artifacts
      for each row execute function pg_temp.count_write();
    insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
      select a.mid,b.mid,1 from samples a,samples b where a.n=1 and b.n=2;
    update private.memory_units set lifecycle_state=case when s.n=3 then 'paused' else 'archived' end
      from samples s where id=s.mid and s.n in (3,4);
    insert into private.memory_outbox(event_type,memory_id,generation_key,status)
      select 'purge',mid,mid::text,'done' from samples where n=5;
    set local role authenticated;
    select public.apply_memory_consents('${user}',jsonb_build_array(jsonb_build_object(
      'scope','source_memory','sources','{"personal_items":false}'::jsonb,
      'expected_version',(select (c->>'version')::bigint from jsonb_array_elements(
        public.list_memory_consents()) c where c->>'purpose'='source_memory'))));
    reset role;
  `);
  expect(await value("select last_value::int v from pg_temp.context_writes")).toBe(2);
  expect(await value(`select array_agg(artifact_kind) v from private.context_artifacts
    where context_allowed and artifact_id in ('${root}','${bridge}','${leaf}')`)).toEqual(["agent_message"]);
  expect(await value(`select count(*)::int v from samples s join private.memory_units m on m.id=s.mid
    where version=2 and lifecycle_state='inactive'`)).toBe(40);
  expect(await value(`select count(*)::int v from private.memory_outbox o join samples s on s.mid=o.memory_id
    where event_type='purge' and generation_key=s.mid::text and (s.n<>5 or status='done')`)).toBe(40);
  expect(await value("select count(*)::int v from private.vector_changes join samples on mid=memory_id")).toBe(0);
  expect(await value(`select count(*)::int v from private.memory_audit a join samples s on a.memory_id=s.mid
    where operation='memory_change' and change_summary->>'to_version'='2'`)).toBe(40);
  expect(await value(`select lifecycle_state v from private.memory_units where id='${priorId}'`)).toBe("active");
});

it("shares each source check inside a vector batch and rechecks it on the next statement", async () => {
  const [a, b, c, d, leaf] = await value<string[]>(
    "select array_agg(mid order by n) v from samples where n<=5",
  );
  await db.exec(`
    update private.memory_sources set source_id = (select sid from samples where n=1)
      where memory_id='${b}';
    insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version) values
      ('${a}','${c}',1), ('${a}','${d}',1), ('${b}','${d}',1),
      ('${c}','${leaf}',1), ('${d}','${leaf}',1);
    create temp sequence source_checks;
    alter function private.memory_source_authorization(text,uuid) rename to original_authorization;
    create function private.memory_source_authorization(p_table text, p_source uuid)
    returns jsonb language plpgsql stable security definer set search_path='' as $$
    begin
      perform nextval('pg_temp.source_checks'::regclass);
      return private.original_authorization(p_table,p_source);
    end $$;
  `);
  const roots = [a, b];
  const compare = async (expected: string[]) => {
    const actual = await verifyVersions(roots);
    const scalar = await value<string[]>(
      `select array(select id from unnest($1::uuid[]) r(id)
                    where private.memory_unit_valid(id) order by id) v`,
      [roots],
    );
    expect(actual).toEqual(scalar);
    expect(actual).toEqual([...expected].sort());
  };
  expect(await verifyVersions(roots)).toEqual([...roots].sort());
  // Five distinct memories, with one source shared by both roots.
  expect(await value("select last_value::int v from pg_temp.source_checks")).toBe(4);
  await compare(roots);
  await db.query(
    "update private.memory_sources set source_authorization='{}' where memory_id=$1",
    [b],
  );
  await compare([a]);
  await db.query(
    "update private.memory_sources set source_authorization=null where memory_id=$1",
    [b],
  );
  // The diamond reaches the same leaf through two different versions.
  await db.query(
    "update private.memory_comparison_dependencies set input_version=2 where memory_id=$1",
    [c],
  );
  await compare([b]);
  await db.query(
    "update private.memory_comparison_dependencies set input_version=1 where memory_id=$1",
    [c],
  );
  await db.query(
    "insert into private.memory_comparison_dependencies values ($1,$2,1)",
    [c, a],
  );
  await compare([b]);
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 hour' where id=$1",
    [leaf],
  );
  await compare([]);
});

it("filters invalid dependencies on lease and rechecks consent before vector writes", async () => {
  const [a, b, leaf] = await value<string[]>(
    "select array_agg(mid order by n) v from samples where n<=3",
  );
  await db.query("delete from private.vector_changes where memory_id not in ($1,$2)", [a, b]);
  await db.query(
    "insert into private.memory_comparison_dependencies values ($1,$3,1),($2,$3,2)",
    [a, b, leaf],
  );
  await db.exec("set local role service_role");
  const batch = await claim(user);
  expect(batch).toHaveLength(2);
  expect(batch.find((x) => x.id === a)).toMatchObject({ content: "memory-1" });
  expect(batch.find((x) => x.id === b)).toMatchObject({ content: null });
  expect(await verifyVersions([a, b])).toEqual([a]);
  await db.exec("reset role");
  await db.query(
    "update private.memory_consents set enabled=false where owner_id=$1 and purpose='source_memory'",
    [user],
  );
  await db.exec("set local role service_role");
  expect(await verifyVersions([a, b])).toEqual([]);
});

it("preserves an existing lease and fills routing for maintenance inserts", async () => {
  expect(
    await value(
      "select ticket v from private.vector_changes where memory_id=$1 and route_id=$2 and available_at='2099-01-01T00:00Z'",
      [priorId, user],
    ),
  ).toBe(priorTicket);
  expect(
    await value("select public.ack_vector_changes(array[$1::uuid]) v", [
      priorTicket,
    ]),
  ).toBe(1);
  await db.query("insert into private.vector_changes(memory_id) values($1)", [
    priorId,
  ]);
  expect(
    await value(
      "select route_id v from private.vector_changes where memory_id=$1",
      [priorId],
    ),
  ).toBe(user);
  expect(await claim(other)).toEqual([]);
  await db.query("update private.memory_units set owner_id=$1 where id=$2", [
    other,
    priorId,
  ]);
  const [taken] = await claim(other);
  expect(taken).toMatchObject({ id: priorId, content: null });
  await db.query(
    "update private.memory_units set version=version+1 where id=$1",
    [priorId],
  );
  expect(
    await value("select public.ack_vector_changes(array[$1::uuid]) v", [
      taken.ticket,
    ]),
  ).toBe(0);
  expect((await claim(other))[0].ticket).not.toBe(taken.ticket);
});

it("leases across eligible personal and active shared queues in date order, rechecking original ownership", async () => {
  const rid = await value<string>(
    "select id v from public.relationships order by id limit 1",
  );
  const mine = await value<string>("select mid v from samples where n=1");
  const shared = randomUUID();
  const foreign = randomUUID();
  await db.exec(`
    delete from private.vector_changes where memory_id<>'${mine}';
    insert into private.memory_units(id,owner_id,relationship_id,scope_type,content,memory_type,confirmation_state,authorization_snapshot)
    values ('${shared}',null,'${rid}','shared','test','pattern','confirmed','{}'),
           ('${foreign}','${other}',null,'personal','test','pattern','confirmed','{}');
    -- An obsolete route or UUID collision must never authorize a lease.
    update private.vector_changes set route_id='${user}', available_at=now()-interval '2 days' where memory_id='${foreign}';
    update private.vector_changes set available_at=now()-interval '1 day' where memory_id='${shared}';
  `);
  expect((await claim(user, 1)).map((x) => x.id)).toEqual([shared]);
  expect((await claim(user, 1))[0]).toMatchObject({
    id: mine,
    content: expect.stringMatching(/^memory-/),
  });
  expect(await claim(user)).toEqual([]);
  await db.query(
    "update public.relationships set status='closed' where id=$1",
    [rid],
  );
  // Closing a space invalidates its records and normally removes the ticket.
  // Simulate a delayed maintenance insert for the same record.
  await db.query(
    "insert into private.vector_changes(memory_id) values($1) on conflict(memory_id) do update set available_at=now()",
    [shared],
  );
  expect(await claim(user)).toEqual([]);
  expect((await claim(null)).map((x) => x.id).sort()).toEqual(
    [shared, foreign].sort(),
  );
});

it("returns an empty foreground lease without scanning another owner's vector backlog", async () => {
  await db.exec(`
    insert into private.memory_units(owner_id,scope_type,content,memory_type,confirmation_state,authorization_snapshot)
    select '${user}','personal','backlog '||i,'pattern','confirmed','{}' from generate_series(1,2000) i;
    analyze private.vector_changes;
    analyze private.memory_units;
  `);
  const reads = () =>
    value<number>(`
    select sum(seq_tup_read+coalesce(idx_tup_fetch,0))::int v
    from pg_stat_xact_user_tables where schemaname='private' and relname in ('vector_changes','memory_units')
  `);
  const before = await reads();
  // Include repeated executions after PostgreSQL considers a generic plan.
  for (let i = 0; i < 10; i++) expect(await claim(other)).toEqual([]);
  expect(await reads()).toBe(before);
  expect(await claim(null, 999)).toHaveLength(64);
}, 15000);

it("indexes non-null due dates while keeping undated and completed month entries", async () => {
  await db.exec(`
    insert into public.personal_items(owner_id,kind,content,due_at,created_at,completed_at)
    values
      ('${user}','todo','first','2025-09-01','2025-08-16T09:00+08',now()),
      ('${user}','todo','next','2025-10-01','2025-09-12T09:00+08',null),
      ('${user}','memo','undated',null,'2025-09-01T00:00+08',null),
      ('${user}','memo','late',null,'2025-10-01T00:00+08',null),
      ('${other}','todo','hidden','2025-09-01','2025-09-12T09:00+08',null);
    set local role authenticated;
  `);
  const month = `select content from public.personal_items where owner_id='${user}'
    and ((due_at >= '2025-09-01' and due_at < '2025-10-01')
       or (due_at is null and created_at >= '2025-09-01T00:00+08' and created_at < '2025-10-01T00:00+08'))
    order by id limit 500`;
  expect(
    (await db.query<{ content: string }>(month)).rows
      .map((x) => x.content)
      .sort(),
  ).toEqual(["first", "undated"]);
  // On the small fixture just check that a bounded due-date scan is available.
  await db.exec("set local enable_seqscan=off");
  const plan =
    await db.query(`explain (costs off) select due_at from public.personal_items
    where owner_id='${user}' and due_at >= '2025-09-01' and due_at < '2025-10-01' order by due_at`);
  expect(JSON.stringify(plan.rows)).toContain("personal_items_owner_due_month");
});
