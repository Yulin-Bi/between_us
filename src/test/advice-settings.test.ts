// Historical advice protocol through 053; current single-pipeline tests are in cross-user-advice.test.ts.
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";

// P0-02：关系建议设置的一致性。
// 语义（用户确认）：无设置记录 = 默认开启；每天最多分析一次；情绪空间有新记录才分析。
const A = "40000000-0000-0000-0000-000000000001";
const B = "40000000-0000-0000-0000-000000000002";
let db: PGlite;
let rid = ""; // A + B 的双人空间
let ridSolo = ""; // 仅 A 的单人空间
let ridB = ""; // 仅 B 的空间（A 不是成员）

async function as(uid: string) {
  await db.exec(
    `reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false)`,
  );
}
async function saveSettings(
  uid: string,
  items: { relationshipId: string; enabled: boolean }[],
) {
  await as(uid);
  await db.query("select public.set_advice_settings($1::jsonb)", [
    JSON.stringify(items),
  ]);
}
async function rows(owner: string) {
  await db.exec("reset role");
  return (
    await db.query<{
      relationship_id: string;
      enabled: boolean;
      last_analyzed_at: string | null;
    }>(
      `select relationship_id,enabled,last_analyzed_at from public.relationship_advice_settings where owner_id='${owner}'`,
    )
  ).rows;
}
async function pending() {
  await db.exec("reset role");
  return (
    await db.query<{ relationship_id: string; source_user_id: string }>(
      "select relationship_id,source_user_id from public.pending_advice_sources()",
    )
  ).rows;
}
async function superuser(sql: string) {
  await db.exec(`reset role;${sql}`);
}
/** 清到“默认开启、无水位、无情绪记录”的基线。 */
async function resetBaseline() {
  await superuser(
    `delete from public.private_notes where owner_id='${A}';delete from public.relationship_advice_settings where owner_id='${A}';`,
  );
}
async function createSpace(uid: string, name: string) {
  await as(uid);
  return (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"${name}","type":"friend"}') r`,
    )
  ).rows[0].r.id;
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort().filter(f => f < "202610290054_single_advice_pipeline.sql"))
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  rid = await createSpace(A, "advice-pair");
  ridSolo = await createSpace(A, "advice-solo");
  ridB = await createSpace(B, "advice-b-only");
  await superuser(
    `insert into public.relationship_members values('${rid}','${B}',now());`,
  );
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("保存明确的 false 并持久化（此前关闭无法表达）", async () => {
  await resetBaseline();
  await saveSettings(A, [{ relationshipId: rid, enabled: false }]);
  const saved = await rows(A);
  expect(saved).toEqual([
    { relationship_id: rid, enabled: false, last_analyzed_at: null },
  ]);
});

it("重新保存 true 保留每日水位", async () => {
  await resetBaseline();
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  await superuser(
    `update public.relationship_advice_settings set last_analyzed_at=now()-interval '2 hours' where owner_id='${A}';`,
  );
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  const saved = await rows(A);
  expect(saved).toHaveLength(1);
  expect(saved[0].enabled).toBe(true);
  expect(saved[0].last_analyzed_at).not.toBeNull();
});

it("非成员空间不写入；空提交清空本人设置", async () => {
  await resetBaseline();
  // A 不是 ridB 的成员：提交后不产生任何行。
  await saveSettings(A, [{ relationshipId: ridB, enabled: true }]);
  expect(await rows(A)).toHaveLength(0);
  // A 是 rid 的成员：正常写入，空提交清空。
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  expect(await rows(A)).toHaveLength(1);
  await saveSettings(A, []);
  expect(await rows(A)).toHaveLength(0);
});

it("默认开启：无记录 + 新情绪 → 进入待分析；无情绪 → 不进入", async () => {
  await resetBaseline();
  expect(await pending()).toEqual([]);
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','最近有点累','疲惫');`,
  );
  expect(await pending()).toEqual([
    { relationship_id: rid, source_user_id: A },
  ]);
});

it("明确关闭后不再进入待分析", async () => {
  await resetBaseline();
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','最近有点累','疲惫');`,
  );
  await saveSettings(A, [{ relationshipId: rid, enabled: false }]);
  expect(await pending()).toEqual([]);
});

it("24 小时内已分析 → 不进入（每天最多一次）", async () => {
  await resetBaseline();
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','最近有点累','疲惫');`,
  );
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  await superuser(
    `update public.relationship_advice_settings set last_analyzed_at=now()-interval '2 hours' where owner_id='${A}';`,
  );
  expect(await pending()).toEqual([]);
  await superuser(
    `update public.relationship_advice_settings set last_analyzed_at=now()-interval '25 hours' where owner_id='${A}';`,
  );
  expect(await pending()).toEqual([
    { relationship_id: rid, source_user_id: A },
  ]);
});

it("水位之后没有新情绪 → 不进入（只有情绪空间有更新才调模型）", async () => {
  await resetBaseline();
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood,created_at) values('${rid}','${A}','这条是旧的','疲惫',now()-interval '30 hours');`,
  );
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  await superuser(
    `update public.relationship_advice_settings set last_analyzed_at=now()-interval '25 hours' where owner_id='${A}';`,
  );
  expect(await pending()).toEqual([]);
});

it("单人空间（没有对方）不进入待分析", async () => {
  await resetBaseline();
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${ridSolo}','${A}','只有我一个人','平静');`,
  );
  expect(await pending()).toEqual([]);
});

it("单空间开关：只改目标空间，不影响其他空间和每日水位", async () => {
  await resetBaseline();
  await saveSettings(A, [
    { relationshipId: rid, enabled: true },
    { relationshipId: ridSolo, enabled: false },
  ]);
  await superuser(
    `update public.relationship_advice_settings set last_analyzed_at=now()-interval '2 hours' where owner_id='${A}';`,
  );
  await as(A);
  await db.query("select public.set_advice_setting($1,false)", [rid]);
  const saved = await rows(A);
  const pair = saved.find((r) => r.relationship_id === rid);
  const solo = saved.find((r) => r.relationship_id === ridSolo);
  expect(pair?.enabled).toBe(false);
  expect(pair?.last_analyzed_at).not.toBeNull();
  expect(solo?.enabled).toBe(false);
});

it("单空间开关：非成员空间拒绝写入", async () => {
  await resetBaseline();
  await as(A);
  await db.query("select public.set_advice_setting($1,true)", [ridB]);
  expect(
    (await rows(A)).filter((r) => r.relationship_id === ridB),
  ).toHaveLength(0);
});

it("成员可修改空间名称；非成员与非法名称被拒绝", async () => {
  await as(A);
  await db.query("select public.rename_relationship($1,$2)", [
    rid,
    "改过的名字",
  ]);
  await superuser("select 1");
  const renamed = (
    await db.query<{ name: string }>(
      `select name from public.relationships where id='${rid}'`,
    )
  ).rows[0].name;
  expect(renamed).toBe("改过的名字");
  await as(A);
  await expect(
    db.query("select public.rename_relationship($1,$2)", [ridB, "不该改的"]),
  ).rejects.toThrow();
  await expect(
    db.query("select public.rename_relationship($1,$2)", [rid, "   "]),
  ).rejects.toThrow();
  await expect(
    db.query("select public.rename_relationship($1,$2)", [
      rid,
      "x".repeat(41),
    ]),
  ).rejects.toThrow();
});

/** 模拟 worker 在 LLM 返回后调用发布核验。 */
async function publish(
  source: string,
  relationship: string,
  target: string,
) {
  await db.exec("reset role");
  const job = (await db.query<{ j: {id:string;token:string}|null }>(
    "select public.claim_advice_job() j",
  )).rows[0].j;
  if (!job) return false;
  const matches = (await db.query<{ok:boolean}>(
    "select owner_id=$2 and relationship_id=$3 and target_id=$4 ok from private.advice_jobs where id=$1",
    [job.id,source,relationship,target],
  )).rows[0]?.ok;
  if (!matches) throw Error("Unexpected test job");
  return (
    await db.query<{ publish: boolean }>(
      "select public.publish_relationship_advice($1,$2,$3,$4) as publish",
      [
        job.id,
        job.token,
        "可以约TA出去散散心",
        "TA最近好像有点累，找个轻松的下午一起走走吧",
      ],
    )
  ).rows[0].publish;
}
async function adviceCount() {
  await db.exec("reset role");
  return (
    await db.query<{ count: string }>(
      "select count(*)::text count from public.relationship_advice",
    )
  ).rows[0].count;
}

it("发布核验：成员、开关、来源全部有效才写入", async () => {
  await resetBaseline();
  await superuser(`delete from public.relationship_advice;`);
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','最近有点累','疲惫');`,
  );
  expect(await publish(A, rid, B)).toBe(true);
  expect(await adviceCount()).toBe("1");
});

it("发布核验：关闭/来源删除/成员退出时拒绝且不写入", async () => {
  await resetBaseline();
  await superuser(`delete from public.relationship_advice;`);
  // 已关闭
  await saveSettings(A, [{ relationshipId: rid, enabled: false }]);
  expect(await publish(A, rid, B)).toBe(false);
  // 重新开启，但窗口内来源记录已删光
  await saveSettings(A, [{ relationshipId: rid, enabled: true }]);
  expect(await publish(A, rid, B)).toBe(false);
  // 有记录，但来源方已退出空间
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','最近有点累','疲惫');
     delete from public.relationship_members where relationship_id='${rid}' and user_id='${A}';`,
  );
  expect(await publish(A, rid, B)).toBe(false);
  // 恢复成员后正常写入
  await superuser(
    `insert into public.relationship_members values('${rid}','${A}',now());`,
  );
  expect(await publish(A, rid, B)).toBe(true);
  expect(await adviceCount()).toBe("1");
  // 接收方退出后拒绝
  await superuser(
    `delete from public.relationship_members where relationship_id='${rid}' and user_id='${B}';`,
  );
  expect(await publish(A, rid, B)).toBe(false);
  await superuser(
    `insert into public.relationship_members values('${rid}','${B}',now());`,
  );
  expect(await adviceCount()).toBe("1");
});

it("发布核验：内容长度非法直接报错", async () => {
  await resetBaseline();
  await superuser(`delete from public.relationship_advice;`);
  await db.exec("reset role");
  await expect(
    db.query("select public.publish_relationship_advice($1,$2,$3,$4,$5,$6)", [
      A,
      rid,
      B,
      "",
      "正文",
      new Date(Date.now() - 60 * 60 * 1000).toISOString(),
    ]),
  ).rejects.toThrow();
});

it("接收方只能更新 is_read/accepted，不能改写建议正文（P0-04）", async () => {
  await resetBaseline();
  await superuser(`delete from public.relationship_advice;`);
  await superuser(
    `insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice)
     values('${rid}','${A}','${B}','原始标题','原始正文');`,
  );
  const adviceId = (
    await db.query<{ id: string }>(
      `select id from public.relationship_advice where target_user_id='${B}'`,
    )
  ).rows[0].id;
  // 接收方可通过 RPC 标记接受（RPC 只 SET 授予的列）
  await as(B);
  await db.query("select public.accept_advice($1)", [adviceId]);
  // 接收方改写正文/标题：列权限拒绝
  await expect(
    db.query(
      `update public.relationship_advice set advice='篡改' where target_user_id='${B}'`,
    ),
  ).rejects.toThrow();
  await expect(
    db.query(
      `update public.relationship_advice set title='篡改' where target_user_id='${B}'`,
    ),
  ).rejects.toThrow();
  // 非接收方（来源方）：RLS 静默过滤，0 行生效
  await as(A);
  await db.query(
    `update public.relationship_advice set is_read=false, accepted=false where target_user_id='${B}'`,
  );
  // 正文保持原样，接受状态已生效
  await superuser("select 1");
  const row = (
    await db.query<{ advice: string; accepted: boolean }>(
      `select advice,accepted from public.relationship_advice where id='${adviceId}'`,
    )
  ).rows[0];
  expect(row.advice).toBe("原始正文");
  expect(row.accepted).toBe(true);
});
