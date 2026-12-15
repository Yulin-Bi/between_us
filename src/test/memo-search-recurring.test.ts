import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { memoSearchFilter, personalInput } from "../features/memo/service";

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

    // Direct write to next_occurrence_generated is forbidden for authenticated
    await expect(
      asUser(
        A,
        "insert into public.personal_items(kind, content, next_occurrence_generated) values ('todo', '越权写字段', false)",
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
    const { operator, pattern } = memoSearchFilter("咖啡");
    expect(operator).toBe("like");
    const hitsA = (
      await asUser<{ content: string }>(
        A,
        `select content from public.personal_items where content ${operator} $1`,
        [pattern],
      )
    ).rows;
    expect(hitsA.map((r) => r.content)).toEqual(["买咖啡豆"]);
  });

  it("混合关键词忽略字母大小写，百分号、下划线与反斜杠按原文匹配", async () => {
    const keyword = "周末abc_96%\\";
    const { operator, pattern } = memoSearchFilter(keyword);
    expect(operator).toBe("ilike");
    const content = "写下周末ABC_96%\\计划";
    await asUser(A, "insert into public.personal_items(kind, content) values ('memo',$1),('memo',$2)",
      [content, "周末ABCX96Y\\计划"]);
    const hits = await asUser(A,
      `select content from public.personal_items where content ${operator} $1`, [pattern]);
    expect(hits.rows).toEqual([{ content }]);
  });
});

it("deleting the middle occurrence cannot reopen issuance or invalidate history on retry", async () => {
  const {id} = (await asUser<{id:string}>(A,
    "insert into public.personal_items(kind,content,repeat_rule) values ('todo','recurrence test','daily') returning id")).rows[0];
  async function toggle(key:string,done:boolean){
    return (await asUser<{spawned:string|null}>(A,
      "select public.toggle_personal_todo($1,$2)#>>'{spawned,id}' spawned",[key,done])).rows[0].spawned;
  }
  async function revision(){
    await db.exec('reset role');
    return (await db.query<{revision:number}>(
      "select revision from private.source_revisions where source_table='personal_items' and source_id=$1",[id])).rows[0].revision;
  }
  const middle=await toggle(id,true);
  expect(middle).toBeTruthy();
  const v=await revision();
  expect(await toggle(id,true)).toBeNull();
  expect(await revision()).toBe(v);
  const last=await toggle(middle!,true);
  expect(last).toBeTruthy();
  await asUser(A,"delete from public.personal_items where id=$1",[middle]);
  await toggle(id,false);
  const undo=await revision();
  await toggle(id,false);
  expect(await revision()).toBe(undo);
  expect(await toggle(id,true)).toBeNull();
  expect((await asUser(A,"select id from public.personal_items where content='recurrence test' and completed_at is null")).rows).toEqual([{id:last}]);
  await expect(asUser(A,"update public.personal_items set next_occurrence_generated=false where id=$1",[id])).rejects.toThrow();
});
