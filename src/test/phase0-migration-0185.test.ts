import { PGlite } from "@electric-sql/pglite";
import { randomUUID } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

let db: PGlite;
const owner = randomUUID();
const peer = randomUUID();
const space = randomUUID();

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
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file.endsWith(".sql")) {
      await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
    }
  }
}, 60_000);

afterAll(async () => {
  await db.close();
});

it("B1: list_cross_source_candidates returns created_at and updated_at on existing_memories and preserves service-only ACL", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value<boolean>(
        "select has_function_privilege($1,'public.list_cross_source_candidates(integer,integer,integer,integer,integer)','EXECUTE') v",
        [role],
      ),
    ).toBe(role === "service_role");
  }

  await db.exec(`
    insert into auth.users(id) values('${owner}'),('${peer}');
    insert into public.relationships(id,created_by,name,type)
      values('${space}','${owner}','pair','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${space}','${owner}'),('${space}','${peer}');
    set request.jwt.claim.sub='${owner}';
    select public.set_memory_consent('source_memory',true,null,
      array['personal_items','private_notes'],now()-interval '1 day');
    set role authenticated;
    insert into public.personal_items(kind,content)
      values('memo','每天早上七点去公园慢跑锻炼身体，非常舒服'),
            ('memo','平时喝咖啡更喜欢无糖热拿铁，不太爱加糖'),
            ('memo','周末更喜欢在家里安静看书听舒缓音乐');
    reset role;
  `);

  const firstBatches = await value<
    {
      user_id: string;
      source_refs: unknown;
      existing_memory_refs: unknown;
      checkpoint: unknown;
    }[]
  >("select public.list_cross_source_candidates(72,15,3,20,6) v");
  const first = firstBatches.find((b) => b.user_id === owner);
  expect(first).toBeDefined();

  // Create one confirmed existing memory, then queue new memos so existing_memories is populated.
  await db.query(
    "select public.finish_cross_source_memory_batch($1,$2,$3,$4,$5)",
    [
      owner,
      JSON.stringify([
        {
          memory_type: "habit_pattern",
          content: "每天早上七点去公园慢跑锻炼",
        },
      ]),
      JSON.stringify(first!.source_refs),
      JSON.stringify(first!.existing_memory_refs),
      JSON.stringify(first!.checkpoint),
    ],
  );
  const mid = await value<string>(
    "select id v from private.memory_units where owner_id=$1 and confirmation_state='candidate' limit 1",
    [owner],
  );
  await db.exec(`
    set request.jwt.claim.sub='${owner}';
    set role authenticated;
    select public.manage_memory('${mid}','confirm');
    reset role;
    update private.user_worker_state set last_memory_consolidated_at = now() - interval '4 days' where user_id = '${owner}';
    set request.jwt.claim.sub='${owner}';
    set role authenticated;
    insert into public.personal_items(kind,content)
      values('memo','现在改成晚上八点去室内健身房慢跑了'),
            ('memo','最近晚上跑步后习惯拉伸十分钟放松'),
            ('memo','周末上午喜欢去附近咖啡馆看书写作');
    reset role;
  `);

  const secondBatches = await value<
    {
      user_id: string;
      existing_memories: {
        id: string;
        version: number;
        content: string;
        type: string;
        state: string;
        created_at: string;
        updated_at: string;
      }[];
    }[]
  >("select public.list_cross_source_candidates(72,15,3,20,6) v");
  const second = secondBatches.find((b) => b.user_id === owner);
  expect(second).toBeDefined();
  expect(second!.existing_memories.length).toBeGreaterThanOrEqual(1);
  const target = second!.existing_memories.find((m) => m.id === mid);
  expect(target).toBeDefined();
  expect(typeof target!.created_at).toBe("string");
  expect(typeof target!.updated_at).toBe("string");
  expect(Number.isNaN(Date.parse(target!.created_at))).toBe(false);
  expect(Number.isNaN(Date.parse(target!.updated_at))).toBe(false);
});

it("B4: extend_chat_recall supports standalone solo mode (p_relationship IS NULL) while isolating shared & space rows", async () => {
  const soloUser = randomUUID();
  const soloSpace = randomUUID();
  const otherPeer = randomUUID();

  await db.exec(`
    insert into auth.users(id) values('${soloUser}'),('${otherPeer}');
    insert into public.relationships(id,created_by,name,type)
      values('${soloSpace}','${soloUser}','s','friend');
    insert into public.relationship_members(relationship_id,user_id)
      values('${soloSpace}','${soloUser}'),('${soloSpace}','${otherPeer}');
    set request.jwt.claim.sub='${soloUser}';
    select public.set_memory_consent('source_memory',true,null,
      array['personal_items','private_notes'],now()-interval '1 day');
    insert into public.personal_items(owner_id,kind,content) values('${soloUser}','memo','solo global source');
    insert into public.private_notes(owner_id,relationship_id,mood,content) values('${soloUser}','${soloSpace}','calm','space scoped note');
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,kind,created_at)
      values(gen_random_uuid(),'${soloSpace}','${soloUser}','${otherPeer}','shared card','message',clock_timestamp());
  `);

  const globalId = randomUUID();
  const spacePersonalId = randomUUID();
  const sharedId = randomUUID();

  await db.exec(`
    with src as (
      select source_table, source_id, revision, private.memory_source_authorization(source_table, source_id) aa
      from private.source_revisions
      where owner_id = '${soloUser}' or relationship_id = '${soloSpace}'
    )
    insert into private.memory_units(id,scope_type,owner_id,relationship_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at,factual_basis)
    select '${globalId}','personal','${soloUser}',null,'pattern','global-personal-33',aa,'confirmed',now(),'[]'::jsonb
      from src where source_table='personal_items' limit 1;

    with src as (
      select source_table, source_id, revision, private.memory_source_authorization(source_table, source_id) aa
      from private.source_revisions where owner_id = '${soloUser}' and source_table='private_notes'
    )
    insert into private.memory_units(id,scope_type,owner_id,relationship_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at,factual_basis)
    select '${spacePersonalId}','personal','${soloUser}','${soloSpace}','pattern','space-personal-hidden',aa,'confirmed',now(),'[]'::jsonb
      from src limit 1;

    with src as (
      select source_table, source_id, revision, private.memory_source_authorization(source_table, source_id) aa
      from private.source_revisions where relationship_id = '${soloSpace}' and source_table='relationship_wish_cards'
    )
    insert into private.memory_units(id,scope_type,owner_id,relationship_id,memory_type,content,
      authorization_snapshot,confirmation_state,updated_at,factual_basis)
    select '${sharedId}','shared',null,'${soloSpace}','shared_fact','shared-hidden',aa,'confirmed',now(),
      jsonb_build_array(jsonb_build_object('source_id',source_id))
      from src limit 1;

    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select '${globalId}',source_table,source_id,revision,private.memory_source_authorization(source_table,source_id)
      from private.source_revisions where owner_id='${soloUser}' and source_table='personal_items' limit 1;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select '${spacePersonalId}',source_table,source_id,revision,private.memory_source_authorization(source_table,source_id)
      from private.source_revisions where owner_id='${soloUser}' and source_table='private_notes' limit 1;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select '${sharedId}',source_table,source_id,revision,private.memory_source_authorization(source_table,source_id)
      from private.source_revisions where relationship_id='${soloSpace}' and source_table='relationship_wish_cards' limit 1;
  `);

  await db.exec("set role service_role");
  try {
    // Solo standalone call (p_relationship = null, p_request = null, p_token = null) returns ONLY global personal memory!
    const hits = await value<{ id: string; content: string; field: string }[]>(
      "select public.extend_chat_recall($1, null, null, null, $2::jsonb) v",
      [
        soloUser,
        JSON.stringify([
          { id: globalId, version: 1 },
          { id: spacePersonalId, version: 1 },
          { id: sharedId, version: 1 },
        ]),
      ],
    );
    expect(hits.map((h) => h.id)).toEqual([globalId]);
    expect(hits[0].content).toBe("global-personal-33");

    // Non-existent user or live lease without relationship still raises FORBIDDEN
    await expect(
      value("select public.extend_chat_recall($1, null, null, null, '[]'::jsonb) v", [randomUUID()]),
    ).rejects.toThrow("FORBIDDEN");
    await expect(
      value("select public.extend_chat_recall($1, null, $2, $3, '[]'::jsonb) v", [
        soloUser,
        randomUUID(),
        randomUUID(),
      ]),
    ).rejects.toThrow("FORBIDDEN");
  } finally {
    await db.exec("reset role");
  }
});
