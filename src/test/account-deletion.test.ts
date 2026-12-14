// Historical advice protocol through 053; current single-pipeline tests are in cross-user-advice.test.ts.
import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, it, expect } from "vitest";

// P0-05：删除私人数据并注销（7 天宽限 + 匿名化注销）。
// 语义：宽限期内完全静默且可逆；到期删除本人全部数据，他人数据分毫不动。
const A = "50000000-0000-0000-0000-000000000001";
const B = "50000000-0000-0000-0000-000000000002";
let db: PGlite;
let rid = ""; // A + B 的双人空间
let ridSolo = ""; // 仅 A 的单人空间
let ridBSolo = ""; // 仅 B 的空间（与 A 无关，必须原样保留）

async function as(uid: string) {
  await db.exec(
    `reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false)`,
  );
}
async function superuser(sql: string) {
  await db.exec(`reset role;${sql}`);
}
async function pending() {
  await db.exec("reset role");
  return (
    await db.query<{ relationship_id: string; source_user_id: string }>(
      "select relationship_id,source_user_id from public.pending_advice_sources()",
    )
  ).rows;
}
async function publish(
  source: string,
  relationship: string,
  target: string,
) {
  await db.exec("reset role");
  const job = (await db.query<{j:{id:string;token:string}|null}>("select public.claim_advice_job() j")).rows[0].j;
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
async function scalar(sql: string): Promise<unknown> {
  await db.exec("reset role");
  return (await db.query<{ v: unknown }>(`select (${sql}) v`)).rows[0].v;
}
async function requestDeletion(uid: string) {
  await as(uid);
  await db.query("select public.request_account_deletion()");
}
async function withdrawDeletion(uid: string) {
  await as(uid);
  await db.query("select public.withdraw_account_deletion()");
}

beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort().filter(f => f < "202610290054_single_advice_pipeline.sql"))
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  await as(A);
  rid = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"del-pair","type":"friend"}') r`,
    )
  ).rows[0].r.id;
  ridSolo = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"del-solo","type":"friend"}') r`,
    )
  ).rows[0].r.id;
  await as(B);
  ridBSolo = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"del-b-solo","type":"friend"}') r`,
    )
  ).rows[0].r.id;
  await superuser(
    `insert into public.relationship_members values('${rid}','${B}',now());`,
  );
}, 30000);
afterAll(async () => {
  await db?.close();
});

it("宽限期内完全静默（不分析、不推送、不建回顾任务），撤回即恢复", async () => {
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','有点累','疲倦');`,
  );
  expect(await pending()).toContainEqual({
    relationship_id: rid,
    source_user_id: A,
  });
  await requestDeletion(A);
  expect(await pending()).toEqual([]);
  // 建议发布拒绝：宽限期用户无论作为来源还是接收方
  await superuser(
    `insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${B}','还好','平静');`,
  );
  expect(await publish(A, rid, B)).toBe(false);
  expect(await publish(B, rid, A)).toBe(false);
  // 回顾任务：宽限期用户不建新任务
  await superuser(
    `update public.review_runtime set ready=true;
     insert into public.ai_permissions(owner_id,scope,enabled,version,auto_enabled,cadence_days,next_run_at,processing_since) values('${A}','emotion',true,1,true,5,now()-interval '1 hour',now()-interval '30 days')
     on conflict(owner_id,scope) do update set next_run_at=excluded.next_run_at,processing_since=excluded.processing_since;`,
  );
  expect(await scalar("select public.claim_review_job()")).toBeNull();
  // 撤回：全部恢复
  await withdrawDeletion(A);
  expect(await pending()).toContainEqual({
    relationship_id: rid,
    source_user_id: A,
  });
  await scalar("select public.claim_review_job()");
  expect(
    await scalar(
      `select count(*)::int from public.review_jobs where owner_id='${A}'`,
    ),
  ).toBeGreaterThan(0);
  await superuser(`delete from public.review_jobs;`);
});

it("注销请求只能本人读写", async () => {
  await requestDeletion(A);
  expect(
    await scalar(`select count(*)::int from public.deletion_requests where user_id='${A}'`),
  ).toBe(1);
  await as(B);
  expect(
    (await db.query<{ c: number }>("select count(*)::int c from public.deletion_requests"))
      .rows[0].c,
  ).toBe(0);
  await expect(
    db.query(`insert into public.deletion_requests(user_id) values('${A}')`),
  ).rejects.toThrow();
  await withdrawDeletion(A);
  expect(
    await scalar("select count(*)::int from public.deletion_requests"),
  ).toBe(0);
});

it("到期执行：删除本人全部数据，他人数据分毫不动", async () => {
  await superuser(`
    delete from public.private_notes where owner_id='${B}';
    insert into public.profiles(id,display_name) values('${A}','A同学'),('${B}','B同学')
      on conflict (id) do update set display_name=excluded.display_name;
    insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${A}','A的私人情绪','疲倦');
    insert into public.private_notes(relationship_id,owner_id,content,mood) values('${rid}','${B}','B的私人情绪','平静');
    insert into public.relationship_advice_settings(relationship_id,owner_id,enabled) values('${rid}','${A}',true),('${rid}','${B}',true);
    insert into public.relationship_advice(relationship_id,source_user_id,target_user_id,title,advice)
      values('${rid}','${A}','${B}','给B的建议','内容B'),('${rid}','${B}','${A}','给A的建议','内容A');
    insert into public.relationship_wish_cards(id,relationship_id,sender_id,recipient_id,public_content) values('70000000-0000-0000-0000-000000000001','${rid}','${B}','${A}','B发给A的卡');
    insert into public.personal_items(owner_id,kind,content) values('${A}','todo','A的待办');
  `);
  const cardId = (
    await db.query<{ id: string }>(
      `select id from public.relationship_wish_cards where recipient_id='${A}'`,
    )
  ).rows[0].id;
  await superuser(`
    insert into public.wish_card_replies(card_id,author_id,content) values('${cardId}','${A}','A的回复'),('${cardId}','${B}','B的回复');
    insert into public.negotiations(id,relationship_id,created_by,topic) values('60000000-0000-0000-0000-000000000001','${rid}','${B}','一起安排');
    insert into public.negotiation_contributions(negotiation_id,user_id,private_draft,consent_version)
      values('60000000-0000-0000-0000-000000000001','${B}','B的想法',1),('60000000-0000-0000-0000-000000000001','${A}','A的想法',1);
  `);
  await requestDeletion(A);
  await superuser(`select public.execute_account_deletion('${A}')`);

  // 本人数据：全部删除
  expect(await scalar(`select count(*)::int from public.private_notes where owner_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.personal_items where owner_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.relationship_advice`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.relationship_advice_settings where owner_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.negotiation_contributions where user_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.contribution_versions where user_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.wish_card_replies where author_id='${A}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.relationship_members where user_id='${A}'`)).toBe(0);
  // 他人数据：分毫不动
  expect(await scalar(`select count(*)::int from public.private_notes where owner_id='${B}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.relationship_advice_settings where owner_id='${B}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.relationship_wish_cards`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.wish_card_replies where author_id='${B}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.negotiation_contributions where user_id='${B}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.contribution_versions where user_id='${B}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.relationship_members where relationship_id='${rid}'`)).toBe(1);
  expect(await scalar(`select count(*)::int from public.relationships where id='${ridBSolo}'`)).toBe(1);
  // 单人空间（仅剩 A）整体删除；双人空间保留
  expect(await scalar(`select count(*)::int from public.relationships where id='${ridSolo}'`)).toBe(0);
  expect(await scalar(`select count(*)::int from public.relationships where id='${rid}'`)).toBe(1);
  // 未达成协商取消；B 的想法草稿保留
  expect(await scalar(`select status from public.negotiations where id='60000000-0000-0000-0000-000000000001'`)).toBe("CANCELLED");
  expect(await scalar(`select private_draft from public.negotiation_contributions where user_id='${B}'`)).toBe("B的想法");
  // 身份匿名化，B 的资料不变
  expect(await scalar(`select display_name from public.profiles where id='${A}'`)).toBe("已注销用户");
  expect(await scalar(`select display_name from public.profiles where id='${B}'`)).toBe("B同学");
});

it("收尾：移除注销请求行（幂等）", async () => {
  await superuser(`select public.complete_account_deletion('${A}')`);
  expect(
    await scalar("select count(*)::int from public.deletion_requests"),
  ).toBe(0);
  await superuser(`select public.complete_account_deletion('${A}')`);
});
