import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, beforeEach, afterEach, it, expect } from "vitest";
import { changeMemory } from "./consent-fixtures";

const owner = crypto.randomUUID(),
  peer = crypto.randomUUID(),
  other = crypto.randomUUID();
const space = crypto.randomUUID(),
  secondSpace = crypto.randomUUID(),
  topic = crypto.randomUUID();
const firstMemo = crypto.randomUUID(),
  otherNote = crypto.randomUUID();
let db: PGlite;
type Snapshot = {
  topic: string;
  items: { kind: string; text: string; id: string; version: number }[];
};

async function actAs(user = owner) {
  await db.exec("reset role; set role authenticated");
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [user]);
}
async function one<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>("select " + sql + " as v", args)).rows[0].v;
}
async function snapshot(
  user = owner,
  enabled: boolean | null = true,
  revision: string | null = null,
  version = 1,
) {
  await actAs(user);
  return one<Snapshot>("public.negotiation_alignment_input($1,$2,$3,$4)", [
    topic,
    version,
    revision,
    enabled,
  ]);
}
async function save(action: string, revision: string | null = null) {
  await actAs();
  await one("public.negotiation_action($1,$2::jsonb)", [
    action,
    {
      negotiationId: topic,
      version: 1,
      brief: "只写给本次整理的文字",
      consent: true,
      briefRevision: revision,
    },
  ]);
  return one<string>(
    "public.get_negotiation_detail($1)#>>'{c,brief_revision}'",
    [topic],
  );
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.exec(`
    insert into auth.users(id) values('${owner}'),('${peer}'),('${other}');
    insert into public.relationships(id,created_by,name,type) values
      ('${space}','${owner}','当前空间','friend'),('${secondSpace}','${owner}','另一空间','friend');
    insert into public.relationship_members(relationship_id,user_id) values
      ('${space}','${owner}'),('${space}','${peer}'),('${secondSpace}','${owner}'),('${secondSpace}','${other}');
    insert into public.negotiations(id,relationship_id,created_by,topic,status)
      values('${topic}','${space}','${owner}','晚餐怎么安排','COLLECTING');
    set request.jwt.claim.sub='${owner}';
    select public.set_memory_consent('source_memory',true,null,array['personal_items','private_notes'],now()-interval '14 days');
    insert into public.personal_items(id,owner_id,kind,content,created_at,completed_at) values
      ('${firstMemo}','${owner}','memo','今晚有会',clock_timestamp(),null),
      (gen_random_uuid(),'${owner}','todo','尚需买菜',clock_timestamp(),null),
      (gen_random_uuid(),'${owner}','todo','已结束的待办',clock_timestamp(),clock_timestamp()),
      (gen_random_uuid(),'${owner}','memo','过期备忘',now()-interval '8 days',null),
      (gen_random_uuid(),'${owner}','memo','未来备忘',now()+interval '1 day',null),
      (gen_random_uuid(),'${peer}','memo','另一成员的备忘',clock_timestamp(),null);
    insert into public.private_notes(id,owner_id,relationship_id,content,mood,created_at) values
      (gen_random_uuid(),'${owner}','${space}','情绪私密正文','疲倦',clock_timestamp()),
      (gen_random_uuid(),'${owner}','${space}','过期情绪正文','生气',now()-interval '8 days'),
      ('${otherNote}','${owner}','${secondSpace}','其他空间私密正文','纠结',clock_timestamp()),
      (gen_random_uuid(),'${peer}','${space}','另一成员的情绪正文','平静',clock_timestamp());
  `);
  for (const user of [owner, peer]) {
    await actAs(user);
    await one("public.save_personal_preference_answers($1,0,true)", [
      { tone: user === owner ? "先听我说" : "伙伴语气" },
    ]);
  }
  await db.exec("reset role;reset request.jwt.claim.sub");
}, 60000);
beforeEach(async () => {
  await db.exec("begin");
});
afterEach(async () => {
  await db.exec("rollback");
});
afterAll(async () => {
  await db?.close();
});

it("returns only the editor's recent authorized items, current-space mood labels and valid portrait", async () => {
  const self = await snapshot();
  expect(self.topic).toBe("晚餐怎么安排");
  expect(
    self.items.filter((x) => x.kind === "mood").map((x) => x.text),
  ).toEqual([expect.stringMatching(/^\d{2}-\d{2}: 疲倦$/)]);
  expect(
    self.items
      .filter((x) => x.kind === "life")
      .map((x) => x.text)
      .sort(),
  ).toEqual(["今晚有会", "尚需买菜"].sort());
  expect(
    self.items.filter((x) => x.kind === "profile").map((x) => x.text),
  ).toEqual([expect.stringContaining("先听我说")]);
  expect(JSON.stringify(self)).not.toContain("正文");
  const their = await snapshot(peer);
  expect(their.items.map((x) => x.text)).toEqual(
    expect.arrayContaining([
      "另一成员的备忘",
      expect.stringMatching(/^\d{2}-\d{2}: 平静$/),
      expect.stringContaining("伙伴语气"),
    ]),
  );
  expect(JSON.stringify(their)).not.toMatch(/正文|疲倦|先听我说|今晚有会/);
  for (const flag of [false, null]) {
    const disabled = await snapshot(owner, flag);
    expect(disabled.items).toEqual([]);
    expect(disabled).not.toHaveProperty("consents");
    expect(disabled).not.toHaveProperty("processing");
  }
});

it("rechecks profile and individual source grants and never backfills a re-enabled source", async () => {
  const initial = await snapshot();
  expect(initial.items.some((x) => x.kind === "profile")).toBe(true);
  await one("public.set_personal_preference_analysis(false)");
  const noProfile = await snapshot();
  expect(noProfile.items.some((x) => x.kind === "profile")).toBe(false);
  expect(noProfile.items.some((x) => x.kind === "life")).toBe(true);
  await changeMemory(db, null, { sources: { private_notes: false } });
  expect((await snapshot()).items.map((x) => x.kind)).toEqual(["life", "life"]);
  await changeMemory(db, null, {
    sources: { private_notes: true, personal_items: false },
  });
  expect((await snapshot()).items).toEqual([]);
  await db.exec("reset role");
  await db.query(
    "insert into public.private_notes(owner_id,relationship_id,content,mood,created_at) values($1,$2,'新情绪的正文','安心',clock_timestamp())",
    [owner, space],
  );
  expect((await snapshot()).items.map((x) => x.text)).toEqual([
    expect.stringMatching(/^\d{2}-\d{2}: 安心$/),
  ]);
  await changeMemory(db, null, { sources: { private_notes: false } });
  expect((await snapshot()).items).toEqual([]);
});

it("filters cross-space dependencies, invalid portraits and expired grants even for an unscoped memory", async () => {
  await db.exec(`
    create temp table origins as
      select gen_random_uuid() mid,tag,source_table,source_id,revision,
        private.memory_source_authorization(source_table,source_id) aa
      from (values ('外域','${otherNote}'::uuid),('外域衍生','${firstMemo}'::uuid),('候选','${firstMemo}'::uuid),
        ('失效','${firstMemo}'::uuid),('有效画像','${firstMemo}'::uuid)) seed(tag,sid)
        join private.source_revisions r on r.source_id=seed.sid;
    insert into private.memory_units(id,scope_type,owner_id,memory_type,content,authorization_snapshot,
        confirmation_state,valid_until,factual_basis)
      select mid,'personal','${owner}','pattern',tag,aa,
        case when tag='候选' then 'candidate' else 'confirmed' end,
        case when tag='失效' then now()-interval '1 hour' end,'[]'::jsonb from origins;
    insert into private.memory_sources(memory_id,source_table,source_id,source_version,source_authorization)
      select mid,source_table,source_id,revision,aa from origins;
    insert into private.memory_comparison_dependencies(memory_id,input_memory_id,input_version)
      select a.mid,b.mid,1 from origins a,origins b where a.tag='外域衍生' and b.tag='外域';
  `);
  expect(
    await one(
      "private.memory_unit_valid((select mid from origins where tag='外域衍生'))",
    ),
  ).toBe(true);
  const data = await snapshot();
  const profiles = data.items
    .filter((x) => x.kind === "profile")
    .map((x) => x.text);
  expect(profiles).toHaveLength(2);
  expect(profiles).toContain("有效画像");
  expect(profiles).toContainEqual(expect.stringContaining("先听我说"));
  await changeMemory(db, null, { sources: { personal_items: false } });
  expect((await snapshot()).items.map((x) => x.text)).not.toContain("有效画像");
});

it("restricts access to authenticated members of this negotiation", async () => {
  for (const role of ["anon", "service_role", "authenticated"]) {
    expect(
      await one(
        "has_function_privilege($1,'public.negotiation_alignment_input(uuid,integer,uuid,boolean)','execute')",
        [role],
      ),
    ).toBe(role === "authenticated");
  }
  await expect(snapshot(other)).rejects.toThrow("FORBIDDEN");
});

it("checks the live consent revision again after a draft change and after submission", async () => {
  const revision = await save("draft");
  const initial = await snapshot(owner, true, revision);
  expect(JSON.stringify(initial)).not.toContain("只写给本次整理的文字");
  const next = await save("draft", revision);
  expect(next).not.toBe(revision);
  await db.exec("savepoint old_token");
  await expect(snapshot(owner, false, revision)).rejects.toThrow("CONFLICT");
  await db.exec("rollback to savepoint old_token");
  const approved = await save("approve", next);
  expect((await snapshot(peer)).items.length).toBeGreaterThan(0);
  await expect(snapshot(owner, true, approved)).rejects.toThrow("CONFLICT");
});

it("rejects old rounds and expired negotiations", async () => {
  await db.exec("savepoint prior_round");
  await expect(snapshot(owner, true, null, 2)).rejects.toThrow("CONFLICT");
  await db.exec("rollback to savepoint prior_round");
  await db.query(
    "update public.negotiations set expires_at=clock_timestamp() where id=$1",
    [topic],
  );
  await expect(snapshot(owner, false)).rejects.toThrow("CONFLICT");
});
