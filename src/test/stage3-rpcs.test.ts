import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const A = "43000000-0000-0000-0000-000000000001";
const B = "43000000-0000-0000-0000-000000000002";
const C = "43000000-0000-0000-0000-000000000003";

let db: PGlite;

async function as(uid: string) {
  await db.exec(
    `reset role; set role authenticated; select set_config('request.jwt.claim.sub','${uid}',false);`,
  );
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(`
    create role anon;
    create role authenticated;
    create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key, raw_user_meta_data jsonb default '{}'::jsonb);
    create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
    grant usage on schema auth to authenticated;
    grant execute on function auth.uid() to authenticated;
    insert into auth.users(id) values ('${A}'), ('${B}'), ('${C}');
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 40000);

afterAll(async () => {
  await db?.close();
});

it("get_space_summary returns accurate single-RTT counts and enforces membership", async () => {
  await as(A);
  const rel = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create', '{"name":"测试空间","type":"friend"}'::jsonb) as r`,
    )
  ).rows[0].r.id;
  await db.query(
    `select public.relationship_action('invite', jsonb_build_object('relationshipId', $1::text, 'tokenHash', $2::text))`,
    [rel, "f".repeat(64)],
  );
  await as(B);
  await db.query(
    `select public.relationship_action('accept', jsonb_build_object('tokenHash', $1::text))`,
    ["f".repeat(64)],
  );

  // A writes 2 private notes & sends 1 invitation card to B
  await as(A);
  await db.query(
    `insert into public.private_notes(relationship_id, owner_id, content, mood) values ($1, $2, '记录一', '平静'), ($1, $2, '记录二', '开心')`,
    [rel, A],
  );
  await db.query(
    `select public.wish_card_action('send', jsonb_build_object('relationshipId', $1::text, 'requestId', $2::text, 'kind', 'invitation', 'content', '周末去散步', 'confirm', true))`,
    [rel, crypto.randomUUID()],
  );

  const summaryA = (
    await db.query<{
      r: {
        members: number;
        open: number;
        received: number;
        upcoming: unknown[];
        emotionCount: number;
      };
    }>(`select public.get_space_summary($1) as r`, [rel])
  ).rows[0].r;
  expect(summaryA).toEqual({
    members: 2,
    open: 0,
    received: 0,
    upcoming: [],
    emotionCount: 2,
  });

  // B sees received=1 invitation, emotionCount=0 (A's private notes never bleed into B's count)
  await as(B);
  const summaryB = (
    await db.query<{
      r: {
        members: number;
        open: number;
        received: number;
        upcoming: unknown[];
        emotionCount: number;
      };
    }>(`select public.get_space_summary($1) as r`, [rel])
  ).rows[0].r;
  expect(summaryB).toEqual({
    members: 2,
    open: 0,
    received: 1,
    upcoming: [],
    emotionCount: 0,
  });

  const cards = () => db.query("select public.space_cards(array[$1::uuid]) as cards", [rel]);
  expect((await cards()).rows[0]).toMatchObject({ cards: { [rel]: summaryB } });
  await as(C);
  expect((await cards()).rows[0]).toEqual({ cards: {} });
  // Non-member C gets FORBIDDEN
  await as(C);
  await expect(
    db.query(`select public.get_space_summary($1)`, [rel]),
  ).rejects.toThrow("FORBIDDEN");
});
