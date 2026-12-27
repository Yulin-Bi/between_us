import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it } from "vitest";

let db: PGlite;
const owners: string[] = Array.from({ length: 3 }, () => crypto.randomUUID());
const [first, second, last] = owners;
const signature = "public.list_cross_source_candidates(int,int,int,int,int)";

type ExistingMemory = {
  id: string;
  type: string;
  content: string;
  state: string;
  version: number;
  created_at?: string;
  updated_at?: string;
  source_occurred_at?: string | null;
  user_authored?: boolean;
};

type SourceRecord = Record<string, unknown> & {
  updated_at?: string;
};

type Batch = {
  user_id: string;
  new_item_count: number;
  memos: SourceRecord[];
  emotions: SourceRecord[];
  existing_memories: ExistingMemory[];
  existing_memory_refs: { id: string }[];
  source_refs: { id: string }[];
  checkpoint: { has_more: boolean; scope: string | null };
};

// Migrations 202612250185, 202612250186 & 202612260191 add created_at/updated_at/
// source_occurred_at/user_authored to existing_memories and updated_at to memos &
// emotions for temporal-validity and conflict-caution checks. Assert those fields
// are populated on every row, then strip them only when comparing exact equality
// with the pre-0133 baseline.
function normalizeForPre0185Baseline(rows: Batch[]): Batch[] {
  return rows.map((row) => {
    for (const item of row.existing_memories) {
      expect(typeof item.created_at).toBe("string");
      expect(typeof item.updated_at).toBe("string");
      expect("source_occurred_at" in item).toBe(true);
      expect(
        item.source_occurred_at === null ||
          typeof item.source_occurred_at === "string",
      ).toBe(true);
      expect(typeof item.user_authored).toBe("boolean");
    }
    for (const memo of row.memos) {
      expect(typeof memo.updated_at).toBe("string");
    }
    for (const emotion of row.emotions) {
      expect(typeof emotion.updated_at).toBe("string");
    }
    return {
      ...row,
      memos: row.memos.map((memo) => {
        const rest: SourceRecord = { ...memo };
        delete rest.updated_at;
        return rest;
      }),
      emotions: row.emotions.map((emotion) => {
        const rest: SourceRecord = { ...emotion };
        delete rest.updated_at;
        return rest;
      }),
      existing_memories: row.existing_memories.map((item) => {
        const rest: ExistingMemory = { ...item };
        delete rest.created_at;
        delete rest.updated_at;
        delete rest.source_occurred_at;
        delete rest.user_authored;
        return rest;
      }),
    };
  });
}

async function value<T>(expr: string) {
  return (await db.query<{ v: T }>("select " + expr + " as v")).rows[0].v;
}
const page = (limit = 15, cap = 6, before = false) =>
  value<Batch[]>(
    (before
      ? "private.baseline_candidates"
      : "public.list_cross_source_candidates") +
      "(72," +
      limit +
      ",3,60," +
      cap +
      ")",
  );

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
    const sql = readFileSync("supabase/migrations/" + file, "utf8");
    if (file === "202612150133_cross_source_candidates.sql") {
      const original = await value<string>(
        "pg_get_functiondef('" + signature + "'::regprocedure)",
      );
      await db.exec(
        original.replace(
          "public.list_cross_source_candidates",
          "private.baseline_candidates",
        ),
      );
      await db.exec(sql);
    }
    await db.exec(sql);
  }
  await db.query("insert into auth.users(id) select unnest($1::uuid[])", [
    owners,
  ]);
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

async function seed(owner: string, n: number, state = "confirmed") {
  await db.query(
    `insert into public.personal_items(owner_id,kind,content)
       select $1,'memo','Synthetic source for memory '||i from generate_series(1,$2::int) i`,
    [owner, n],
  );
  await db.query(
    `update private.portrait_changes set queued_at=now()+make_interval(mins=>$2)
       where owner_id=$1`,
    [owner, owners.indexOf(owner)],
  );
  await db.query(
    `insert into private.memory_units(id,owner_id,scope_type,memory_type,content,
        confirmation_state,updated_at,authorization_snapshot)
      select id,owner_id,'personal','goal',content,$2,now(),
        private.memory_source_authorization('personal_items',id)
      from public.personal_items where owner_id=$1`,
    [owner, state],
  );
  await db.query(
    `insert into private.memory_sources(memory_id,source_table,source_id,source_version)
      select id,'personal_items',id,revision from public.personal_items where owner_id=$1`,
    [owner],
  );
}

// Turn unnecessary work into an observable failure, independent of timings.
async function forbidChecks(ids: string[]) {
  await db.exec(`
    alter function private.memory_unit_valid(uuid) rename to validate_for_test;
    create function private.memory_unit_valid(p_id uuid)
      returns boolean language plpgsql stable security definer set search_path='' as $$
    begin
      if p_id=any(array[${ids.map((id) => "'" + id + "'").join(",")}]::uuid[])
        then raise exception 'checked past the page'; end if;
      return private.validate_for_test(p_id);
    end $$;
  `);
}

it("retains the service-only RPC grants after a repeated migration", async () => {
  for (const role of ["anon", "authenticated", "service_role"]) {
    expect(
      await value(`has_function_privilege('${role}','${signature}','execute')`),
    ).toBe(role === "service_role");
  }
});

it("skips capped owners before limiting and stops checking after the page fills", async () => {
  for (const owner of owners) await seed(owner, 4, "candidate");
  await db.query(
    `update private.memory_units set valid_until=now()-interval '1 hour'
    where id in (select id from private.memory_units where owner_id=$1 order by id limit 1)`,
    [second],
  );
  const expected = await page(1, 4, true);
  expect(expected.map((r) => r.user_id)).toEqual([second]);
  expect(await page(1, 3)).toEqual([]);
  await forbidChecks(
    await value<string[]>(
      `(select array_agg(id) from private.memory_units where owner_id='${last}')`,
    ),
  );
  expect(normalizeForPre0185Baseline(await page(1, 4))).toEqual(expected);
});

it("fills 25 history slots past invalid rows, breaks ties by ID and retains the full checkpoint", async () => {
  await seed(first, 34);
  const ids = await value<string[]>(
    "(select array_agg(id order by id) from private.memory_units)",
  );
  await db.query(
    "update private.memory_units set valid_until=now()-interval '1 hour' where id=any($1::uuid[])",
    [ids.slice(0, 4)],
  );
  const expected = await page(15, 6, true);
  expect(expected[0].existing_memory_refs.map((r) => r.id)).toEqual(
    ids.slice(4, 29),
  );
  expect(expected[0].new_item_count).toBe(34);
  expect(expected[0].source_refs).toHaveLength(15);
  expect(expected[0].checkpoint.has_more).toBe(true);
  await forbidChecks(ids.slice(29));
  expect(normalizeForPre0185Baseline(await page())).toEqual(expected);
});

it("keeps only authorized sources when combining memos with one of two spaces", async () => {
  await seed(first, 5);
  const [chosen, other] = [crypto.randomUUID(), crypto.randomUUID()];
  for (const space of [chosen, other]) {
    await db.query(
      "insert into public.relationships(id,created_by,name,type) values($1,$2,'demo','friend')",
      [space, first],
    );
    await db.query(
      "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
      [space, first],
    );
    await db.query(
      "insert into public.private_notes(relationship_id,owner_id,content) values($1,$2,'synthetic')",
      [space, first],
    );
  }
  await db.query(
    "update private.portrait_changes set continuation=true where relationship_id=$1",
    [chosen],
  );
  await db.exec(`insert into private.memory_suppressions(owner_id,source_table,source_id)
    select owner_id,'personal_items',id from public.personal_items order by id limit 1`);
  const rows = await page();
  expect(normalizeForPre0185Baseline(rows)).toEqual(await page(15, 6, true));
  expect(rows[0].checkpoint.scope).toBe(chosen);
  expect(rows[0].new_item_count).toBe(5);
  expect(rows[0].existing_memory_refs).toHaveLength(4);
});
