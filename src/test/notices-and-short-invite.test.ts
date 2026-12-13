import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { compareSemver } from "../features/auth/notices-data";
import { formatShortCodeInput, isValidShortCode } from "../features/spaces/invite";

const A = "20000000-0000-0000-0000-000000000001";
const B = "20000000-0000-0000-0000-000000000002";
const C = "20000000-0000-0000-0000-000000000003";

let db: PGlite;

async function asUser<T = Record<string, unknown>>(
  user: string,
  sql: string,
  params?: unknown[],
) {
  await db.exec(
    `reset role; set role authenticated; select set_config('request.jwt.claim.sub','${user}',false);`,
  );
  return db.query<T>(sql, params);
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.exec("reset role");
  await db.query(
    `insert into public.profiles(id, display_name, avatar) values ($1,'阿青',1),($2,'小禾',2),($3,'路人',3) on conflict(id) do update set display_name = excluded.display_name`,
    [A, B, C],
  );
}, 30000);

afterAll(async () => {
  await db?.close();
});

describe("动态公告 app_notices 与 8 位短邀请码（Migration 087）", () => {
  it("app_notices 仅返回生效期内的公告，禁止客户端篡改", async () => {
    const visible = (
      await asUser<{ id: string; priority: number }>(
        A,
        "select id, priority from public.app_notices order by priority desc",
      )
    ).rows;
    expect(visible.length).toBeGreaterThanOrEqual(2);
    expect(visible[0].id).toBe("notice-dev-stage-2026-12");

    // Seed inactive, future, and expired notices as admin
    await db.exec("reset role");
    await db.query(
      `insert into public.app_notices(id, banner_text, title, notice_date, is_active, starts_at, ends_at) values
       ('notice-inactive', '未启用', '未启用', '2026-12-14', false, null, null),
       ('notice-future', '未开始', '未开始', '2026-12-14', true, now() + interval '1 day', null),
       ('notice-expired', '已过期', '已过期', '2026-12-14', true, null, now() - interval '1 hour'),
       ('notice-apk-up', '有新版本可更新', '知间 v0.3.0', '2026-12-14', true, now() - interval '1 minute', now() + interval '7 days')`,
    );

    const visibleAfter = (
      await asUser<{ id: string }>(A, "select id from public.app_notices")
    ).rows.map((r) => r.id);
    expect(visibleAfter).toContain("notice-apk-up");
    expect(visibleAfter).not.toContain("notice-inactive");
    expect(visibleAfter).not.toContain("notice-future");
    expect(visibleAfter).not.toContain("notice-expired");

    // Client write must be rejected
    await expect(
      asUser(
        A,
        `insert into public.app_notices(id, banner_text, title, notice_date) values ('hack', 'x', 'x', '2026-12-14')`,
      ),
    ).rejects.toThrow();

    // Semver helper checks
    expect(compareSemver("0.2.0", "0.3.0")).toBe(-1);
    expect(compareSemver("0.3.0", "0.3.0")).toBe(0);
    expect(compareSemver("1.0.0", "0.9.9")).toBe(1);
  });

  it("8 位短邀请码生成、待接受可见、小写无横线核销、撤销与一次性失效", async () => {
    const space = (
      await asUser<{ r: { id: string } }>(
        A,
        "select public.relationship_action('create', $1::jsonb) as r",
        [JSON.stringify({ name: "海风小屋", type: "friend" })],
      )
    ).rows[0].r;

    const inv1 = (
      await asUser<{ r: { expiresAt: string; shortCode: string } }>(
        A,
        "select public.relationship_action('invite', $1::jsonb) as r",
        [JSON.stringify({ relationshipId: space.id, tokenHash: "a".repeat(64) })],
      )
    ).rows[0].r;
    expect(isValidShortCode(inv1.shortCode)).toBe(true);
    expect(formatShortCodeInput(inv1.shortCode.replace("-", "").toLowerCase())).toBe(
      inv1.shortCode,
    );

    // Non-member cannot list invites
    await expect(
      asUser(C, "select public.list_relationship_invites($1)", [space.id]),
    ).rejects.toThrow("FORBIDDEN");

    // Member A sees active short_code while pending
    const list1 = (
      await asUser<{ r: Array<{ status: string; short_code: string | null }> }>(
        A,
        "select public.list_relationship_invites($1) as r",
        [space.id],
      )
    ).rows[0].r;
    expect(list1[0].status).toBe("pending");
    expect(list1[0].short_code).toBe(inv1.shortCode);

    // Generating a 2nd invite revokes inv1
    const inv2 = (
      await asUser<{ r: { expiresAt: string; shortCode: string } }>(
        A,
        "select public.relationship_action('invite', $1::jsonb) as r",
        [JSON.stringify({ relationshipId: space.id, tokenHash: "b".repeat(64) })],
      )
    ).rows[0].r;
    expect(isValidShortCode(inv2.shortCode)).toBe(true);
    expect(inv2.shortCode).not.toBe(inv1.shortCode);

    // Old revoked code is rejected
    await expect(
      asUser(B, "select public.relationship_action('accept', $1::jsonb)", [
        JSON.stringify({ shortCode: inv1.shortCode }),
      ]),
    ).rejects.toThrow("INVITE_EXPIRED_OR_USED");

    // Invalid code format rejected
    await expect(
      asUser(B, "select public.relationship_action('accept', $1::jsonb)", [
        JSON.stringify({ shortCode: "0000-1111" }),
      ]),
    ).rejects.toThrow("INVITE_INVALID");

    // B joins cleanly using lowercase unformatted short code
    const joined = (
      await asUser<{ r: { id: string } }>(
        B,
        "select public.relationship_action('accept', $1::jsonb) as r",
        [JSON.stringify({ shortCode: inv2.shortCode.replace("-", "").toLowerCase() })],
      )
    ).rows[0].r;
    expect(joined.id).toBe(space.id);

    // Once used, short_code is hidden from list & cannot be reused by C
    const listAfter = (
      await asUser<{ r: Array<{ status: string; short_code: string | null }> }>(
        A,
        "select public.list_relationship_invites($1) as r",
        [space.id],
      )
    ).rows[0].r;
    expect(listAfter.every((row) => row.short_code === null)).toBe(true);

    await expect(
      asUser(C, "select public.relationship_action('accept', $1::jsonb)", [
        JSON.stringify({ shortCode: inv2.shortCode }),
      ]),
    ).rejects.toThrow("INVITE_EXPIRED_OR_USED");
  });
});
