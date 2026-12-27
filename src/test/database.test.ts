import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, describe, it, expect } from "vitest";
const A = "10000000-0000-0000-0000-000000000001",
  B = "10000000-0000-0000-0000-000000000002",
  C = "10000000-0000-0000-0000-000000000003";
let db: PGlite;
let rid: string;
let r2: string;
async function as(user: string, sql: string) {
  await db.exec(
    `reset role;set role authenticated;select set_config('request.jwt.claim.sub','${user}',false);`,
  );
  return db.query(sql);
}
async function rpc(user: string, action: string, payload: object) {
  await as(user, "select 1");
  const result = await db.query<{ result: { id: string } }>(
    "select public.relationship_action($1,$2::jsonb) result",
    [action, JSON.stringify(payload)],
  );
  return result.rows[0].result;
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  rid = (await rpc(A, "create", { name: "好友", type: "friend" })).id;
  r2 = (await rpc(A, "create", { name: "家人", type: "family" })).id;
  await rpc(A, "invite", { relationshipId: rid, tokenHash: "a".repeat(64) });
  await rpc(B, "accept", { tokenHash: "a".repeat(64) });
}, 30000);
afterAll(async () => {
  await db?.close();
});
describe("PostgreSQL 实际 RLS / A B C", () => {
  it("即使可信写入也不能绕过双成员触发器", async () => {
    await db.exec("reset role");
    await expect(
      db.query(
        "insert into public.relationship_members(relationship_id,user_id) values($1,$2)",
        [rid, C],
      ),
    ).rejects.toThrow("SPACE_FULL");
  });
  it("A/B 看不到对方笔记；同一人按空间检索", async () => {
    await as(
      A,
      `insert into public.private_notes(relationship_id,content) values('${rid}','A private'),('${r2}','A other space')`,
    );
    expect(
      (await as(B, "select * from public.private_notes")).rows,
    ).toHaveLength(0);
    expect(
      (
        await as(
          A,
          `select * from public.private_notes where relationship_id='${rid}'`,
        )
      ).rows,
    ).toHaveLength(1);
    await as(
      B,
      `insert into public.private_notes(relationship_id,content) values('${rid}','B private')`,
    );
    expect(
      (
        await as(
          A,
          `select * from public.private_notes where relationship_id='${rid}'`,
        )
      ).rows,
    ).toHaveLength(1);
  });
  it("禁止伪造 owner、改归属、跨空间写入", async () => {
    await expect(
      as(
        B,
        `insert into public.private_notes(relationship_id,owner_id,content) values('${rid}','${A}','attack')`,
      ),
    ).rejects.toThrow();
    await expect(
      as(A, `update public.private_notes set owner_id='${B}'`),
    ).rejects.toThrow();
    await expect(
      as(
        C,
        `insert into public.private_notes(relationship_id,content) values('${rid}','attack')`,
      ),
    ).rejects.toThrow();
  });
  it("第三用户看不到关系和所有共享表", async () => {
    for (const table of [
      "relationships",
      "relationship_members",
      "private_notes",
      "agent_threads",
      "agent_messages",
      "negotiations",
      "negotiation_contributions",
      "proposals",
      "proposal_votes",
    ])
      expect((await as(C, `select * from public.${table}`)).rows).toHaveLength(
        0,
      );
  });
  it("共享任务表和相关数据库函数引用都已退役", async () => {
    expect(
      (await as(A, "select to_regclass('public.shared_tasks') as legacy")).rows,
    ).toEqual([{ legacy: null }]);
    expect(
      (
        await as(
          A,
          `select proname from pg_proc
           where pronamespace in ('public'::regnamespace,'private'::regnamespace)
             and prosrc ~* '\\mshared_tasks\\M'`,
        )
      ).rows,
    ).toEqual([]);
    await expect(
      as(A, "select public.negotiation_action('task','{}')"),
    ).rejects.toThrow("INVALID_ACTION");
  });
  it("邀请哈希和审计对客户端完全关闭", async () => {
    expect((await as(A, "select to_regclass('public.audit_events') as audit, to_regclass('public.private_insights') as legacy")).rows).toEqual([{audit:null,legacy:null}]);
    for (const table of ["relationship_invites"])
      for (const verb of [
        `select * from public.${table}`,
        `delete from public.${table}`,
      ])
        await expect(as(A, verb)).rejects.toThrow();
  });
  it("复用邀请和第三人被数据库拒绝", async () => {
    await expect(
      rpc(C, "accept", { tokenHash: "a".repeat(64) }),
    ).rejects.toThrow("INVITE_EXPIRED_OR_USED");
    await expect(
      rpc(A, "invite", { relationshipId: rid, tokenHash: "b".repeat(64) }),
    ).rejects.toThrow("SPACE_FULL");
    expect(
      (
        await as(
          A,
          `select * from public.relationship_members where relationship_id='${rid}'`,
        )
      ).rows,
    ).toHaveLength(2);
  });
  it("撤销和过期邀请失效", async () => {
    await rpc(A, "invite", { relationshipId: r2, tokenHash: "c".repeat(64) });
    await rpc(A, "revoke-invite", { relationshipId: r2 });
    await expect(
      rpc(C, "accept", { tokenHash: "c".repeat(64) }),
    ).rejects.toThrow("INVITE_EXPIRED_OR_USED");
    await rpc(A, "invite", { relationshipId: r2, tokenHash: "d".repeat(64) });
    await db.exec(
      `reset role;update public.relationship_invites set expires_at=now()-interval '1 second' where token_hash='${"d".repeat(64)}'`,
    );
    await expect(
      rpc(C, "accept", { tokenHash: "d".repeat(64) }),
    ).rejects.toThrow("INVITE_EXPIRED_OR_USED");
  });
  it("敏感共享表禁止客户端直接写", async () => {
    for (const table of [
      "relationships",
      "relationship_members",
      "agent_threads",
      "agent_messages",
      "negotiations",
      "negotiation_contributions",
      "proposals",
      "proposal_votes",
    ])
      await expect(as(A, `delete from public.${table}`)).rejects.toThrow();
  });
  it("匿名没有表权限", async () => {
    await db.exec("reset role;set role anon");
    await expect(
      db.query("select * from public.private_notes"),
    ).rejects.toThrow();
  });
  it("个人备忘本人CRUD，关系伙伴与第三人不可读写", async () => {
    await as(A,"insert into public.personal_items(kind,content) values('todo','A personal')");
    expect((await as(B,"select * from public.personal_items")).rows).toHaveLength(0);
    expect((await as(C,"update public.personal_items set content='attack' returning id")).rows).toHaveLength(0);
    expect((await as(B,"delete from public.personal_items returning id")).rows).toHaveLength(0);
    expect((await as(A,"update public.personal_items set completed_at=now() returning id")).rows).toHaveLength(1);
    expect((await as(A,"select * from public.personal_items")).rows).toHaveLength(1);
  });
  it("备忘禁止伪造主体、开启未实现AI、修改服务端时间和匿名读取", async () => {
    await expect(as(A,`insert into public.personal_items(owner_id,kind,content) values('${B}','memo','attack')`)).rejects.toThrow();
    await expect(as(A,`update public.personal_items set owner_id='${B}'`)).rejects.toThrow();
    await expect(as(A,"update public.personal_items set ai_opt_in=true")).rejects.toThrow();
    await expect(as(A,"update public.personal_items set created_at=now()" )).rejects.toThrow();
    await expect(as(A,"insert into public.personal_items(kind,content,completed_at) values('memo','invalid',now())")).rejects.toThrow();
    await db.exec("reset role;set role anon");
    await expect(db.query("select * from public.personal_items")).rejects.toThrow();
  });
  it("删除本人私人数据包括个人备忘且不删除别人的备忘", async () => {
    await as(B,"insert into public.personal_items(kind,content) values('memo','B personal')");
    await as(A,"select public.erase_private_data()");
    expect((await as(A,"select * from public.personal_items")).rows).toHaveLength(0);
    expect((await as(B,"select * from public.personal_items")).rows).toHaveLength(1);
  });
  it("关系成员可互读 profiles 显示名，无关第三人仍不可见", async () => {
    await as(A,`update public.profiles set display_name='阿知' where id='${A}'`);
    expect((await as(B,`select display_name from public.profiles where id='${A}'`)).rows).toHaveLength(1);
    expect((await as(C,`select display_name from public.profiles where id='${A}'`)).rows).toHaveLength(0);
    expect((await as(B,`update public.profiles set display_name='attack' where id='${A}' returning id`)).rows).toHaveLength(0);
  });
  it("协商成员可回看含已作废的历史版本建议，非成员不可见", async () => {
    const nid = "20000000-0000-0000-0000-000000000001";
    await db.exec(
      `reset role;insert into public.negotiations(id,relationship_id,created_by,topic) values('${nid}','${rid}','${A}','回看测试');` +
        `insert into public.proposals(negotiation_id,relationship_id,version,title,description,rationale_public,tasks_json,status) values('${nid}','${rid}',1,'旧版','描述','','[]'::jsonb,'invalidated');`,
    );
    expect((await as(A,`select version from public.proposals where negotiation_id='${nid}'`)).rows).toHaveLength(1);
    expect((await as(B,`select version from public.proposals where negotiation_id='${nid}'`)).rows).toHaveLength(1);
    expect((await as(C,`select version from public.proposals where negotiation_id='${nid}'`)).rows).toHaveLength(0);
  });
  it("会话概览只返回本人的 thread，删除只删除本人 thread 并级联消息", async () => {
    const tid = "30000000-0000-0000-0000-000000000001";
    await db.exec(
      `reset role;
       insert into public.agent_threads(id,relationship_id,owner_id) values('${tid}','${rid}','${A}');
       insert into public.agent_messages(thread_id,relationship_id,owner_id,role,content)
       values('${tid}','${rid}','${A}','user','A 的会话'),('${tid}','${rid}','${A}','assistant','A 的回复');`,
    );
    const overview = await as(
      A,
      `select thread_id,message_count,title from public.chat_threads_page('${rid}',null,null)`,
    );
    expect(overview.rows).toHaveLength(1);
    const row = overview.rows[0] as {
      message_count: string | number;
      title: string;
    };
    expect(Number(row.message_count)).toBe(2);
    expect(row.title).toBe("A 的会话");
    expect(
      (await as(B, `select * from public.chat_threads_page('${rid}',null,null)`)).rows,
    ).toHaveLength(0);
    const denied = await as(
      B,
      `select public.delete_chat_thread('${rid}','${tid}') as removed`,
    );
    expect(denied.rows[0]).toEqual({ removed: false });
    const removed = await as(
      A,
      `select public.delete_chat_thread('${rid}','${tid}') as removed`,
    );
    expect(removed.rows[0]).toEqual({ removed: true });
    expect(
      (await as(A, `select * from public.agent_messages where thread_id='${tid}'`))
        .rows,
    ).toHaveLength(0);
    const t2 = "30000000-0000-0000-0000-000000000002";
    const t3 = "30000000-0000-0000-0000-000000000003";
    await db.exec(
      `reset role;
       insert into public.agent_threads(id,relationship_id,owner_id)
       values('${t2}','${rid}','${A}'),('${t3}','${rid}','${A}');`,
    );
    const all = await as(
      A,
      `select public.delete_all_chat_threads('${rid}') as removed`,
    );
    expect((all.rows[0] as { removed: number }).removed).toBe(2);
    expect(
      (await as(A, `select * from public.chat_threads_page('${rid}',null,null)`)).rows,
    ).toHaveLength(0);
  });
});

it('automatic permissions remain private and retired manual functions are unavailable',async()=>{
 await db.exec('reset role;update public.review_runtime set ready=true');
 await as(A,"select public.configure_review('memo',true)");
 expect((await as(B,'select distinct owner_id from public.ai_permissions')).rows).toEqual([{owner_id:B}]);
 expect((await as(C,'select distinct owner_id from public.ai_permissions')).rows).toEqual([{owner_id:C}]);
 await expect(as(B,`update public.ai_permissions set enabled=true where owner_id='${A}'`)).rejects.toThrow();
 await expect(as(A,"select public.set_ai_permission('memo',true)")).rejects.toThrow();
 await expect(as(A,`select public.save_insight_admin('${A}','memo',null,1,'forged',1)`)).rejects.toThrow();
 await expect(as(A,"insert into public.private_insights(owner_id,scope,permission_version,content,source_count) values(auth.uid(),'memo',1,'forged',1)")).rejects.toThrow();
 await expect(as(A,"select public.configure_review('relationship',true)")).rejects.toThrow('FORBIDDEN');
 await as(A,'select public.erase_private_data()');
 expect((await as(A,'select * from public.ai_permissions where enabled')).rows).toHaveLength(0);
});
