import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

test("列表不拉评论，详情使用精确时间和 ID 读取上一页", async ({ page }) => {
  await fixture(page);
  const cursorAt = "2026-12-11T01:00:00.123456+00:00";
  const base = { authorId: "anon", authorName: "匿名旅人", authorAvatar: -1,
    anonymous: true, createdAt: Date.parse(cursorAt), cursorAt };
  const ids: (string | null)[] = [];
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (data: unknown) => route.fulfill({
      headers: { "access-control-allow-origin": "*" }, json: data,
    });
    if (rpc === "plaza_feed") return json([{ ...base, id: "post", likes: 1, likedByMe: false,
      commentCount: 21, body: "一条测试发言", score: 0 }]);
    if (rpc === "plaza_get_activity_summary") return json({});
    if (rpc === "drift_get_state") return json({ activeBottle: null, unreadEchoCount: 0, latestEcho: null,
      lastPickDate: null, todayKey: "2026-12-11", cooldownUntil: null });
    if (rpc !== "plaza_comment_page") return route.fallback();
    const args = req.postDataJSON();
    ids.push(args.p_id);
    if (args.p_id) {
      expect(args.p_before).toBe(cursorAt);
      return json([{ ...base, id: "0", body: "最早的一条回应" }]);
    }
    return json(Array.from({ length: 20 }, (_, i) => ({
      ...base, id: String(20 - i), body: "测试回应 " + (20 - i),
    })));
  });
  await page.goto("/plaza");
  await expect(page.getByText("一条测试发言")).toBeVisible();
  expect(ids).toEqual([]);
  await page.getByText("一条测试发言").click();
  await page.getByRole("button", { name: "查看更早的评论" }).click();
  await expect(page.getByText("最早的一条回应")).toBeVisible();
  expect(ids).toEqual([null, "1"]);
});

const cursor = "2026-12-11T01:00:00.123456+00:00";
function post(index: number, mine = false) {
  return {
    authorId: mine ? "me" : "anon", authorName: "匿名旅人", authorAvatar: -1,
    anonymous: true, createdAt: Date.parse(cursor), cursorAt: cursor,
    id: String(index), likes: 1, likedByMe: false, score: 2,
    commentCount: 0, body: "测试发言 " + index,
  };
}
const headers = { "access-control-allow-origin": "*" };

for (const operation of ["delete", "hide", "report"] as const) {
  test(`末条发言${operation}后，首屏补拉失败也可按原时间、热度和 ID 翻页`, async ({ page }) => {
    await fixture(page);
    let removed = false;
    let next: Record<string, unknown> | undefined;
    await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", (route) => {
      const req = route.request();
      if (req.method() !== "POST") return route.fallback();
      const rpc = new URL(req.url()).pathname.split("/").pop();
      const args = req.postDataJSON();
      if (rpc === "plaza_feed") {
        if (args.p_id) {
          next = args;
          return route.fulfill({ headers, json: [post(1)] });
        }
        if (removed) return route.fulfill({ headers, status: 503, json: { message: "offline" } });
        return route.fulfill({ headers, json: Array.from({ length: 20 }, (_, i) =>
          post(21 - i, operation === "delete")) });
      }
      if (rpc === `plaza_${operation}_post`) {
        expect(args.p_post_id).toBe("2");
        removed = true;
        return route.fulfill({ headers, json: {} });
      }
      if (rpc === "plaza_get_activity_summary") return route.fulfill({ headers, json: {} });
      if (rpc === "drift_get_state") return route.fulfill({ headers, json: {
        activeBottle: null, unreadEchoCount: 0, latestEcho: null, lastPickDate: null, todayKey: "2026-12-11", cooldownUntil: null,
      } });
      return route.fallback();
    });
    await page.goto("/plaza");
    await page.getByRole("tab", { name: "最热" }).click();
    const last = page.getByText("测试发言 2", { exact: true });
    await expect(last).toBeVisible();
    if (operation === "delete") {
      await page.getByRole("button", { name: "删除这条发言" }).last().click();
      await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
    } else {
      await page.getByRole("button", { name: "更多操作" }).last().click();
      await page.getByText(operation === "hide" ? "不再看这条发言" : "举报不当内容并隐藏").click();
    }
    await expect(last).toHaveCount(0);
    await expect(page.getByRole("alert")).toContainText("读取失败");
    await page.getByRole("button", { name: "加载更多发言" }).click();
    await expect(page.getByText("测试发言 1", { exact: true })).toBeVisible();
    expect(next).toMatchObject({ p_id: "2", p_score: 2, p_before: cursor, p_sort: "hot" });
  });
}

test("互动可以定位未加载的帖子，读取失败不标记，标记失败保留提醒并可重试", async ({ page }) => {
  await fixture(page);
  let hidden = true;
  let commentsVisible = false;
  let attempts = 0;
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (body: unknown, status = 200) => route.fulfill({ headers, json: body, status });
    if (rpc === "plaza_feed") return json([post(21)]);
    if (rpc === "plaza_get_activity_summary") return json(attempts >= 2 ? {} :
      { totalUnread: 1, unreadComments: 1, latestPostId: "7" });
    if (rpc === "plaza_activity_post") {
      expect(req.postDataJSON()).toEqual({ p_post: "7" });
      return hidden ? json({ message: "POST_NOT_FOUND" }, 400)
        : json({ post: post(7, true), likeIds: [] });
    }
    if (rpc === "plaza_comment_page") {
      expect(req.postDataJSON().p_post).toBe("7");
      commentsVisible = true;
      return json([{ ...post(8), body: "已展示评论" }]);
    }
    if (rpc === "plaza_mark_activity_read") {
      expect(req.postDataJSON()).toEqual({ p_post: "7", p_comments: ["8"], p_likes: [] });
      expect(commentsVisible).toBe(true);
      attempts++;
      return attempts === 1 ? json({ message: "network error" }, 400) : json({});
    }
    return route.fallback();
  });
  await page.goto("/plaza");
  const banner = page.getByRole("button", { name: /你的广场发言收到了/ });
  const dialog = page.getByRole("dialog", { name: "发言详情" });
  await banner.click();
  await expect(dialog.getByRole("alert")).toContainText("删除或隐藏");
  expect(attempts).toBe(0);
  await dialog.getByRole("button", { name: "关闭" }).click();
  hidden = false;
  await banner.click();
  await expect(dialog.getByText("测试发言 7", { exact: true })).toBeVisible();
  await expect(dialog.getByRole("alert")).toContainText("提醒已保留");
  await dialog.getByRole("button", { name: "重试" }).click();
  await expect.poll(() => attempts).toBe(2);
  await dialog.getByRole("button", { name: "关闭", exact: true }).click();
  await expect(banner).toHaveCount(0);
});
