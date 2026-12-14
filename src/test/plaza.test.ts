import { PGlite } from "@electric-sql/pglite";
import { readFileSync, readdirSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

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

    // Echo Sea history pagination caps drift_get_state at 20 + drift_list_history fetches rest
    await db.exec("reset role");
    for (let i = 1; i <= 21; i++) {
      await db.query(
        `insert into public.drift_bottles (sender_id, sender_alias, mood, body, status, created_at)
         values ($1, '匿名旅人', '平静', $2, 'floating', now() - (($3::int) * interval '1 minute'))`,
        [A, `分页漂流瓶 ${i}`, 30 - i],
      );
    }
    const seaState = (
      await asUser<{
        r: { thrownBottles: Array<{ id: string }>; thrownHasMore: boolean };
      }>(A, "select public.drift_get_state() as r")
    ).rows[0].r;
    expect(seaState.thrownBottles).toHaveLength(20);
    expect(seaState.thrownHasMore).toBe(true);

    const seaPage2 = (
      await asUser<{ r: Array<{ id: string }> }>(
        A,
        "select public.drift_list_history('thrown', 20, 20) as r",
      )
    ).rows[0].r;
    expect(seaPage2.length).toBeGreaterThanOrEqual(3);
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

    const opened = (await asUser<{ r: { through: string; post: { id: string } } }>(
      C, "select public.plaza_activity_post($1) as r", [p1.id],
    )).rows[0].r;
    expect(opened.post.id).toBe(p1.id);
    await asUser(C, "select public.plaza_mark_activity_read($1, $2)", [p1.id, opened.through]);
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

  it("互动按本人可见帖子和打开时刻确认，不清掉别的帖子或后到的评论", async () => {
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
    const opened = (await asUser<{ r: { through: string; post: { id: string } } }>(
      C, "select public.plaza_activity_post($1) as r", [one],
    )).rows[0].r;
    expect(opened.post).toMatchObject({ id: one, authorId: "me", authorAvatar: -1, likes: 1 });
    expect((await summary()).totalUnread).toBe(2);
    const ack = (uid: string, id: string) =>
      asUser(uid, "select public.plaza_mark_activity_read($1, $2)", [id, opened.through]);
    await expect(ack(A, one)).rejects.toThrow("POST_NOT_FOUND");
    await ack(C, one);
    expect(await summary()).toMatchObject({ totalUnread: 1, latestPostId: two });
    await asUser(B, "select public.plaza_add_comment($1,'新到的评论',false)", [one]);
    await ack(C, one);
    expect(await summary()).toMatchObject({ totalUnread: 2, latestPostId: one });
    await asUser(C, "select public.plaza_delete_post($1)", [one]);
    await expect(ack(C, one)).rejects.toThrow("POST_NOT_FOUND");
    await expect(asUser(C, "select public.plaza_activity_post($1)", [one]))
      .rejects.toThrow("POST_NOT_FOUND");
  });
});
