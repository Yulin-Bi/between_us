import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, describe, it, expect } from "vitest";
const A = "20000000-0000-0000-0000-000000000001",
  B = "20000000-0000-0000-0000-000000000002",
  C = "20000000-0000-0000-0000-000000000003";
let db: PGlite;
let rid: string;
let other: string;
async function user(uid: string) {
  await db.exec(
    `reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false);`,
  );
}
async function action(uid: string, name: string, payload: object) {
  await user(uid);
  return (
    await db.query<{ result: { id: string } }>(
      "select public.negotiation_action($1,$2::jsonb) result",
      [name, JSON.stringify(payload)],
    )
  ).rows[0].result;
}
async function generation(
  uid: string,
  nid: string,
  action: string,
  requestId: string,
  result: object | null = null,
  version = 1,
) {
  await db.exec("reset role;set role service_role");
  return (
    await db.query<{ result: Record<string, unknown> }>(
      "select public.generation_action($1,$2,$3,$4,$5,$6::jsonb) result",
      [
        action,
        uid,
        nid,
        version,
        requestId,
        result ? JSON.stringify(result) : null,
      ],
    )
  ).rows[0].result;
}
async function start() {
  const id = crypto.randomUUID();
  await action(A, "start", {
    relationshipId: rid,
    topic: "共同安排",
    requestId: id,
  });
  await action(B, "join", { negotiationId: id, version: 1 });
  return id;
}
async function approve(id: string, uid: string) {
  return action(uid, "approve", {
    negotiationId: id,
    version: 1,
    brief: uid === A ? "A PRIVATE BRIEF" : "B PRIVATE BRIEF",
    consent: true,
  });
}
const proposal = {
  title: "一起散步",
  description: "选择双方舒适的方式",
  rationale_public: "尊重彼此节奏",
  tasks: [{ title: "确认共同空闲时间" }],
  privacy_risk_flag: false,
};
beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort())
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  await user(A);
  rid = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"test","type":"friend"}') r`,
    )
  ).rows[0].r.id;
  other = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"other","type":"family"}') r`,
    )
  ).rows[0].r.id;
  await db.exec(
    `reset role;insert into public.relationship_members values('${rid}','${B}',now());`,
  );
}, 30000);
afterAll(async () => {
  await db?.close();
});
describe("协商、聊天权限与事务门禁", () => {
  it("只有发起者之外的成员能加入；单人授权和第三人生成拒绝", async () => {
    const nid = crypto.randomUUID();
    await action(A, "start", {
      relationshipId: rid,
      topic: "周末",
      requestId: nid,
    });
    await expect(
      action(A, "join", { negotiationId: nid, version: 1 }),
    ).rejects.toThrow("CONFLICT");
    await expect(
      action(C, "join", { negotiationId: nid, version: 1 }),
    ).rejects.toThrow("FORBIDDEN");
    await action(B, "join", { negotiationId: nid, version: 1 });
    await approve(nid, A);
    await expect(
      generation(A, nid, "claim", crypto.randomUUID()),
    ).rejects.toThrow("CONFLICT");
    await approve(nid, B);
    await expect(
      generation(C, nid, "claim", crypto.randomUUID()),
    ).rejects.toThrow("FORBIDDEN");
  });
  it("摘要只本人可读，普通用户无法调用生成管理接口", async () => {
    const nid = await start();
    await approve(nid, A);
    await approve(nid, B);
    await user(A);
    const rows = await db.query<{ user_id: string }>(
      `select user_id from public.negotiation_contributions where negotiation_id='${nid}'`,
    );
    expect(rows.rows).toEqual([{ user_id: A }]);
    await expect(
      db.query("select public.generation_action($1,$2,$3,1,$4,null)", [
        "claim",
        A,
        nid,
        crypto.randomUUID(),
      ]),
    ).rejects.toThrow("permission denied");
  });
  it("生成占用防重；生成期间撤回使晚到结果失效", async () => {
    const nid = await start();
    await approve(nid, A);
    await approve(nid, B);
    const request = crypto.randomUUID();
    const claim = await generation(A, nid, "claim", request);
    expect(claim.briefs).toEqual([
      { approved_brief: "A PRIVATE BRIEF" },
      { approved_brief: "B PRIVATE BRIEF" },
    ]);
    await expect(
      generation(B, nid, "claim", crypto.randomUUID()),
    ).rejects.toThrow("CONFLICT");
    await action(B, "revoke", { negotiationId: nid, version: 1 });
    await expect(
      generation(A, nid, "finish", request, proposal),
    ).rejects.toThrow("CONFLICT");
    await user(A);
    expect(
      (
        await db.query(
          `select * from public.proposals where negotiation_id='${nid}'`,
        )
      ).rows,
    ).toHaveLength(0);
  });
  it("失败后可重试，同版双人确认仅产生一条只读共识", async () => {
    const agreements = async () =>
      (
        await db.query<{ page: { items: unknown[] } }>(
          "select public.list_relationship_agreements($1,'all') as page",
          [rid],
        )
      ).rows[0].page;
    const nid = await start();
    await approve(nid, A);
    await approve(nid, B);
    const first = crypto.randomUUID();
    await generation(A, nid, "claim", first);
    await generation(A, nid, "fail", first);
    const request = crypto.randomUUID();
    await generation(A, nid, "claim", request);
    const created = await generation(A, nid, "finish", request, proposal);
    const pid = created.proposalId;
    expect(await generation(A, nid, "claim", crypto.randomUUID())).toEqual({
      existing: true,
    });
    await expect(
      action(A, "vote", {
        negotiationId: nid,
        version: 2,
        proposalId: pid,
        decision: "accept",
      }),
    ).rejects.toThrow("CONFLICT");
    await action(A, "vote", {
      negotiationId: nid,
      version: 1,
      proposalId: pid,
      decision: "accept",
    });
    await user(A);
    expect((await agreements()).items).toEqual([]);
    await expect(
      action(C, "vote", {
        negotiationId: nid,
        version: 1,
        proposalId: pid,
        decision: "accept",
      }),
    ).rejects.toThrow("FORBIDDEN");
    await action(B, "vote", {
      negotiationId: nid,
      version: 1,
      proposalId: pid,
      decision: "accept",
    });
    await action(B, "vote", {
      negotiationId: nid,
      version: 1,
      proposalId: pid,
      decision: "accept",
    });
    await user(A);
    expect(await agreements()).toEqual({
      counts: { ongoing: 0, done: 0, negotiation: 1 },
      clock: expect.any(String),
      items: [
        {
          id: nid,
          title: "完成了关于「共同安排」的协商",
          origin: "negotiation",
          created_at: expect.any(String),
          done: true,
          mine: null,
          peer: null,
          card_id: null,
          negotiation_id: nid,
        },
      ],
    });
    expect(
      (await db.query("select tasks_json from public.proposals where id=$1", [pid]))
        .rows,
    ).toEqual([{ tasks_json: proposal.tasks }]);
    expect(
      (
        await db.query<{ status: string }>(
          "select status from public.negotiations where id=$1",
          [nid],
        )
      ).rows[0]?.status,
    ).toBe("AGREED");
    await user(C);
    expect(await agreements()).toEqual({
      counts: { ongoing: 0, done: 0, negotiation: 0 },
      clock: null,
      items: [],
    });
  });
  it("要求修改会作废旧版并清除授权，旧版不能投票", async () => {
    const nid = await start();
    await approve(nid, A);
    await approve(nid, B);
    const req = crypto.randomUUID();
    await generation(A, nid, "claim", req);
    const { proposalId } = await generation(A, nid, "finish", req, proposal);
    await action(A, "vote", {
      negotiationId: nid,
      version: 1,
      proposalId,
      decision: "revise",
    });
    await expect(
      action(B, "vote", {
        negotiationId: nid,
        version: 1,
        proposalId,
        decision: "accept",
      }),
    ).rejects.toThrow("CONFLICT");
    await expect(
      generation(A, nid, "claim", crypto.randomUUID(), null, 2),
    ).rejects.toThrow("CONFLICT");
  });
  it("聊天复合外键和管理函数阻止跨人、跨空间会话", async () => {
    await user(A);
    const requestId=crypto.randomUUID();
    const claim = (await db.query<{s:{token:string}}>(
      "select public.begin_chat_request($1,$2,null,'A text') s", [requestId,rid],
    )).rows[0].s;
    await db.exec("reset role;set role service_role");
    const tid = (
      await db.query<{ id: string }>(
        "select public.finish_chat_request($1,$2,$3,'A text','A answer')->>'threadId' id",
        [A,requestId,claim.token],
      )
    ).rows[0].id;
    await expect(db.query("select public.save_chat_with_context(gen_random_uuid(),'attack','attack')")).rejects.toThrow('FORBIDDEN');
    await expect(db.query("select public.save_chat_admin($1,$2,null,'attack','attack')",[A,rid])).rejects.toThrow(/does not exist/);
    await user(B);
    await expect(db.query('select public.chat_context_history($1,$2)',[rid,tid])).rejects.toThrow(/does not exist/);
    expect(
      (await db.query("select * from public.agent_threads")).rows,
    ).toHaveLength(0);
    expect(
      (await db.query("select * from public.agent_messages")).rows,
    ).toHaveLength(0);
    await user(A);
    await expect(db.query('select public.chat_context_history($1,$2)',[other,tid])).rejects.toThrow(/does not exist/);
    await db.exec('reset role');
    await expect(db.query("insert into public.agent_messages(thread_id,relationship_id,owner_id,role,content) values($1,$2,$3,'user','attack')",[tid,other,A])).rejects.toThrow();
    await user(A);
    expect(
      (
        await db.query(
          `select * from public.agent_messages where relationship_id='${other}'`,
        )
      ).rows,
    ).toHaveLength(0);
    await expect(
      db.query("select public.save_chat_admin($1,$2,null,$3,$4)", [
        A,
        rid,
        "forge",
        "forge",
      ]),
    ).rejects.toThrow(/does not exist/);
  });
  it("预算在数据库原子检查，立即重试被限流", async () => {
    await db.exec("reset role");
    await db.query("delete from private.ai_usage where user_id=$1",[A]);
    await user(A);
    await db.query("select public.charge_ai()");
    await expect(db.query("select public.charge_ai()")).rejects.toThrow(
      "RATE_LIMITED",
    );
  });
  it("删除私人数据取消未完成授权且不删除对方笔记", async () => {
    const nid = await start();
    await approve(nid, A);
    await approve(nid, B);
    await user(B);
    await db.query(
      "insert into public.private_notes(relationship_id,content) values($1,$2)",
      [rid, "B retained"],
    );
    await user(A);
    await db.query("select public.erase_private_data()");
    expect(
      (await db.query("select * from public.agent_messages")).rows,
    ).toHaveLength(0);
    expect(
      (await db.query("select * from public.negotiation_contributions")).rows,
    ).toHaveLength(0);
    await expect(
      generation(A, nid, "claim", crypto.randomUUID()),
    ).rejects.toThrow("CONFLICT");
    await user(B);
    expect(
      (await db.query("select * from public.private_notes")).rows,
    ).toHaveLength(1);
  });
  it("退出关闭关系并剥离读取权限", async () => {
    await user(A);
    await db.query("select public.relationship_action($1,$2::jsonb)", [
      "leave",
      JSON.stringify({ relationshipId: rid }),
    ]);
    await user(B);
    expect(
      (
        await db.query(
          `select * from public.negotiations where relationship_id='${rid}'`,
        )
      ).rows,
    ).toHaveLength(0);
    expect(
      (
        await db.query(
          `select * from public.proposals where relationship_id='${rid}'`,
        )
      ).rows,
    ).toHaveLength(0);
    await expect(
      action(B, "start", {
        relationshipId: rid,
        topic: "again",
        requestId: crypto.randomUUID(),
      }),
    ).rejects.toThrow("FORBIDDEN");
  });
});
