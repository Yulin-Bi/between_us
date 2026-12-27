import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";

let db: PGlite;
const owner = randomUUID(),
  peer = randomUUID(),
  space = randomUUID(),
  other = randomUUID();
type Hint = { id: string; version: number };
type Hit = Hint & { content: string; field: string };
type Lease = { request: string; token: string };
let personal: Hint[], shared: Hint[];
async function value<T>(sql: string, args: unknown[] = []): Promise<T> {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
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
  // Keep real source versions, grants, membership epochs and snapshot guards.
  await db.exec(`
    insert into auth.users(id) values('${owner}'),('${peer}');
    insert into public.relationships(id,created_by,name,type)
      values('${space}','${owner}','one','friend'),('${other}','${owner}','two','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${space}','${owner}'),('${space}','${peer}'),('${other}','${owner}');
    set request.jwt.claim.sub='${owner}';
    select public.set_memory_consent('source_memory',true,null,
      array['personal_items','private_notes'],now()-interval '1 day');
    insert into public.personal_items(owner_id,kind,content) values('${owner}','memo','personal source');
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,kind,created_at)
      values(gen_random_uuid(),'${space}','${owner}','${peer}','shared source','message',clock_timestamp());
    create temp table samples as
      select gen_random_uuid() mid,i pos,r.source_table,r.source_id,r.revision,
        private.memory_source_authorization(r.source_table,r.source_id) aa
      from private.source_revisions r cross join generate_series(1,100)i
      where r.source_table in ('personal_items','relationship_wish_cards');
    insert into private.memory_units(id,scope_type,owner_id,relationship_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at,factual_basis)
      select mid,'personal','${owner}',null,'pattern','personal-'||pos,aa,'confirmed',
        now()-pos*interval '1 second','[]'::jsonb from samples where source_table='personal_items';
    insert into private.memory_units(id,scope_type,relationship_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at,factual_basis)
      select mid,'shared','${space}','shared_fact','shared-'||pos,aa,'confirmed',
        now()-pos*interval '1 second',jsonb_build_array(jsonb_build_object('source_id',source_id))
      from samples where source_table='relationship_wish_cards';
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select mid,source_table,source_id,revision,aa from samples;
  `);
  const hints = (source: string) =>
    value<Hint[]>(
      "select jsonb_agg(jsonb_build_object('id',mid,'version',1) order by pos) v from samples where source_table=$1",
      [source],
    );
  personal = await hints("personal_items");
  shared = await hints("relationship_wish_cards");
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

async function begin(): Promise<Lease> {
  await db.exec("reset role; set local role authenticated");
  const request = randomUUID();
  const token = await value<string>(
    "select public.begin_chat_request($1,$2,null,'synthetic')->>'token' v",
    [request, space],
  );
  expect(token).toBeTruthy();
  await db.exec("reset role; set local role service_role");
  return { request, token };
}
const context = (l: Lease) =>
  value<Hit[]>(
    "select public.chat_request_context($1,$2,$3)->'confirmed_memories' v",
    [owner, l.request, l.token],
  );
const extend = (hints: Hint[], l?: Partial<Lease>, user = owner, rid = space) =>
  value<Hit[]>("select public.extend_chat_recall($1,$2,$3,$4,$5) v", [
    user,
    rid,
    l?.request ?? null,
    l?.token ?? null,
    JSON.stringify(hints),
  ]);
const finish = (l: Lease, recalledMemories: Hint[]) =>
  value<string>(
    "select public.finish_chat_request($1,$2,$3,'synthetic','reply',$4)->>'assistantMessageId' v",
    [owner, l.request, l.token, { recalledMemories }],
  );

it.each(["personal", "shared"])("keeps both the initial snapshot and later hints inside %s", async (scope) => {
  const request = randomUUID();
  await db.exec("reset role;set local role authenticated");
  const token = await value<string>(
    "select public.begin_chat_request($1,$2,null,'synthetic',$3::jsonb)->>'token' v",
    [request,space,JSON.stringify({[scope]:true})],
  );
  await db.exec("reset role;set local role service_role");
  const lease = {request,token};
  const rows=await context(lease);
  const [allowed,denied]=scope==="personal"?[personal,shared]:[shared,personal];
  expect(rows).toHaveLength(32);
  expect(rows.every(row=>allowed.some(h=>h.id===row.id))).toBe(true);
  const extra=await extend([denied[65],allowed[65]],lease);
  expect(extra.map(h=>h.id)).toEqual([allowed[65].id]);
  await finish(lease,[allowed[65]]);
});

it("extends past both 32-row windows, in rank order and once per ID, with authoritative text", async () => {
  const l = await begin();
  const initial = await context(l);
  expect(initial).toHaveLength(64);
  const hints = [
    shared[99],
    personal[32],
    shared[99],
    personal[99],
    shared[32],
  ];
  expect(initial.filter((x) => hints.some((h) => x.id === h.id))).toEqual([]);
  const hits = await extend(hints, l);
  expect(hits.map((x) => x.content)).toEqual([
    "心里话：shared-100",
    "personal-33",
    "personal-100",
    "心里话：shared-33",
  ]);
  expect(hits.map((x) => x.field)).toEqual([
    "shared",
    "inferred",
    "inferred",
    "shared",
  ]);
  expect(await extend(hints, l)).toEqual(hits);
  expect(await context(l)).toHaveLength(68);
  const answer = await finish(l, [hits[0], hits[1]]);
  await db.exec("reset role");
  expect(
    await value<string[]>(
      "select array_agg(dependency_id order by dependency_id) v from private.context_dependencies where artifact_id=$1 and dependency_kind='memory'",
      [answer],
    ),
  ).toEqual([shared[99].id, personal[32].id].sort());
});
it("checks owner, space and version even for standalone reads", async () => {
  await db.exec("set local role service_role");
  const hints = [personal[99], shared[99]];
  expect((await extend(hints, undefined, peer)).map((x) => x.id)).toEqual([
    shared[99].id,
  ]);
  expect(
    (await extend(hints, undefined, owner, other)).map((x) => x.id),
  ).toEqual([personal[99].id]);
  expect(
    await extend([
      { ...personal[99], version: 2 },
      { id: randomUUID(), version: 1 },
    ]),
  ).toEqual([]);
  await expect(extend(hints, undefined, peer, other)).rejects.toThrow(
    "FORBIDDEN",
  );
});
it("caps each domain and never returns a new dependency beyond snapshot capacity", async () => {
  const l = await begin();
  const batch = (i: number) => [
    ...personal.slice(i, i + 12),
    ...shared.slice(i, i + 12),
  ];
  for (const i of [32, 38, 44, 50, 56, 62, 68]) {
    const hits = await extend(batch(i), l);
    expect(hits.filter((x) => x.field === "inferred")).toHaveLength(6);
    expect(hits.filter((x) => x.field === "shared")).toHaveLength(6);
  }
  expect(await extend(batch(74), l)).toHaveLength(1);
  expect(await context(l)).toHaveLength(149);
  expect(
    (await extend([personal[32], shared[99], personal[99]], l)).map(
      (x) => x.id,
    ),
  ).toEqual([personal[32].id]);
  expect(await context(l)).toHaveLength(149);

  await db.exec("reset role; set local role authenticated");
  await db.query("select public.set_chat_memory_access($1,false,1)", [owner]);
  const off = await begin();
  for (const i of [32, 44, 56, 68]) {
    const hits = await extend(batch(i), off);
    expect(hits.filter((x) => x.field === "inferred")).toHaveLength(6);
    expect(hits.filter((x) => x.field === "shared")).toHaveLength(6);
  }
  expect(await extend(batch(80), off)).toHaveLength(5);
  expect(await context(off)).toHaveLength(117);
  expect(
    (await extend([personal[32], shared[99], personal[99]], off)).map(
      (x) => x.id,
    ),
  ).toEqual([personal[32].id]);
  expect(await context(off)).toHaveLength(117);
}, 15000);
it("does not include a record added or updated after the request began", async () => {
  const l = await begin();
  await db.exec("reset role");
  await db.query(
    "update private.memory_units set updated_at=clock_timestamp() where id=$1",
    [personal[99].id],
  );
  await db.query(
    "update private.memory_units set created_at=clock_timestamp() where id=$1",
    [shared[99].id],
  );
  expect(await extend([personal[99], shared[99]], l)).toEqual([]);
  expect(await extend([personal[99], shared[99]])).toHaveLength(2);
});
it("requires both current grants and rejects stale leases after a participant revokes", async () => {
  const l = await begin();
  expect(await extend([shared[99]], l)).toHaveLength(1);
  await db.exec("reset role");
  await db.query(
    "update private.memory_consents set enabled=false where purpose='space_memory' and owner_id=$1 and relationship_id=$2",
    [peer, space],
  );
  expect(await extend([shared[99]])).toEqual([]);
  await expect(finish(l, [shared[99]])).rejects.toThrow("STALE_CONTEXT");
});
it("requires an unchanged version of every attached record at save time", async () => {
  const l = await begin();
  expect(await extend([personal[99]], l)).toHaveLength(1);
  await db.exec("reset role");
  await db.query(
    "update private.memory_units set version=version+1 where id=$1",
    [personal[99].id],
  );
  await expect(finish(l, [personal[99]])).rejects.toThrow("STALE_CONTEXT");
});
it("only grants expansion to the service role", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value<boolean>(
        "select has_function_privilege($1,'public.extend_chat_recall(uuid,uuid,uuid,uuid,jsonb)','EXECUTE') v",
        [role],
      ),
    ).toBe(role === "service_role");
  }
});
it("never expands explicit answers from a profile, even if the baseline uses them", async () => {
  await db.exec("set local role authenticated");
  await db.query("select public.set_personal_preference_analysis(true)");
  await db.query("select public.save_personal_preference_answers($1,0,true)", [
    {
      care: "先听我说",
      conflict: "暂停片刻",
      tone: "简洁",
      avoid: "不要说教",
      focus: "规律休息",
    },
  ]);
  const l = await begin();
  const profile = (await context(l)).find((x) => x.field === "care");
  expect(profile).toBeDefined();
  expect(await extend([profile!], l)).toEqual([]);
  expect(await extend([profile!])).toEqual([]);
});
it("filters invalid records and transitive comparisons from other spaces before the return limit", async () => {
  await db.query(
    "update private.memory_units set relationship_id=$1 where id=$2",
    [other, personal[98].id],
  );
  await db.query(
    "insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version) values($1,$2,1)",
    [personal[99].id, personal[98].id],
  );
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 minute' where id=$1",
    [personal[97].id],
  );
  await db.query(
    "update private.memory_units set confirmation_state='candidate' where id=$1",
    [personal[96].id],
  );
  expect(
    await value<boolean>("select private.memory_unit_valid($1) v", [
      personal[99].id,
    ]),
  ).toBe(true);
  const hints = personal.slice(88).reverse();
  expect((await extend(hints)).map((x) => x.id)).toEqual(
    hints.slice(4, 10).map((x) => x.id),
  );
  expect(
    (await extend(hints, undefined, owner, other)).map((x) => x.id),
  ).toEqual([hints[0], hints[1], ...hints.slice(4, 8)].map((x) => x.id));
});
it("bounds validation to twelve eligible hints per domain, even with expired matches", async () => {
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 minute' where id=any($1::uuid[])",
    [personal.slice(0, 12).map((x) => x.id)],
  );
  await db.exec(`
    create temp sequence checks;
    alter function private.memory_unit_valid(uuid) rename to original_valid;
    create function private.memory_unit_valid(uuid) returns boolean
      language plpgsql stable security definer set search_path='' as $$
    begin
      perform nextval('pg_temp.checks'::regclass);
      return private.original_valid($1);
    end $$;
  `);
  expect(await extend(personal.slice(0, 24))).toEqual([]);
  expect(
    await value<number>("select last_value::int v from pg_temp.checks"),
  ).toBe(12);
});
it.each([
  "stale-token",
  "partial-lease",
  "wrong-relationship",
  "wrong-owner",
  "too-many",
])("rejects %s without falling back to a standalone read", async (scenario) => {
  const l = await begin();
  const op = extend(
    Array.from(
      { length: scenario === "too-many" ? 25 : 1 },
      () => personal[99],
    ),
    scenario === "stale-token"
      ? { ...l, token: randomUUID() }
      : scenario === "partial-lease"
        ? { request: l.request }
        : l,
    scenario === "wrong-owner" ? peer : owner,
    scenario === "wrong-relationship" ? other : space,
  );
  await expect(op).rejects.toThrow(
    scenario === "too-many" ? "INVALID_INPUT" : "FORBIDDEN",
  );
});
