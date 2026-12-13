import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, expect, it } from "vitest";

const A = "41000000-0000-0000-0000-000000000001";
const B = "41000000-0000-0000-0000-000000000002";
const C = "41000000-0000-0000-0000-000000000003";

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
    insert into auth.users(id, raw_user_meta_data) values
      ('${A}', '{"zhijian_profile":{"nickname":"阿清","avatar":0}}'::jsonb),
      ('${B}', '{"zhijian_profile":{"nickname":"小屿","avatar":1}}'::jsonb),
      ('${C}', '{"zhijian_profile":{"nickname":"路人","avatar":2}}'::jsonb);
  `);
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 40000);

afterAll(async () => {
  await db?.close();
});

it("keeps peer brief private by default and exposes approved brief only when peer enables sharing", async () => {
  await as(A);
  const rel = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create', '{"name":"共享测试空间","type":"couple"}'::jsonb) as r`,
    )
  ).rows[0].r.id;
  await db.query(
    `select public.relationship_action('invite', jsonb_build_object('relationshipId', $1::text, 'tokenHash', $2::text))`,
    [rel, "e".repeat(64)],
  );
  await as(B);
  await db.query(
    `select public.relationship_action('accept', jsonb_build_object('tokenHash', $1::text))`,
    ["e".repeat(64)],
  );

  // Start negotiation & join
  await as(A);
  const nid = crypto.randomUUID();
  await db.query(
    `select public.negotiation_action('start', jsonb_build_object('relationshipId', $1::text, 'topic', '周末怎么安排', 'requestId', $2::text))`,
    [rel, nid],
  );
  await as(B);
  await db.query(
    `select public.negotiation_action('join', jsonb_build_object('negotiationId', $1::text, 'version', 1))`,
    [nid],
  );

  // B saves an unsubmitted draft AND enables share_with_peer: A MUST NOT see unsubmitted draft!
  await db.query(
    `select public.negotiation_action('draft', jsonb_build_object('negotiationId', $1::text, 'version', 1, 'brief', '未提交的草稿绝不能泄露'))`,
    [nid],
  );
  await db.query(`select public.set_negotiation_share_brief($1, true)`, [nid]);

  await as(A);
  const beforeApprove = (
    await db.query<{
      r: { peerName: string; hasSubmitted: boolean; shared: boolean; brief: string | null };
    }>(`select public.get_peer_shared_brief($1) as r`, [nid])
  ).rows[0].r;
  expect(beforeApprove).toEqual({
    peerName: "小屿",
    hasSubmitted: false,
    shared: false,
    brief: null,
  });

  // B disables sharing and formally approves -> A sees hasSubmitted=true, shared=false, brief=null
  await as(B);
  await db.query(`select public.set_negotiation_share_brief($1, false)`, [nid]);
  await db.query(
    `select public.negotiation_action('approve', jsonb_build_object('negotiationId', $1::text, 'version', 1, 'brief', '我周日下午比较宽裕，希望一起看个展', 'consent', true))`,
    [nid],
  );

  await as(A);
  const privateAfterApprove = (
    await db.query<{
      r: { peerName: string; hasSubmitted: boolean; shared: boolean; brief: string | null };
    }>(`select public.get_peer_shared_brief($1) as r`, [nid])
  ).rows[0].r;
  expect(privateAfterApprove).toEqual({
    peerName: "小屿",
    hasSubmitted: true,
    shared: false,
    brief: null,
  });

  // B turns share_with_peer ON -> A can now read B's approved brief
  await as(B);
  await db.query(`select public.set_negotiation_share_brief($1, true)`, [nid]);

  await as(A);
  const sharedAfterApprove = (
    await db.query<{
      r: { peerName: string; hasSubmitted: boolean; shared: boolean; brief: string | null };
    }>(`select public.get_peer_shared_brief($1) as r`, [nid])
  ).rows[0].r;
  expect(sharedAfterApprove).toEqual({
    peerName: "小屿",
    hasSubmitted: true,
    shared: true,
    brief: "我周日下午比较宽裕，希望一起看个展",
  });

  // Single-RTT bundle RPC returns exact combined negotiation detail & shared peer brief
  const bundleA = (
    await db.query<{
      r: {
        n: { id: string; topic: string };
        peerBrief: { peerName: string; shared: boolean; brief: string | null };
        proposals: unknown[];
      };
    }>(`select public.get_negotiation_detail($1) as r`, [nid])
  ).rows[0].r;
  expect(bundleA.n.id).toBe(nid);
  expect(bundleA.peerBrief.shared).toBe(true);
  expect(bundleA.peerBrief.brief).toBe("我周日下午比较宽裕，希望一起看个展");

  // Direct table SELECT remains strictly caller-only
  const directRows = (
    await db.query<{ user_id: string }>(
      `select user_id from public.negotiation_contributions where negotiation_id = $1`,
      [nid],
    )
  ).rows;
  expect(directRows.every((r) => r.user_id === A)).toBe(true);

  // Outsider C is rejected with FORBIDDEN
  await as(C);
  await expect(
    db.query(`select public.get_negotiation_detail($1)`, [nid]),
  ).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query(`select public.get_peer_shared_brief($1)`, [nid]),
  ).rejects.toThrow("FORBIDDEN");
  await expect(
    db.query(`select public.set_negotiation_share_brief($1, true)`, [nid]),
  ).rejects.toThrow("FORBIDDEN");
});
