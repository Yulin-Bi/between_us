import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";
const pickA = "11111111-1111-4111-8111-111111111111",
  pickB = "22222222-2222-4222-8222-222222222222";

const drift = (id: string | null, now: number) => ({
  activeBottle: !id
    ? null
    : {
        id,
        pickId: id === "A" ? pickA : pickB,
        mood: "平静",
        body: "瓶子" + id,
        alias: "旅人" + id,
        status: "pending",
        pickedAt: now - 20000,
        deadlineAt: now + 86400000,
        createdAt: now - 80000,
      },
  latestEcho: null,
  unreadEchoCount: 0,
  lastPickDate: null,
  todayKey: "2026-12-14",
  cooldownUntil: null,
});
test("换瓶后不得把原瓶回复草稿带给新对象", async ({ page }) => {
  await page.clock.install();
  await fixture(page);
  let submitted: null | object = null;
  let which = "A",
    reads = 0;
  const picked = Date.now();
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (data: unknown) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
      });
    if (rpc === "drift_get_state") {
      reads++;
      return json(drift(which, picked));
    }
    if (rpc === "drift_reply_bottle") {
      submitted = req.postDataJSON();
      return json({});
    }
    return route.fallback();
  });
  await page.goto("/plaza/sea");
  await expect(page.getByText("瓶子A")).toBeVisible();
  const field = page.getByLabel("回应漂流瓶");
  await field.fill("只回复A的草稿");
  await page.getByRole("button", { name: "抱抱你" }).click();
  which = "B";
  await page.clock.fastForward(35000);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByText("瓶子B")).toBeVisible();
  expect(reads).toBeGreaterThan(1);
  await expect(field).toHaveValue("");
  await expect(page.getByRole("button", { name: "送出回音" })).toBeDisabled();
  expect(submitted).toBeNull();
  await field.fill("只回复B的内容");
  await page.getByRole("button", { name: "送出回音" }).click();
  await expect.poll(() => submitted).not.toBeNull();
  expect(submitted).toMatchObject({
    p_bottle_id: "B",
    p_pick_id: pickB,
    p_body: "只回复B的内容",
  });
});
test("第一段评论发送成功后保留发送期间键入的第二段", async ({ page }) => {
  await fixture(page);
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const meta = {
    id: "post1",
    authorId: "anon",
    anonymous: true,
    authorName: "匿名旅人",
    authorAvatar: -1,
    createdAt: Date.now(),
    cursorAt: new Date().toISOString(),
  };
  let sent: string | null = null;
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (data: unknown) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
      });
    if (rpc === "drift_get_state") return json(drift(null, Date.now()));
    if (rpc === "plaza_feed")
      return json([
        {
          ...meta,
          body: "测试发言A",
          likes: 1,
          likedByMe: false,
          score: 0,
          commentCount: 0,
        },
      ]);
    if (rpc === "plaza_get_activity_summary") return json({});
    if (rpc === "plaza_comment_page")
      return json(
        sent ? [{ ...meta, id: "r", authorId: "me", body: sent }] : [],
      );
    if (rpc === "plaza_add_comment") {
      sent = req.postDataJSON().p_body;
      await gate;
      return json({ ...meta, id: "r", authorId: "me", body: sent });
    }
    return route.fallback();
  });
  await page.goto("/plaza");
  await page.getByText("测试发言A").click();
  const input = page.getByLabel("评论内容");
  await input.fill("第一段");
  await page.getByLabel("发送评论").click();
  await expect.poll(() => sent).toBe("第一段");
  await input.fill("第二段");
  await expect(input).toHaveValue("第二段");
  release();
  await expect(page.getByText("第一段", { exact: true })).toBeVisible();
  await expect(input).toHaveValue("第二段");
});

test("北京跨日不重连也会刷新当日资格", async ({ page }) => {
  await page.clock.install({ time: new Date("2026-12-14T15:59:50Z") });
  await fixture(page);
  let reads = 0;
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    if (rpc !== "drift_get_state") return route.fallback();
    const json = (data: unknown) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
      });
    reads++;
    const todayKey = await page.evaluate(() =>
      new Date(Date.now() + 28800000).toISOString().slice(0, 10),
    );
    return json({
      ...drift(null, Date.now()),
      lastPickDate: "2026-12-14",
      todayKey,
    });
  });
  await page.goto("/plaza/sea");
  await expect(page.getByRole("button", { name: "今日已捞过" })).toBeDisabled();
  await page.clock.fastForward(65000);
  await expect.poll(() => reads).toBeGreaterThan(1);
  await expect(page.getByRole("button", { name: "捞一只瓶子" })).toBeEnabled();
});
test("历史只在回声海按游标读取，重连后保留第二页", async ({ page }) => {
  await page.clock.install();
  await fixture(page);
  let reads = 0;
  const batch = (n: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: "X" + (i + n),
      mood: "平静",
      body: "旧瓶子" + (i + n),
      createdAt: Date.now() - (n + i) * 86400000,
      cursorAt: "2026-12-10T01:02:03.123456Z",
    }));
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (data: unknown) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
      });
    if (rpc === "drift_get_state") {
      reads++;
      return json(drift(null, Date.now()));
    }
    if (rpc === "drift_list_history") {
      const args = req.postDataJSON();
      expect(args.p_kind).toBe("thrown");
      if (!args.p_id) return json(batch(1, 21));
      expect(args).toMatchObject({
        p_id: "X20",
        p_before: "2026-12-10T01:02:03.123456Z",
      });
      return json(batch(21, 1));
    }
    return route.fallback();
  });
  await page.goto("/plaza/sea?tab=thrown");
  await page.getByRole("button", { name: "加载更多记录" }).click();
  await expect(page.getByText("旧瓶子21")).toBeVisible();
  await page.clock.fastForward(35000);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect.poll(() => reads).toBeGreaterThan(1);
  await expect(page.getByText("旧瓶子21")).toBeVisible();
});

test("完成到期提醒失败后在原页恢复", async ({ page }) => {
  await fixture(page);
  let gets = 0;
  const due = {
    id: "22222222-2222-4222-8222-222222222222",
    kind: "todo",
    content: "一直未完成",
    completed_at: null,
    due_at: "2026-12-14",
    repeat_rule: null,
    ai_opt_in: true,
    created_at: "2026-12-14T01:00:00Z",
    updated_at: "2026-12-14T01:00:00Z",
  };
  await page.route("http://127.0.0.1:54321/rest/v1/**", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname.split("/").pop();
    const json = (data: unknown, status = 200) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
        status,
      });
    if (req.method() === "GET" && path === "personal_items") {
      if (url.searchParams.get("select") === "id,content,due_at") gets++;
      return json([due]);
    }
    if (req.method() === "POST" && path === "toggle_personal_todo")
      return json({ message: "failed" }, 500);
    return route.fallback();
  });
  await page.goto("/memo");
  const card = page.locator(".d1-stack-card").filter({ hasText: due.content });
  await expect(card).toBeVisible();
  await card.click();
  await page.getByRole("button", { name: "立即完成" }).click();
  await expect.poll(() => gets).toBeGreaterThanOrEqual(2);
  await expect(page.getByText("待办完成失败，请稍后重试。")).toHaveCount(1);

  await expect(card).toBeVisible();
});
for (const input of ["pointer", "keyboard"] as const) {
  test(`按下收入建议时待办到达，抬起仍只接受原建议 · ${input}`, async ({
    page,
  }) => {
    await fixture(page);
    const due = {
      id: "22222222-2222-4222-8222-222222222222",
      kind: "todo",
      content: "延迟的待办",
      completed_at: null,
      due_at: "2026-12-14",
      repeat_rule: null,
      ai_opt_in: true,
      created_at: "2026-12-14T01:00:00Z",
      updated_at: "2026-12-14T01:00:00Z",
    };
    const item = {
      id: "33333333-3333-4333-8333-333333333333",
      relationship_id: "44444444-4444-4444-8444-444444444444",
      title: "认真读这条建议",
      advice: "建议内容",
      is_read: false,
      accepted: false,
      created_at: "2026-12-14T01:00:00Z",
    };
    let allow = () => {};
    let toggled = "",
      accepted = "";
    const wait = new Promise<void>((resolve) => (allow = resolve));
    await page.route("http://127.0.0.1:54321/rest/v1/**", async (route) => {
      const req = route.request(),
        url = new URL(req.url()),
        path = url.pathname.split("/").pop();
      const json = (data: unknown, status = 200) =>
        route.fulfill({
          headers: { "access-control-allow-origin": "*" },
          json: data,
          status,
        });
      if (req.method() === "GET" && path === "personal_items") {
        if (url.searchParams.get("select") === "id,content,due_at") await wait;
        return json([due]);
      }
      if (req.method() === "GET" && path === "relationship_advice")
        return json([item]);
      if (req.method() === "POST" && path === "accept_advice") {
        accepted = req.postDataJSON().advice_id;
        return json(null);
      }
      if (req.method() === "POST" && path === "toggle_personal_todo") {
        toggled = req.postDataJSON().p_item_id;
        return json({ item: due, spawned: null });
      }

      return route.fallback();
    });
    await page.goto("/memo");
    await page
      .locator(".d1-stack-card")
      .filter({ hasText: item.title })
      .click();
    await expect(page.getByRole("button", { name: "收入建议" })).toBeVisible();
    const button = page.getByRole("button", { name: "收入建议" });
    const bounds = (await button.boundingBox())!;
    await page.mouse.move(
      bounds.x + bounds.width / 2,
      bounds.y + bounds.height / 2,
    );
    if (input === "pointer") await page.mouse.down();
    else {
      await button.focus();
      await page.keyboard.down("Space");
    }
    allow();
    await expect(
      page.locator(".d1-stack-card").filter({ hasText: due.content }),
    ).toHaveCount(1);
    await expect(button).toBeVisible();
    if (input === "pointer") await page.mouse.up();
    else await page.keyboard.up("Space");
    await expect.poll(() => accepted).toBe(item.id);
    expect(toggled).toBe("");
  });
}

test("入口不提前清空回音，只有滚动到回信正文时才确认对应 ID", async ({
  page,
}) => {
  await fixture(page);
  const read: string[] = [];
  const items = Array.from({ length: 14 }, (_, i) => ({
    id: "b" + i,
    mood: "平静",
    body: "漂流瓶" + i,
    createdAt: Date.now() - i * 1000,
    cursorAt: new Date(Date.now() - i * 1000).toISOString(),
    echoReply: {
      body: "晚到回音" + i,
      unread: true,
      alias: "旅人",
      repliedAt: Date.now(),
    },
  }));
  let historyRequests = 0;
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const rpc = new URL(req.url()).pathname.split("/").pop();
    const json = (data: unknown) =>
      route.fulfill({
        headers: { "access-control-allow-origin": "*" },
        json: data,
      });
    if (rpc === "plaza_feed") return json([]);
    if (rpc === "plaza_get_activity_summary") return json({});
    if (rpc === "drift_get_state") {
      const unseen = items.filter((row) => !read.includes(row.id));
      return json({
        ...drift(null, Date.now()),
        unreadEchoCount: unseen.length,
        latestEcho: unseen.length
          ? { id: unseen[0].id, body: unseen[0].echoReply.body }
          : null,
      });
    }
    if (rpc === "drift_list_history") {
      historyRequests++;
      return json(items);
    }
    if (rpc === "drift_mark_echo_read") {
      read.push(...req.postDataJSON().p_ids);
      return json(null);
    }
    return route.fallback();
  });
  await page.goto("/plaza");
  const banner = page.getByRole("button", { name: /14 句匿名回音/ });
  await expect(banner).toBeVisible();
  expect(historyRequests).toBe(0);
  await banner.click();
  const bottom = page.getByText("晚到回音13", { exact: true });
  await expect(bottom).toBeAttached();
  await expect(bottom).not.toBeInViewport();
  expect(read).not.toContain("b13");
  await bottom.scrollIntoViewIfNeeded();
  await expect.poll(() => read).toContain("b13");
  expect(read).not.toContain("b6");
});
