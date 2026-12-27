import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BOTTLE_MOODS } from "../features/plaza/data";

const A = "10000000-0000-0000-0000-000000000011";
const B = "10000000-0000-0000-0000-000000000012";
const C = "10000000-0000-0000-0000-000000000013";
const D = "10000000-0000-0000-0000-000000000014";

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

type HistoryRow = {
  id: string;
  cursorAt: string;
  status?: string;
  echoReply?: { unread: boolean; seal: string; body: string };
};
const history = async (user: string, kind: "picked" | "thrown", cursor?: HistoryRow) =>
  (await asUser<{ r: HistoryRow[] }>(user, "select public.drift_list_history($1,$2,$3) as r",
    [kind, cursor?.cursorAt ?? null, cursor?.id ?? null])).rows[0].r;
const sea = async (user: string) => (await asUser<{ r: {
  unreadEchoCount: number; latestEcho: { id: string; body: string } | null;
} }>(user, "select public.drift_get_state() as r")).rows[0].r;

beforeAll(async () => {
  db = new PGlite();
  await db.exec(
    `create role anon;create role authenticated;create role service_role bypassrls;create schema auth;create table auth.users(id uuid primary key,raw_user_meta_data jsonb default '{}'::jsonb);create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;grant usage on schema auth to authenticated;grant execute on function auth.uid() to authenticated;insert into auth.users(id) values('${A}'),('${B}'),('${C}'),('${D}');`,
  );
  for (const file of readdirSync("supabase/migrations").sort()) {
    await db.exec(readFileSync("supabase/migrations/" + file, "utf8"));
  }
  await db.exec("reset role");
  await db.query(
    `insert into public.profiles(id, display_name, avatar) values ($1,'阿白',2),($2,'小夏',5),($3,'小鹿',3),($4,'小星',4) on conflict(id) do update set display_name = excluded.display_name, avatar = excluded.avatar`,
    [A, B, C, D],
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
    expect(created).toMatchObject({ cursorAt: expect.any(String), commentCount: 0, score: 0 });
    expect(created).not.toHaveProperty("comments");
    expect(created.authorId).toBe("me");
    expect(created.authorName).toBe("匿名旅人");

    // B sees anonymous post with authorId === "anon", never A's UUID or name
    const feedForB = (
      await asUser<{ r: Array<{ id: string; authorId: string; authorName: string; authorAvatar: number }> }>(
        B,
        "select public.plaza_feed(false,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    const item = feedForB.find((p) => p.id === created.id)!;
    expect(item).toMatchObject({ cursorAt: expect.any(String), commentCount: 0, score: 0 });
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
    const feed = () => asUser<{ r: unknown[] }>(
      B, "select public.plaza_feed(false,'hot',null,null,null) r");
    const comments = () => asUser<{ r: unknown[] }>(
      B, "select public.plaza_comment_page($1,null,null) r", [created.id]);
    const entry = (await feed()).rows[0].r[0];
    expect(entry).toMatchObject({ authorId: "anon", likes: 1, commentCount: 1, score: 5 });
    expect(entry).not.toHaveProperty("comments");
    expect((await comments()).rows[0].r).toHaveLength(1);
    await asUser(B, "select public.plaza_hide_post($1)", [created.id]);
    await expect(comments()).rejects.toThrow("POST_NOT_FOUND");
    expect((await feed()).rows[0].r).toEqual([]);

    // A can still view own post & delete it
    const myPosts = (
      await asUser<{ r: Array<{ id: string; commentCount: number }> }>(
        A,
        "select public.plaza_feed(true,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    expect(myPosts.some((p) => p.id === created.id && p.commentCount === 1)).toBe(true);
    await asUser(A, "select public.plaza_delete_post($1)", [created.id]);
  });

  it("扔瓶和捞瓶以实际写入时刻计时，避免等待跨日时沿用旧事务日期", async () => {
    await db.exec("reset role; begin");
    try {
      await new Promise((resolve) => setTimeout(resolve, 15));
      await db.exec("create temporary table started as select clock_timestamp() as mark");
      await asUser(A, "select public.drift_throw_bottle('肯定','时间测试')");
      await asUser(B, "select public.drift_pick_bottle()");
      await db.exec("reset role");
      expect((await db.query(`select created_at >= mark as thrown, picked_at >= mark as picked,
        deadline_at = picked_at + interval '24 hours' as full_window
        from public.drift_bottles cross join started where body='时间测试'`)).rows)
        .toEqual([{ thrown: true, picked: true, full_window: true }]);
    } finally {
      await db.exec("rollback");
    }
  });
  it("漂流瓶：扔瓶、每日限捞 1 次、5 分钟放回退额度、回应回音与逾期 3 天冷静期", async () => {
    // A throws a bottle
    const thrown = (
      await asUser<{ r: { id: string; mood: string } }>(
        A,
        "select public.drift_throw_bottle($1, $2) as r",
        ["疲倦", "连续加班三天，想早点睡"],
      )
    ).rows[0].r;
    expect(thrown.mood).toBe("疲倦");

    // A cannot pick own bottle -> SEA_EMPTY
    await expect(
      asUser(A, "select public.drift_pick_bottle()"),
    ).rejects.toThrow("SEA_EMPTY");

    // B picks A's bottle
    const picked = (
      await asUser<{ r: { id: string; status: string; pickId: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(picked.id).toBe(thrown.id);
    expect(picked.status).toBe("pending");

    // B releases within 5 minutes -> returns to sea & refunds daily pick quota
    await asUser(B, "select public.drift_release_bottle($1, $2)", [picked.id, picked.pickId]);

    // B picks again on the same day (refund worked!) and replies
    const picked2 = (
      await asUser<{ r: { id: string; pickId: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(picked2.id).toBe(thrown.id);

    expect(picked2.pickId).not.toBe(picked.pickId);
    const current = (await asUser<{ r: { activeBottle: { pickId: string } } }>(
      B, "select public.drift_get_state() as r",
    )).rows[0].r;
    expect(current.activeBottle.pickId).toBe(picked2.pickId);
    // Delayed actions from before the release must fail, even if the user
    // recovered the exact same bottle before the original request arrived.
    for (const rpc of ["drift_release_bottle($1,$2)", "drift_report_bottle($1,$2)", "drift_reply_bottle($1,$2,'旧草稿')"]) {
      await expect(asUser(B, "select public." + rpc, [picked.id, picked.pickId]))
        .rejects.toThrow("BOTTLE_NOT_PENDING");
    }
    await expect(asUser(A, "select public.drift_reply_bottle($1,$2,'跨账号')",
      [picked2.id, picked2.pickId])).rejects.toThrow("BOTTLE_NOT_PENDING");
    await asUser(B, "select public.drift_reply_bottle($1, $2, $3, $4)", [
      picked2.id,
      picked2.pickId,
      "辛苦啦，今晚早点休息",
      "抱抱你",
    ]);

    // A sees unread echo reply & marks it read
    expect(await sea(A)).toMatchObject({ unreadEchoCount: 1, latestEcho: { id: thrown.id } });
    expect((await history(A, "thrown"))[0].echoReply).toMatchObject({ unread: true, seal: "抱抱你" });
    await asUser(A, "select public.drift_mark_echo_read($1)", [[thrown.id]]);
    expect((await sea(A)).unreadEchoCount).toBe(0);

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
      await asUser<{ r: { activeBottle: unknown; cooldownUntil: number | null } }>(
        B,
        "select public.drift_get_state() as r",
      )
    ).rows[0].r;
    expect(stateB.activeBottle).toBeNull();
    expect(stateB.cooldownUntil).toBeGreaterThan(Date.now());
    expect((await history(B, "picked")).some((b) => b.id === picked3.id && b.status === "expired")).toBe(true);

    // During cooldown B cannot throw or pick
    await expect(
      asUser(B, "select public.drift_throw_bottle($1, $2)", ["哭泣", "冷静期内扔瓶"]),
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
      await asUser<{ r: { id: string; pickId: string } }>(
        B,
        "select public.drift_pick_bottle() as r",
      )
    ).rows[0].r;
    expect(pickedBad.id).toBe(bad.id);

    await asUser(B, "select public.drift_report_bottle($1, $2)", [pickedBad.id, pickedBad.pickId]);
    const stateAfterReport = (
      await asUser<{ r: { activeBottle: unknown; cooldownUntil: number | null } }>(
        B,
        "select public.drift_get_state() as r",
      )
    ).rows[0].r;
    expect(stateAfterReport.activeBottle).toBeNull();
    expect(stateAfterReport.cooldownUntil).toBeNull();
  });

  it("广场分页上限严格为 20 条，支持最新/最热排序与回声海历史分页", async () => {
    await db.exec("reset role");
    const createdIds: string[] = [];
    for (let i = 1; i <= 25; i++) {
      const row = (
        await db.query<{ id: string }>(
          `insert into public.plaza_posts (author_id, body, anonymous, created_at)
           values ($1, $2, false, now() - (($3::int) * interval '1 minute'))
           returning id`,
          [i % 2 === 0 ? B : A, `广场分页测试第 ${i} 条`, 30 - i],
        )
      ).rows[0];
      createdIds.push(row.id);
    }

    // Make post #3 the hottest (1 like by A + 1 like by B + 1 comment = 2*2 + 3 = 7)
    const hotTargetId = createdIds[2];
    await asUser(A, "select public.plaza_toggle_like($1)", [hotTargetId]);
    await asUser(B, "select public.plaza_toggle_like($1)", [hotTargetId]);
    await asUser(B, "select public.plaza_add_comment($1, $2, false)", [
      hotTargetId,
      "热度加权测试评论",
    ]);

    const latest = async (before: string | null = null, id: string | null = null) =>
      (await asUser<{ r: Array<{ id: string; cursorAt: string }> }>(
        A, "select public.plaza_feed(false,'latest',$1,$2,null) as r", [before, id],
      )).rows[0].r;
    const page1 = await latest();
    expect(page1).toHaveLength(20);
    const page2 = await latest(page1[19].cursorAt, page1[19].id);
    expect(page2).toHaveLength(5);
    const p1Ids = new Set(page1.map((x) => x.id));
    expect(page2.every((x) => !p1Ids.has(x.id))).toBe(true);

    // Hot sort brings hotTargetId straight to position 0
    const hotFeed = (
      await asUser<{ r: Array<{ id: string; likes: number; commentCount: number }> }>(
        A,
        "select public.plaza_feed(false,'hot',null,null,null) as r",
      )
    ).rows[0].r;
    expect(hotFeed).toHaveLength(20);
    expect(hotFeed[0].id).toBe(hotTargetId);
    expect(hotFeed[0].likes).toBe(2);
    expect(hotFeed[0].commentCount).toBe(1);

    // Mine filter runs server-side (A posted 13 odd-numbered posts)
    const mine = (
      await asUser<{ r: Array<{ id: string; authorId: string }> }>(
        A,
        "select public.plaza_feed(true,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    expect(mine).toHaveLength(13);
    expect(mine.every((x) => x.authorId === "me")).toBe(true);

    // History is separate from the summary, with one extra row as the lookahead.
    await db.exec("reset role");
    for (let i = 1; i <= 21; i++) {
      await db.query(
        `insert into public.drift_bottles (sender_id, sender_alias, mood, body, status, created_at)
         values ($1, '匿名旅人', '平静', $2, 'floating', now() - (($3::int) * interval '1 minute'))`,
        [A, `分页漂流瓶 ${i}`, 30 - i],
      );
    }
    const state = await sea(A);
    for (const field of ["thrownBottles", "pickedHistory", "poolCount"]) {
      expect(state).not.toHaveProperty(field);
    }
    const first = await history(A, "thrown");
    expect(first).toHaveLength(21);
    const second = await history(A, "thrown", first[19]);
    expect(second[0].id).toBe(first[20].id);
    expect(second.every((row) => first.slice(0, 20).every((item) => item.id !== row.id))).toBe(true);
  });

  it("风控：发帖/评论/扔瓶限流、评论删除、未读互动摘要与 3 人举报自动折叠", async () => {
    // 1. Forbidden direct access to moderation/state tables
    await expect(asUser(C, "select * from public.plaza_reports")).rejects.toThrow();
    await expect(asUser(C, "select * from public.plaza_user_state")).rejects.toThrow();

    // 2. Post length alignment (max 500) & rate limit (2 posts / 60s)
    await expect(
      asUser(C, "select public.plaza_create_post($1, false)", ["字".repeat(501)]),
    ).rejects.toThrow("INVALID_POST_BODY");

    const p1 = (
      await asUser<{ r: { id: string } }>(
        C,
        "select public.plaza_create_post($1, false) as r",
        ["风控测试帖 1"],
      )
    ).rows[0].r;
    await asUser(C, "select public.plaza_create_post($1, false)", ["风控测试帖 2"]);
    await expect(
      asUser(C, "select public.plaza_create_post($1, false)", ["风控测试帖 3"]),
    ).rejects.toThrow("RATE_LIMITED_POST");

    // 3. Comment delete (only own) & comment rate limit (5 / 60s) & length (240)
    await expect(
      asUser(D, "select public.plaza_add_comment($1, $2, false)", [
        p1.id,
        "评".repeat(241),
      ]),
    ).rejects.toThrow("INVALID_COMMENT_BODY");

    const c1 = (
      await asUser<{ r: { id: string } }>(
        D,
        "select public.plaza_add_comment($1, $2, false) as r",
        [p1.id, "评论 1"],
      )
    ).rows[0].r;
    // C cannot delete D's comment
    await expect(
      asUser(C, "select public.plaza_delete_comment($1)", [c1.id]),
    ).rejects.toThrow("FORBIDDEN");

    // D creates 4 more comments (total 5 in 60s) -> 6th fails
    for (let i = 2; i <= 5; i++) {
      await asUser(D, "select public.plaza_add_comment($1, $2, false)", [
        p1.id,
        `评论 ${i}`,
      ]);
    }
    await expect(
      asUser(D, "select public.plaza_add_comment($1, $2, false)", [p1.id, "评论 6"]),
    ).rejects.toThrow("RATE_LIMITED_COMMENT");

    // D deletes own comment c1
    await asUser(D, "select public.plaza_delete_comment($1)", [c1.id]);

    // 4. Activity summary for C (D commented 4 remaining + B likes)
    await asUser(B, "select public.plaza_toggle_like($1)", [p1.id]);
    const actBefore = (
      await asUser<{
        r: { unreadComments: number; unreadLikes: number; totalUnread: number; latestPostId: string | null };
      }>(C, "select public.plaza_get_activity_summary() as r")
    ).rows[0].r;
    expect(actBefore.unreadComments).toBe(4);
    expect(actBefore.unreadLikes).toBe(1);
    expect(actBefore.totalUnread).toBe(5);
    expect(actBefore.latestPostId).toBe(p1.id);

    const opened = (await asUser<{ r: { likeIds: string[]; post: { id: string } } }>(
      C, "select public.plaza_activity_post($1) as r", [p1.id],
    )).rows[0].r;
    expect(opened.post.id).toBe(p1.id);
    const comments = (await asUser<{ r: { id: string }[] }>(
      C, "select public.plaza_comment_page($1,null,null) as r", [p1.id],
    )).rows[0].r;
    await asUser(C, "select public.plaza_mark_activity_read($1,$2,$3)",
      [p1.id, comments.map((c) => c.id), opened.likeIds]);
    const actAfter = (
      await asUser<{ r: { totalUnread: number } }>(
        C,
        "select public.plaza_get_activity_summary() as r",
      )
    ).rows[0].r;
    expect(actAfter.totalUnread).toBe(0);

    // 5. Report post: 1st & 2nd report hide for reporter only; 3rd distinct reporter auto-hides globally
    const r1 = (
      await asUser<{ r: { reported: boolean; autoHidden: boolean } }>(
        A,
        "select public.plaza_report_post($1, 'spam') as r",
        [p1.id],
      )
    ).rows[0].r;
    expect(r1).toEqual({ reported: true, autoHidden: false });
    await asUser(A, "select public.plaza_report_post($1)", [p1.id]);
    await expect(asUser(A, "select public.plaza_toggle_like($1)", [p1.id])).rejects.toThrow("POST_NOT_FOUND");
    // A no longer sees p1, but D still does
    const feedA = (
      await asUser<{ r: Array<{ id: string }> }>(
        A,
        "select public.plaza_feed(false,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    expect(feedA.some((p) => p.id === p1.id)).toBe(false);
    const feedD1 = (
      await asUser<{ r: Array<{ id: string }> }>(
        D,
        "select public.plaza_feed(false,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    expect(feedD1.some((p) => p.id === p1.id)).toBe(true);

    const r2 = (
      await asUser<{ r: { reported: boolean; autoHidden: boolean } }>(
        B,
        "select public.plaza_report_post($1, 'inappropriate') as r",
        [p1.id],
      )
    ).rows[0].r;
    expect(r2).toEqual({ reported: true, autoHidden: false });

    const r3 = (
      await asUser<{ r: { reported: boolean; autoHidden: boolean } }>(
        D,
        "select public.plaza_report_post($1, 'abuse') as r",
        [p1.id],
      )
    ).rows[0].r;
    expect(r3).toEqual({ reported: true, autoHidden: true });
    await expect(asUser(C, "select public.plaza_toggle_like($1)", [p1.id])).rejects.toThrow("POST_NOT_FOUND");

    await db.exec("reset role");
    const reportCnt = (
      await db.query<{ cnt: string }>(
        "select count(*)::text as cnt from public.plaza_reports where post_id = $1",
        [p1.id],
      )
    ).rows[0].cnt;
    expect(reportCnt).toBe("3");

    // Even C's feed / public feed hides globally moderated post
    const feedPublicAfter = (
      await asUser<{ r: Array<{ id: string }> }>(
        C,
        "select public.plaza_feed(false,'latest',null,null,null) as r",
      )
    ).rows[0].r;
    expect(feedPublicAfter.some((p) => p.id === p1.id)).toBe(false);
    await expect(asUser(C, "select public.plaza_activity_post($1)", [p1.id]))
      .rejects.toThrow("POST_NOT_FOUND");

    // 6. Drift bottle daily throw limit (5 / Shanghai day)
    for (let i = 1; i <= 5; i++) {
      await asUser(C, "select public.drift_throw_bottle($1, $2)", [
        "平静",
        `当日第 ${i} 只瓶子`,
      ]);
    }
    await expect(
      asUser(C, "select public.drift_throw_bottle($1, $2)", ["平静", "第 6 只超限"]),
    ).rejects.toThrow("DAILY_THROW_LIMIT");
  });

  it("互动按本人可见帖子和事件 ID 确认，不清掉别的帖子或后到的评论", async () => {
    await db.exec("reset role");
    const ids = (await db.query<{ id: string }>(
      "insert into public.plaza_posts(author_id,body,anonymous) values ($1,'较早的帖子',true), ($1,'另一条帖子',true) returning id",
      [C],
    )).rows;
    const [one, two] = ids.map(({ id }) => id);
    await asUser(A, "select public.plaza_toggle_like($1)", [one]);
    await asUser(B, "select public.plaza_toggle_like($1)", [two]);
    const summary = async () => (await asUser<{ r: { totalUnread: number; latestPostId: string } }>(
      C, "select public.plaza_get_activity_summary() as r",
    )).rows[0].r;
    expect((await summary()).totalUnread).toBe(2);
    await expect(asUser(A, "select public.plaza_activity_post($1)", [one]))
      .rejects.toThrow("POST_NOT_FOUND");
    const opened = (await asUser<{ r: { likeIds: string[]; post: { id: string } } }>(
      C, "select public.plaza_activity_post($1) as r", [one],
    )).rows[0].r;
    expect(opened.post).toMatchObject({ id: one, authorId: "me", authorAvatar: -1, likes: 1 });
    expect((await summary()).totalUnread).toBe(2);
    const ack = (uid: string, id: string) =>
      asUser(uid, "select public.plaza_mark_activity_read($1,$2,$3)", [id, [], opened.likeIds]);
    await expect(ack(A, one)).rejects.toThrow("POST_NOT_FOUND");
    await ack(C, one);
    expect(await summary()).toMatchObject({ totalUnread: 1, latestPostId: two });
    await asUser(B, "select public.plaza_add_comment($1,'新到的评论',false)", [one]);
    await ack(C, one);
    expect(await summary()).toMatchObject({ totalUnread: 2, latestPostId: one });
    // Re-like by the same user is a different event, even if both writes
    // committed before the stale page tried to acknowledge the first one.
    for (const expected of [0, 1]) {
      const result = (await asUser<{ r: { likes: number } }>(
        A, "select public.plaza_toggle_like($1) as r", [one],
      )).rows[0].r;
      expect(result.likes).toBe(expected);
    }
    await ack(C, one);
    expect((await summary()).totalUnread).toBe(3);
    await asUser(C, "select public.plaza_delete_post($1)", [one]);
    await expect(ack(C, one)).rejects.toThrow("POST_NOT_FOUND");
    await expect(asUser(C, "select public.plaza_activity_post($1)", [one]))
      .rejects.toThrow("POST_NOT_FOUND");
  });

  it("只确认实际返回的评论，保留未加载和时间戳早于打开时刻的迟交评论", async () => {
    await db.exec("reset role");
    const id = (await db.query<{ id: string }>(
      "insert into public.plaza_posts(author_id,body) values ($1,'分批已读') returning id", [D],
    )).rows[0].id;
    await db.query("insert into public.plaza_comments(post_id,author_id,body) select $1,$2,'合成' from generate_series(1,21)", [id, B]);
    const first = (await asUser<{ r: { id: string }[] }>(D,
      "select public.plaza_comment_page($1,null,null) as r", [id])).rows[0].r;
    expect(first).toHaveLength(20);
    await db.exec("reset role");
    await db.query("insert into public.plaza_comments(post_id,author_id,body,created_at) values($1,$2,'迟交',now()-interval '1 hour')", [id, B]);
    await asUser(D, "select public.plaza_mark_activity_read($1,$2,$3)", [id, first.map((row) => row.id), []]);
    expect((await asUser<{ r: { unreadComments: number } }>(D,
      "select public.plaza_get_activity_summary() as r")).rows[0].r.unreadComments).toBe(2);
  });

  it("迟到回信排在新投瓶前，只确认可见回信，空集和其他账号不会改变未读", async () => {
    await db.exec("reset role");
    await db.query(`insert into public.drift_bottles(sender_id,sender_alias,mood,body,status,created_at,replied_at,reply_body)
      select $1,'旅人','平静','合成','replied',now()-n*interval '1 day',now()-(21-n)*interval '1 minute','回音'||n
      from generate_series(1,21) n`,[D]);
    const first = await history(D, "thrown");
    expect(await sea(D)).toMatchObject({ unreadEchoCount: 21, latestEcho: { id: first[0].id, body: "回音21" } });
    await asUser(D, "select public.drift_mark_echo_read(null)");
    await asUser(A, "select public.drift_mark_echo_read($1)", [first.map((row) => row.id)]);
    expect((await sea(D)).unreadEchoCount).toBe(21);
    await asUser(D, "select public.drift_mark_echo_read($1)", [first.slice(0,20).map((row) => row.id)]);
    expect(await sea(D)).toMatchObject({ unreadEchoCount: 1, latestEcho: { id: first[20].id } });
  });

  it("点赞计数随取消和用户删除减少，已读操作不会重复增减计数", async () => {
    await db.exec("reset role");
    const liker = (await db.query<{ id: string }>(
      "insert into auth.users(id) values(gen_random_uuid()) returning id",
    )).rows[0].id;
    const post = (await db.query<{ id: string }>(
      "insert into public.plaza_posts(author_id,body) values($1,'计数核对') returning id", [A],
    )).rows[0].id;
    const likes = async (user: string) => (await asUser<{ r: { likes: number } }>(
      user, "select public.plaza_toggle_like($1) as r", [post],
    )).rows[0].r.likes;
    expect(await likes(liker)).toBe(1);
    expect(await likes(B)).toBe(2);
    expect(await likes(B)).toBe(1);
    const activity = async () => (await asUser<{ r: { post: { likes: number }; likeIds: string[] } }>(
      A, "select public.plaza_activity_post($1) as r", [post],
    )).rows[0].r;
    const snapshot = await activity();
    expect(snapshot.likeIds).toHaveLength(1);
    await asUser(A,"select public.plaza_mark_activity_read($1,$2,$3)",[post, [], snapshot.likeIds]);
    expect((await activity()).post.likes).toBe(1);
    await db.exec("reset role");
    await db.query("delete from auth.users where id=$1", [liker]);
    expect((await activity()).post.likes).toBe(0);
  });

  it("仅支持 15 种全新蜡笔心情贴图，不再接收旧心情值", async () => {
    expect(BOTTLE_MOODS).toHaveLength(15);

    await db.exec("reset role; begin");
    try {
      const tester = (await db.query<{ id: string }>(
        "insert into auth.users(id) values(gen_random_uuid()) returning id",
      )).rows[0].id;
      const thrown = (
        await asUser<{ r: { mood: string } }>(
          tester,
          "select public.drift_throw_bottle($1, $2) as r",
          ["CPU烧了", "写完最后一行代码"],
        )
      ).rows[0].r;
      expect(thrown.mood).toBe("CPU烧了");

      await db.exec("reset role");
      for (const mood of BOTTLE_MOODS) {
        await db.query(
          "insert into public.drift_bottles(sender_id,sender_alias,mood,body,status) values($1,'测试旅人',$2,'新表情验收','floating')",
          [tester, mood],
        );
      }
      await expect(
        db.query(
          "insert into public.drift_bottles(sender_id,sender_alias,mood,body,status) values($1,'测试旅人','开心','旧表情应被拒绝','floating')",
          [tester],
        ),
      ).rejects.toThrow();
    } finally {
      await db.exec("rollback; reset role");
    }
  });
});
