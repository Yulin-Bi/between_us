import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const A = "10000000-0000-0000-0000-000000000011";
const B = "10000000-0000-0000-0000-000000000012";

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
  await db.exec("reset role");
  await db.query(
    `insert into public.profiles(id, display_name, avatar) values ($1,'阿白',2),($2,'小夏',5) on conflict(id) do update set display_name = excluded.display_name, avatar = excluded.avatar`,
    [A, B],
  );
}, 30000);

afterAll(async () => {
  await db?.close();
});

describe("广场发言与回声海漂流瓶（PostgreSQL RLS + RPC）", () => {
  it("禁止客户端直接读取底层表，匿名发言不泄露作者身份", async () => {
    await expect(asUser(A, "select * from public.plaza_posts")).rejects.toThrow();
    await expect(asUser(A, "select * from public.drift_bottles")).rejects.toThrow();

    const created = (
      await asUser<{ r: { id: string; authorId: string; authorName: string } }>(
        A,
        "select public.plaza_create_post($1, true) as r",
        ["今晚风好舒服"],
      )
    ).rows[0].r;
    expect(created.authorId).toBe("me");
    expect(created.authorName).toBe("匿名旅人");

    // B sees anonymous post with authorId === "anon", never A's UUID or name
    const feedForB = (
      await asUser<{ r: Array<{ id: string; authorId: string; authorName: string; authorAvatar: number }> }>(
        B,
        "select public.plaza_list_posts(20, false) as r",
      )
    ).rows[0].r;
    const item = feedForB.find((p) => p.id === created.id)!;
    expect(item.authorId).toBe("anon");
    expect(item.authorName).toBe("匿名旅人");
    expect(item.authorAvatar).toBe(-1);

    // B cannot delete A's post, can like & comment & hide
    await expect(
      asUser(B, "select public.plaza_delete_post($1)", [created.id]),
    ).rejects.toThrow("FORBIDDEN");

    const liked = (
      await asUser<{ r: { likedByMe: boolean; likes: number } }>(
        B,
        "select public.plaza_toggle_like($1) as r",
        [created.id],
      )
    ).rows[0].r;
    expect(liked).toEqual({ likedByMe: true, likes: 1 });

    await asUser(B, "select public.plaza_add_comment($1, $2, false)", [
      created.id,
      "我也在吹晚风",
    ]);
    await asUser(B, "select public.plaza_hide_post($1)", [created.id]);

    const feedAfterHide = (
      await asUser<{ r: Array<{ id: string }> }>(
        B,
        "select public.plaza_list_posts(20, false) as r",
      )
    ).rows[0].r;
    expect(feedAfterHide.some((p) => p.id === created.id)).toBe(false);

    // A can still view own post & delete it
    const myPosts = (
      await asUser<{ r: Array<{ id: string; comments: unknown[] }> }>(
        A,
        "select public.plaza_list_posts(20, true) as r",
      )
    ).rows[0].r;
    expect(myPosts.some((p) => p.id === created.id && p.comments.length === 1)).toBe(true);
    await asUser(A, "select public.plaza_delete_post($1)", [created.id]);
  });

  it("漂流瓶：扔瓶、每日限捞 1 次、5 分钟放回退额度、回应回音与逾期 3 天冷静期", async () => {
    // A throws a bottle
    const thrown = (
      await asUser<{ r: { id: string; mood: string } }>(
        A,
        "select public.drift_throw_bottle($1, $2) as r",
        ["有点累", "连续加班三天，想早点睡"],
      )
    ).rows[0].r;
    expect(thrown.mood).toBe("有点累");

    // A cannot pick own bottle -> SEA_EMPTY
    await expect(
      asUser(A, "select public.drift_pick_bottle()"),
    ).rejects.toThrow("SEA_EMPTY");

    // B picks A's bottle
    const picked = (
      await asUser<{ r: { id: string; status: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(picked.id).toBe(thrown.id);
    expect(picked.status).toBe("pending");

    // B releases within 5 minutes -> returns to sea & refunds daily pick quota
    await asUser(B, "select public.drift_release_bottle($1)", [picked.id]);

    // B picks again on the same day (refund worked!) and replies
    const picked2 = (
      await asUser<{ r: { id: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(picked2.id).toBe(thrown.id);

    await asUser(B, "select public.drift_reply_bottle($1, $2, $3)", [
      picked2.id,
      "辛苦啦，今晚早点休息",
      "抱抱你",
    ]);

    // A sees unread echo reply & marks it read
    const stateA = (
      await asUser<{ r: { thrownBottles: Array<{ id: string; echoReply?: { unread: boolean; seal: string; body: string } }> } }>(
        A,
        "select public.drift_get_state() as r",
      )
    ).rows[0].r;
    expect(stateA.thrownBottles[0].echoReply?.unread).toBe(true);
    expect(stateA.thrownBottles[0].echoReply?.seal).toBe("抱抱你");
    await asUser(A, "select public.drift_mark_echo_read($1)", [thrown.id]);

    // B cannot pick a second bottle on the same day -> DAILY_PICK_LIMIT
    await asUser(A, "select public.drift_throw_bottle($1, $2)", [
      "平静",
      "第二只瓶子",
    ]);
    await expect(
      asUser(B, "select public.drift_pick_bottle()"),
    ).rejects.toThrow("DAILY_PICK_LIMIT");

    // Simulate B picking a bottle whose 24h deadline passed -> triggers 3-day cooldown
    await db.exec("reset role");
    await db.query(
      `update public.drift_user_state set last_pick_date = null where user_id = $1`,
      [B],
    );
    const picked3 = (
      await asUser<{ r: { id: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    await db.exec("reset role");
    await db.query(
      `update public.drift_bottles set deadline_at = now() - interval '1 hour' where id = $1`,
      [picked3.id],
    );

    const stateB = (
      await asUser<{ r: { activeBottle: unknown; cooldownUntil: number | null; pickedHistory: Array<{ id: string; status: string }> } }>(
        B,
        "select public.drift_get_state() as r",
      )
    ).rows[0].r;
    expect(stateB.activeBottle).toBeNull();
    expect(stateB.cooldownUntil).toBeGreaterThan(Date.now());
    expect(stateB.pickedHistory.some((b) => b.id === picked3.id && b.status === "expired")).toBe(true);

    // During cooldown B cannot throw or pick
    await expect(
      asUser(B, "select public.drift_throw_bottle($1, $2)", ["难过", "冷静期内扔瓶"]),
    ).rejects.toThrow("COOLDOWN_ACTIVE");

    // Lift B's cooldown and verify drift_report_bottle removes abusive bottle without penalty
    await db.exec("reset role");
    await db.query(
      `update public.drift_user_state set cooldown_until = null, last_pick_date = null where user_id = $1`,
      [B],
    );
    const bad = (
      await asUser<{ r: { id: string } }>(
        A,
        "select public.drift_throw_bottle($1, $2) as r",
        ["生气", "不当内容测试"],
      )
    ).rows[0].r;
    const pickedBad = (
      await asUser<{ r: { id: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(pickedBad.id).toBe(bad.id);

    await asUser(B, "select public.drift_report_bottle($1)", [pickedBad.id]);
    const stateAfterReport = (
      await asUser<{ r: { activeBottle: unknown; cooldownUntil: number | null } }>(
        B,
        "select public.drift_get_state() as r",
      )
    ).rows[0].r;
    expect(stateAfterReport.activeBottle).toBeNull();
    expect(stateAfterReport.cooldownUntil).toBeNull();
  });
});
