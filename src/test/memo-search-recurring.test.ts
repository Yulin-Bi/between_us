import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { personalInput } from "../features/memo/service";

const A = "30000000-0000-0000-0000-000000000001";
const B = "30000000-0000-0000-0000-000000000002";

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
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
}, 30000);

afterAll(async () => {
  await db?.close();
});

describe("个人备忘关键词搜索与轻量重复待办（Migration 088）", () => {
  it("随记不可设置 repeat_rule，待办勾选完成后原子生成下一次且反选复选不重复生成", async () => {
    // Zod validation rejects repeat_rule on memo
    expect(
      personalInput.safeParse({
        kind: "memo",
        content: "随记测试",
        due_at: null,
        repeat_rule: "daily",
      }).success,
    ).toBe(false);

    // DB constraint also rejects repeat_rule on memo
    await expect(
      asUser(
        A,
        "insert into public.personal_items(kind, content, repeat_rule) values ('memo', '随记测试', 'daily')",
      ),
    ).rejects.toThrow();

    // Direct write to next_occurrence_id is forbidden for authenticated
    await expect(
      asUser(
        A,
        "insert into public.personal_items(kind, content, next_occurrence_id) values ('todo', '越权写字段', null)",
      ),
    ).rejects.toThrow();

    // Insert a daily todo scheduled for 2030-06-10
    const daily = (
      await asUser<{ id: string }>(
        A,
        "insert into public.personal_items(kind, content, due_at, repeat_rule) values ('todo', '每天喝够八杯水', '2030-06-10', 'daily') returning id",
      )
    ).rows[0];

    // Peer B cannot toggle A's todo
    await expect(
      asUser(B, "select public.toggle_personal_todo($1, true)", [daily.id]),
    ).rejects.toThrow("NOT_FOUND");

    // Completing daily todo spawns next occurrence for 2030-06-11
    const res1 = (
      await asUser<{
        r: {
          item: { id: string; completed_at: string | null; repeat_rule: string };
          spawned: { id: string; due_at: string; content: string; repeat_rule: string } | null;
        };
      }>(A, "select public.toggle_personal_todo($1, true) as r", [daily.id])
    ).rows[0].r;
    expect(res1.item.completed_at).not.toBeNull();
    expect(res1.spawned).not.toBeNull();
    expect(res1.spawned!.due_at).toBe("2030-06-11");
    expect(res1.spawned!.content).toBe("每天喝够八杯水");
    expect(res1.spawned!.repeat_rule).toBe("daily");

    // Uncheck then re-check same item -> MUST NOT spawn a 2nd copy
    await asUser(A, "select public.toggle_personal_todo($1, false)", [daily.id]);
    const res2 = (
      await asUser<{ r: { spawned: unknown } }>(
        A,
        "select public.toggle_personal_todo($1, true) as r",
        [daily.id],
      )
    ).rows[0].r;
    expect(res2.spawned).toBeNull();

    // Insert a weekly todo scheduled for 2030-06-10 -> spawns 2030-06-17
    const weekly = (
      await asUser<{ id: string }>(
        A,
        "insert into public.personal_items(kind, content, due_at, repeat_rule) values ('todo', '给绿植浇水', '2030-06-10', 'weekly') returning id",
      )
    ).rows[0];
    const resW = (
      await asUser<{ r: { spawned: { due_at: string; repeat_rule: string } | null } }>(
        A,
        "select public.toggle_personal_todo($1, true) as r",
        [weekly.id],
      )
    ).rows[0].r;
    expect(resW.spawned?.due_at).toBe("2030-06-17");
    expect(resW.spawned?.repeat_rule).toBe("weekly");

    // Non-recurring todo spawns null
    const plain = (
      await asUser<{ id: string }>(
        A,
        "insert into public.personal_items(kind, content) values ('todo', '买咖啡豆') returning id",
      )
    ).rows[0];
    const resPlain = (
      await asUser<{ r: { item: { completed_at: string | null }; spawned: unknown } }>(
        A,
        "select public.toggle_personal_todo($1, true) as r",
        [plain.id],
      )
    ).rows[0].r;
    expect(resPlain.item.completed_at).not.toBeNull();
    expect(resPlain.spawned).toBeNull();
  });

  it("关键词搜索遵循 RLS，仅命中本人记录", async () => {
    await asUser(
      B,
      "insert into public.personal_items(kind, content) values ('memo', '咖啡馆偶遇小猫')",
    );
    const hitsA = (
      await asUser<{ content: string }>(
        A,
        "select content from public.personal_items where content ilike $1",
        ["%咖啡%"],
      )
    ).rows;
    expect(hitsA.map((r) => r.content)).toEqual(["买咖啡豆"]);
  });
});
