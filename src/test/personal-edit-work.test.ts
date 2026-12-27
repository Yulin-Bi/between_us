import { PGlite } from "@electric-sql/pglite";
import { readdirSync, readFileSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";
import { changeMemory } from "./consent-fixtures";

let db: PGlite;
const admin = () => db.exec("reset role");
const client = () => db.exec("set role authenticated");

async function value<T = unknown>(sql: string, args: unknown[] = []) {
  return (await db.query<{ v: T }>(sql, args)).rows[0].v;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon; create role authenticated; create role service_role bypassrls;
     create schema auth;
     create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}');
     create function auth.uid() returns uuid language sql stable as
       $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
     grant usage on schema auth to authenticated; grant execute on function auth.uid() to authenticated;`,
  );
  for (const file of readdirSync("supabase/migrations").sort()) {
    if (file.endsWith(".sql"))
      await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 60000);

afterAll(async () => {
  await db?.close();
});

async function memo() {
  const owner = crypto.randomUUID();
  await admin();
  await db.query("insert into auth.users(id) values($1)", [owner]);
  await client();
  await db.query("select set_config('request.jwt.claim.sub',$1,false)", [
    owner,
  ]);
  return value<string>(
    "insert into public.personal_items(kind,content) values('memo','first') returning id v",
  );
}

async function edit(id: string) {
  await client();
  await db.query(
    "update public.personal_items set content='second' where id=$1 and owner_id=auth.uid()",
    [id],
  );
  await admin();
  expect(
    await value(
      "select revision::int v from private.source_revisions where source_table='personal_items' and source_id=$1",
      [id],
    ),
  ).toBe(2);
}

const ticket = (id: string) =>
  value<string | null>(
    `select (select ticket from private.portrait_changes
       where source_table='personal_items' and source_id=$1) v`,
    [id],
  );

it("skips empty walks and shared extraction while renewing the portrait ticket and blocking legacy history", async () => {
  const id = await memo();
  await admin();
  const original = await ticket(id);
  expect(original).toBeTruthy();
  // Trap redundant calls even if their final result would be correct.
  // The transaction rolls back both sentinels and the edit.
  await db.exec("begin");
  try {
    await db.exec(
      `create or replace function private.invalidate_context(p_kind text,p_table text,p_id uuid)
       returns void language plpgsql as $$begin raise exception 'empty walk'; end$$;
       create or replace function private.enqueue_memory_source(p_table text,p_source uuid)
       returns void language plpgsql as $$begin raise exception 'shared extraction'; end$$;`,
    );
    await edit(id);
    const next = await ticket(id);
    expect(next).toBeTruthy();
    expect(next).not.toBe(original);
    expect(
      await value(
        "select array_agg(scene order by scene) v from private.legacy_context_blocks where owner_id=auth.uid()",
      ),
    ).toEqual(["memo_review", "personal_chat"]);
    await db.query("delete from public.personal_items where id=$1", [id]);
    expect(
      await value(
        "select deleted v from private.source_revisions where source_table='personal_items' and source_id=$1",
        [id],
      ),
    ).toBe(true);
    expect(await ticket(id)).toBeNull();
  } finally {
    await db.exec("rollback");
  }
});

it("invalidates direct references and descendants without affecting unrelated history", async () => {
  const id = await memo();
  await admin();
  const [direct, child, other] = Array.from({ length: 3 }, () =>
    crypto.randomUUID(),
  );
  await db.query(
    `insert into private.context_artifacts(artifact_kind,artifact_id,owner_id)
       select 'agent_message',x,auth.uid() from unnest($1::uuid[]) x`,
    [[direct, child, other]],
  );
  await db.query(
    `insert into private.context_dependencies
       (artifact_kind,artifact_id,dependency_kind,dependency_table,dependency_id,dependency_version)
       values ('agent_message',$1,'source','personal_items',$2,1),
              ('agent_message',$3,'artifact','agent_message',$1,null)`,
    [direct, id, child],
  );
  await edit(id);
  expect(
    await value(
      "select array_agg(artifact_id) v from private.context_artifacts where owner_id=auth.uid() and context_allowed",
    ),
  ).toEqual([other]);
});

it("invalidates derived memory even without a direct source edge", async () => {
  const id = await memo();
  await admin();
  expect(
    await value(
      `select private.insert_cross_source_memory_candidates(auth.uid(),
         '[{"content":"Synthetic preference","memory_type":"preference"}]',
         jsonb_build_array(jsonb_build_object('table',source_table,'id',source_id,'revision',revision,
           'authorization',private.memory_source_authorization(source_table,source_id))),'[]') v
       from private.source_revisions where source_table='personal_items' and source_id=$1`,
      [id],
    ),
  ).toBe(1);
  await edit(id);
  expect(
    await value(
      "select lifecycle_state v from private.memory_units where owner_id=auth.uid()",
    ),
  ).toBe("inactive");
});

it("does not requeue an edited memo after its owner revokes source access", async () => {
  const id = await memo();
  await changeMemory(db, null, { sources: { personal_items: false } });
  await admin();
  expect(await ticket(id)).toBeNull();
  await edit(id);
  expect(await ticket(id)).toBeNull();
  expect(
    await value(
      "select private.memory_source_authorization('personal_items',$1) v",
      [id],
    ),
  ).toBeNull();
});
