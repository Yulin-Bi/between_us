import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { beforeAll, afterAll, describe, it, expect } from "vitest";
const A = "30000000-0000-0000-0000-000000000001",
  B = "30000000-0000-0000-0000-000000000002",
  C = "30000000-0000-0000-0000-000000000003";
let db: PGlite;
let rid: string;
let solo: string;
async function user(uid: string) {
  await db.exec(
    `reset role;set role authenticated;select set_config('request.jwt.claim.sub','${uid}',false);`,
  );
}
async function action(uid: string, action: string, payload: object) {
  await user(uid);
  return (
    await db.query<{ r: { id: string } }>(
      "select public.wish_card_action($1,$2::jsonb) r",
      [action, JSON.stringify(payload)],
    )
  ).rows[0].r;
}
async function send() {
  const id = crypto.randomUUID();
  await action(A, "send", {
    relationshipId: rid,
    requestId: id,
    content: "一起散步吧",
    confirm: true,
  });
  return id;
}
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
      `select public.relationship_action('create','{"name":"cards","type":"friend"}') r`,
    )
  ).rows[0].r.id;
  solo = (
    await db.query<{ r: { id: string } }>(
      `select public.relationship_action('create','{"name":"solo","type":"roommate"}') r`,
    )
  ).rows[0].r.id;
  await db.exec(
    `reset role;insert into public.relationship_members values('${rid}','${B}',now())`,
  );
}, 30000);
afterAll(async () => {
  await db?.close();
});
describe("v2.1 意愿卡主动分享与轻约定", () => {
  it("message withdrawal atomically removes both sides, replies and source context, while invitations retain their lifecycle", async () => {
    const id = crypto.randomUUID();
    await action(A, "send", { relationshipId: rid, requestId: id, content: "synthetic mistaken note", confirm: true, kind: "message" });
    await expect(action(A, "delete", { cardId: id })).rejects.toThrow("CONFLICT");
    await action(B, "respond", { cardId: id, content: "synthetic reply" });
    await expect(action(B, "withdraw", { cardId: id })).rejects.toThrow("FORBIDDEN");
    await expect(action(C, "withdraw", { cardId: id })).rejects.toThrow("FORBIDDEN");
    await action(A, "withdraw", { cardId: id });
    await action(A, "withdraw", { cardId: id });
    await user(B);
    expect((await db.query("select id from public.relationship_wish_cards where id=$1", [id])).rows).toHaveLength(0);
    expect((await db.query("select id from public.relationship_wish_cards where id=$1", [id])).rows).toHaveLength(0);
    expect((await db.query("select id from public.wish_card_replies where card_id=$1", [id])).rows).toHaveLength(0);
    await db.exec("reset role");
    expect((await db.query<{ deleted: boolean }>("select deleted from private.source_revisions where source_table='relationship_wish_cards' and source_id=$1", [id])).rows[0].deleted).toBe(true);
    const invitation = await send();
    await action(A, "withdraw", { cardId: invitation });
    await expect(action(A, "delete", { cardId: invitation })).rejects.toThrow("FORBIDDEN");
  });
  it("未确认、无对方、第三人都不能发送", async () => {
    await expect(
      action(A, "send", {
        relationshipId: rid,
        requestId: crypto.randomUUID(),
        content: "未确认",
      }),
    ).rejects.toThrow("FORBIDDEN");
    await expect(
      action(A, "send", {
        relationshipId: solo,
        requestId: crypto.randomUUID(),
        content: "未加入",
        confirm: true,
      }),
    ).rejects.toThrow("PEER_REQUIRED");
    await expect(
      action(C, "send", {
        relationshipId: rid,
        requestId: crypto.randomUUID(),
        content: "attack",
        confirm: true,
      }),
    ).rejects.toThrow("FORBIDDEN");
  });
  it("发送幂等且重试不能换内容，接收者可见 C 不可见", async () => {
    const id = await send();
    await action(A, "send", {
      relationshipId: rid,
      requestId: id,
      content: "一起散步吧",
      confirm: true,
    });
    await expect(
      action(A, "send", {
        relationshipId: rid,
        requestId: id,
        content: "悄悄更改",
        confirm: true,
      }),
    ).rejects.toThrow("CONFLICT");
    await user(B);
    expect(
      (
        await db.query(
          "select * from public.relationship_wish_cards where id=$1",
          [id],
        )
      ).rows,
    ).toHaveLength(1);
    await user(C);
    expect(
      (await db.query("select * from public.relationship_wish_cards")).rows,
    ).toHaveLength(0);
  });
  it("发送者不能替对方接受，同一张卡只建立一次约定", async () => {
    const id = await send();
    await expect(
      action(A, "reply", { cardId: id, decision: "accepted" }),
    ).rejects.toThrow("FORBIDDEN");
    await expect(
      action(C, "reply", { cardId: id, decision: "accepted" }),
    ).rejects.toThrow("FORBIDDEN");
    await action(B, "reply", { cardId: id, decision: "accepted" });
    await action(B, "reply", { cardId: id, decision: "accepted" });
    await user(A);
    expect(
      (
        await db.query(
          "select * from public.lightweight_agreements where card_id=$1",
          [id],
        )
      ).rows,
    ).toHaveLength(1);
    await user(C);
    expect(
      (await db.query("select * from public.lightweight_agreements")).rows,
    ).toHaveLength(0);
  });
  it("拒绝或改安排不创建约定；撤回后迟到接受拒绝", async () => {
    for (const decision of ["revise", "declined"]) {
      const id = await send();
      await action(B, "reply", { cardId: id, decision });
      expect(
        (
          await db.query(
            "select * from public.lightweight_agreements where card_id=$1",
            [id],
          )
        ).rows,
      ).toHaveLength(0);
      await expect(
        action(B, "reply", { cardId: id, decision: "accepted" }),
      ).rejects.toThrow("CONFLICT");
    }
    const id = await send();
    await action(A, "withdraw", { cardId: id });
    await expect(
      action(B, "reply", { cardId: id, decision: "accepted" }),
    ).rejects.toThrow("CONFLICT");
  });
  it("只能修改自己的完成标记，客户端不能直接改共享数据", async () => {
    const id = await send();
    await action(B, "reply", { cardId: id, decision: "accepted" });
    await action(A, "complete", { cardId: id, done: true });
    expect(
      (
        await db.query(
          "select sender_done,recipient_done from public.lightweight_agreements where card_id=$1",
          [id],
        )
      ).rows,
    ).toEqual([{ sender_done: true, recipient_done: false }]);
    for (const table of ["relationship_wish_cards", "lightweight_agreements"]) {
      await expect(db.query(`delete from public.${table}`)).rejects.toThrow(
        "permission denied",
      );
      await expect(
        db.query(`insert into public.${table} default values`),
      ).rejects.toThrow("permission denied");
    }
    await action(B, "complete", { cardId: id, done: true });
    await action(A, "complete", { cardId: id, done: false });
    expect(
      (
        await db.query(
          "select sender_done,recipient_done from public.lightweight_agreements where card_id=$1",
          [id],
        )
      ).rows,
    ).toEqual([{ sender_done: false, recipient_done: true }]);
  });
});
