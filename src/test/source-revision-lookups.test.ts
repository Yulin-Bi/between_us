import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const db = new PGlite();
const [owner, peer, pair, id] = Array.from({ length: 4 }, () =>
  crypto.randomUUID(),
);

beforeAll(async () => {
  await db.exec(`
    create role anon; create role authenticated; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}');
    create function auth.uid() returns uuid language sql stable as $$
      select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
    $$;
    grant usage on schema auth to authenticated;
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.exec(`
    insert into auth.users(id) values ('${owner}'),('${peer}');
    insert into public.relationships(id,created_by,name,type)
      values ('${pair}','${owner}','pair','friend');
    insert into public.relationship_members(relationship_id,user_id) values
      ('${pair}','${owner}'),('${pair}','${peer}');
  `);
}, 60000);

afterAll(async () => {
  await db.close();
});

it("uses both revision key columns while preserving per-table tombstones on the same UUID", async () => {
  const memo = `insert into public.personal_items(id,kind,content) values ('${id}','memo','memo')`;
  const note = `insert into public.private_notes(id,relationship_id,content) values ('${id}','${pair}','note')`;
  await db.exec(`
    set role authenticated;
    select set_config('request.jwt.claim.sub','${owner}',false);
    ${memo};
    update public.personal_items set content='edited' where id='${id}';
    delete from public.personal_items where id='${id}';
    ${note};
  `);
  await expect(db.exec(memo)).rejects.toThrow("SOURCE_ID_RETIRED");
  await db.exec(`delete from public.private_notes where id='${id}'`);
  await expect(db.exec(note)).rejects.toThrow("SOURCE_ID_RETIRED");
  await db.exec("reset role");

  const card = `insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content,status)
    values ('${id}','${pair}','${owner}','${peer}','card','accepted')`;
  const agreement = `insert into public.lightweight_agreements(id,card_id,relationship_id,title)
    values ('${id}','${id}','${pair}','agreement')`;
  await db.exec(
    `${card}; ${agreement}; delete from public.relationship_wish_cards where id='${id}'`,
  );
  await expect(db.exec(card)).rejects.toThrow("SOURCE_ID_RETIRED");
  await expect(db.exec(agreement)).rejects.toThrow("SOURCE_ID_RETIRED");
  const revisions = await db.query(
    `select source_table, revision::int, deleted, owner_id
    from private.source_revisions where source_id=$1 order by source_table`,
    [id],
  );
  expect(revisions.rows).toEqual([
    {
      source_table: "lightweight_agreements",
      revision: 2,
      deleted: true,
      owner_id: owner,
    },
    {
      source_table: "personal_items",
      revision: 3,
      deleted: true,
      owner_id: owner,
    },
    {
      source_table: "private_notes",
      revision: 2,
      deleted: true,
      owner_id: owner,
    },
    {
      source_table: "relationship_wish_cards",
      revision: 2,
      deleted: true,
      owner_id: owner,
    },
  ]);
});
