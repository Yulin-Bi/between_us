import { test, expect } from "@playwright/test";
import { fixture, owner, space, stamp, pattern, fact, personal } from "../e2e-shared/memory-fixture";

test("加载、错误与空态互斥，重试能恢复", async ({ page }) => {
  const app = await fixture(page);
  const release = app.hold();
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(page.getByRole("status")).toContainText("正在取回");
  await expect(page.getByText("相处的默契，慢慢长出来")).toHaveCount(0);
  await expect(page.getByText("等待对方开启")).toHaveCount(0);
  app.fail(true);
  release();
  // Let the missing subscription's HTTP fallback run while the server is
  // still failing, so that automatic recovery cannot race the manual retry.
  await expect.poll(() => app.calls.filter((c) => c === "GET relationships").length)
    .toBeGreaterThanOrEqual(2);
  // The request may pass through both the transport and query retry budgets.
  await expect(page.getByRole("alert")).toContainText("暂时没能读到共同记忆", { timeout: 15_000 });
  await expect(page.getByText("相处的默契，慢慢长出来")).toHaveCount(0);
  app.fail(false);
  await page.getByRole("button", { name: "重新载入" }).click();
  await expect(page.getByText(pattern.content, { exact: true })).toBeVisible();
});

test("共同页仅展示模式，只允许确认且触控区足够", async ({ page }) => {
  const app = await fixture(page);
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(page.locator(".memory-entry-card")).toHaveCount(1);
  await expect(page.getByText(fact.content)).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /归档|不再记忆|重新允许记忆/ }),
  ).toHaveCount(0);
  await expect(page.getByText("双方已开启", { exact: true })).toHaveCount(0);
  await expect(page.locator(".memory-entry-card button")).toHaveCount(0);
  await page.locator(".memory-entry-card").click();
  await expect(page.getByRole("heading", { name: "发现依据" })).toBeVisible();
  await expect(page.getByRole("region", { name: "记忆来源" }).getByRole("article")).toHaveCount(1);
  const confirm = page.getByRole("button", { name: "符合我们的情况" });
  const box = (await confirm.boundingBox())!;
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(box.width).toBeGreaterThanOrEqual(44);
  await confirm.click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(page.getByText("等待对方确认", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "符合我们的情况" })).toHaveCount(0);
  expect(
    app.calls.filter((c) => c === "POST manage_shared_memory"),
  ).toHaveLength(1);
});

test("单人空间显示邀请入口，不提示等待授权", async ({ page }) => {
  const app = await fixture(page);
  app.state.member_count = 1;
  app.state.peer_enabled = false;
  app.state.items = [];
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(
    page.getByRole("heading", { name: "等对方加入，一起留下回忆" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "邀请对方" })).toHaveAttribute(
    "href",
    `/spaces/${space}/invite`,
  );
  await expect(
    page.getByText("等对方开启共同记忆", { exact: true }),
  ).toHaveCount(0);
});

test("空态解释模式如何形成，可以经关系空间返回原空间", async ({ page }) => {
  const app = await fixture(page);
  app.state.items = [];
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(
    page.getByRole("heading", { name: "相处的默契，慢慢长出来" }),
  ).toBeVisible();
  await expect(
    page.getByText("有足够的共同经历后，这里会整理反复出现的相处模式。", { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "空间记忆", exact: true })).toHaveAttribute("href", "/settings/memory/spaces");
  await page.getByRole("link", { name: "关系空间", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "进入一起慢慢走的日子", exact: true }),
  ).toHaveAttribute("href", `/spaces/${space}`);
});

test("个人画像保留分析结果，原始事实不重复展示，操作区至少44px", async ({
  page,
}) => {
  await fixture(page);
  await page.goto("/settings/memory/portrait");
  await expect(page.locator(".memory-entry-card")).toHaveCount(1);
  await expect(page.locator(".memory-entry-card")).toContainText(personal.memories[0].content);
  await expect(page.getByText("不能重复展示的原始偏好")).toHaveCount(0);
  await page.locator(".memory-entry-card").click();
  const buttons = page.getByRole("region", { name: "管理记忆" }).getByRole("button");
  await expect(buttons).toHaveCount(4);
  for (const button of await buttons.all()) {
    const box = (await button.boundingBox())!;
    expect(box.height).toBeGreaterThanOrEqual(44);
    expect(box.width).toBeGreaterThanOrEqual(44);
  }
});

test("新增和删除情绪后，空间数量立即刷新", async ({ page }) => {
  const app = await fixture(page);
  await page.goto(`/spaces/${space}`);
  const sea = page.getByRole("link", { name: /情绪海/ });
  const count = sea.locator(".d1-art-door-badge");
  await expect(count).toHaveText("写下此刻", { timeout: 12_000 });
  await sea.click();
  await page
    .getByRole("textbox", { name: "此刻的想法" })
    .fill("这是一条用于验证数量刷新的测试心情。");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByRole("textbox", { name: "此刻的想法" })).toHaveValue(
    "",
  );
  await page.locator(".journal-page .back").click();
  await expect(count).toHaveText("1 篇心情");
  await sea.click();
  await page.getByText("这是一条用于验证数量刷新的测试心情。", { exact: true })
    .click({ button: "right" });
  await page.getByRole("menuitem", { name: "删除", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(
    page.getByText("这是一条用于验证数量刷新的测试心情。", { exact: true }),
  ).toHaveCount(0);
  await expect.poll(() => app.calls.filter((c) => c === "DELETE private_notes")).toHaveLength(1);
  await page.locator(".journal-page .back").click();
  await expect(count).toHaveText("写下此刻");
});

test("画像按主题组织、同主题保留多条发现，日期使用北京时间", async ({
  page,
}, info) => {
  const portrait = {
    ...personal,
    memories: [
      {
        ...personal.memories[0],
        confirmation_state: "confirmed",
        context_tag: "goal",
        content: "最近想为晚上的自己留出一点安静的时间。",
        updated_at: "2026-10-29T16:30:00Z",
      },
      {
        ...personal.memories[0],
        id: "40000000-0000-4000-8000-000000000003",
        confirmation_state: "confirmed",
        type: "preference",
        context_tag: "care",
        content: "心情低落时，你更希望先有人耐心听完。",
      },
      {
        ...personal.memories[0],
        id: "40000000-0000-4000-8000-000000000004",
        confirmation_state: "confirmed",
        type: "preference",
        context_tag: "care",
        content: "忙碌的日子里，一句简短的问候也能让你安心。",
        updated_at: "2026-10-28T03:00:00Z",
      },
      personal.memories[1],
    ],
  };
  await fixture(page, portrait);
  await page.goto("/settings/memory/portrait");
  const care = page.getByRole("region", { name: "关心与支持" });
  await expect(care.locator(".memory-entry-card")).toHaveCount(2);
  await expect(care.locator(".memory-entry-card").first()).toContainText(
    "心情低落时",
  );
  await expect(page.getByRole("region", { name: "近期关注" })).not.toContainText("整理于");
  await expect(page.locator(".memory-entry-card")).toHaveCount(3);
  await expect(page.getByText("不能重复展示的原始偏好")).toHaveCount(0);
  await expect(page.getByText("提及于", { exact: false })).toHaveCount(0);
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-portrait-${theme}.png`,
      fullPage: true,
      animations: "disabled",
    });
  }
  await page.getByRole("region", { name: "近期关注" }).getByRole("link").click();
  await expect(page.getByRole("region", { name: "记忆结论" }).locator("time"))
    .toHaveText("整理于 2026/10/30");
});

test("记忆页面明暗主题与小屏布局", async ({ page }, info) => {
  await fixture(page);
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    for (const [name, path] of [
      ["personal", "/settings/memory"],
      ["spaces", "/settings/memory/spaces"],
      ["shared", `/settings/memory/spaces/${space}`],
      ["portrait", "/settings/memory/portrait"],
    ]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      if (name === "shared")
        await expect(page.locator(".memory-entry-card")).toHaveCount(1);
      if (name === "spaces")
        await expect(
          page.getByRole("link", { name: /等你加入的小空间/ }).locator("p"),
        ).toHaveText("等待对方加入");
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      await page.screenshot({
        path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-${name}-${theme}.png`,
        fullPage: true, animations: "disabled",
      });
    }
  }
});

test("画像详情收纳依据和管理操作，更正与归档需要确认", async ({ page }, info) => {
  const portrait = structuredClone(personal);
  portrait.memories[0].source_refs = [1, 2, 3].map((n) => ({ table: "personal_items", id: `source-${n}`, version: 1 }));
  portrait.memories[0].factual_basis = [pattern.factual_basis[0], pattern.factual_basis[0]];
  await fixture(page, portrait);
  await page.goto("/settings/memory/portrait");
  await expect(page.getByRole("button", { name: "更正", exact: true })).toHaveCount(0);
  await expect(page.getByText("查看依据", { exact: true })).toHaveCount(0);
  await page.locator(".memory-entry-card").click();
  await expect(page.getByRole("heading", { name: "记忆详情" })).toBeVisible();
  const conclusion = page.getByRole("region", { name: "记忆结论" });
  await expect(conclusion.locator(".d1-mem-hero-src")).toHaveText("个人备忘 3 条");
  await expect(page.locator(".memory-source-records article")).toHaveCount(3);
  await expect(page.getByText(/回家后，我给自己留了一段安静的时间/).first()).toBeVisible();
  await expect(page.getByRole("link", { name: /前往原记录|前往关系空间/ })).toHaveCount(0);
  const actions = page.locator(".d1-mem-secondary-row button");
  await expect(actions).toHaveText(["更正", "归档", "不再记忆"]);
  const styles = await actions.evaluateAll((buttons) => buttons.map((button) => ({ height: getComputedStyle(button).height, background: getComputedStyle(button).backgroundColor, radius: getComputedStyle(button).borderRadius })));
  expect(styles[0]).toEqual(styles[1]);
  expect(styles[2]).toMatchObject({ height: styles[0].height, radius: styles[0].radius });
  expect(styles[2].background).not.toBe(styles[0].background);
  await expect(conclusion.locator("time")).toHaveText("整理于 2026/10/30");
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-detail-${theme}.png`, fullPage: true, animations: "disabled" });
  }
  await page.getByRole("button", { name: /^不再记忆/ }).click();
  await expect(page.getByRole("dialog")).toContainText("原记录本身不会被删除");
  await page.getByRole("dialog").getByRole("button", { name: "先不", exact: true }).click();
  await page.getByRole("button", { name: "更正", exact: true }).click();
  await page.getByRole("textbox", { name: "修正画像" }).fill("希望晚饭后留一点安静的时间");
  await page.getByRole("button", { name: "保存更正" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(conclusion).toContainText("希望晚饭后留一点安静的时间");
  await page.getByRole("button", { name: /^归档/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "先不", exact: true }).click();
  await expect(page).toHaveURL(/portrait\//);
  await page.getByRole("button", { name: /^归档/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(page).toHaveURL(/portrait$/);
  await page.getByRole("button", { name: "已归档", exact: true }).click();
  await expect(page.locator(".memory-entry-card")).toHaveCount(1);
  await page.locator(".memory-entry-card").click();
  await expect(conclusion).toContainText("已归档");
  await expect(page.getByRole("button", { name: "恢复使用" })).toBeEnabled();
  await expect(page.getByRole("button", { name: /^(归档|更正)$/ })).toHaveCount(0);
  await page.getByRole("button", { name: "不再记忆" }).click();
  await expect(page.getByRole("dialog")).toContainText("原记录本身不会被删除");
  await page.getByRole("dialog").getByRole("button", { name: "先不" }).click();
  await expect(conclusion).toContainText("已归档");
});

test("偏好切题不等待慢保存，也不显示保存状态", async ({ page }) => {
  await fixture(page);
  let calls = 0;
  const versions: number[] = [];
  await page.route("**/rpc/save_personal_preference_answers", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const input = route.request().postDataJSON();
    versions.push(input.p_version);
    await new Promise((resolve) => setTimeout(resolve, 1100));
    calls++;
    await route.fulfill({ json: { ...personal, version: input.p_version + 1, entries: Object.entries(input.p_answers).map(([field, value]) => ({ id: field, field, value, version: 1, suppressed: false })) } });
  });
  await page.goto("/settings/memory/preferences");
  await page.getByRole("textbox").fill("慢网络第一题");
  await page.getByRole("tab", { name: "切换到第 2 题", exact: true }).click();
  await expect(page.getByRole("heading", { name: "发生分歧时，什么节奏更舒服？" })).toBeVisible({ timeout: 700 });
  await expect(page.getByRole("textbox")).toBeEnabled();
  await page.getByRole("textbox").fill("慢网络第二题");
  await page.getByRole("tab", { name: "切换到第 3 题", exact: true }).click();
  await expect(page.getByRole("heading", { name: "你喜欢怎样的建议语气？" })).toBeVisible({ timeout: 700 });
  await expect(page.getByText(/保存中|已自动保存|清空答案/)).toHaveCount(0);
  await expect.poll(() => calls).toBe(2);
  expect(versions).toEqual([1, 2]);
});

test("首次问卷断网可关闭，同一会话换页不重复弹出", async ({ page, context }) => {
  const app = await fixture(page, { ...personal, onboarding_status: "pending" });
  await page.goto("/join");
  const dialog = page.getByRole("dialog", { name: "认识一下你" });
  const leave = page.getByRole("link", { name: "暂不参与" });
  await expect(leave).toBeVisible();
  await expect(dialog).toHaveCount(0);
  await leave.click();
  await expect(page.getByRole("button", { name: /建立新的关系空间/ })).toBeVisible();
  await expect(dialog).toBeVisible();
  await context.setOffline(true);
  await dialog.getByRole("button", { name: "以后再说" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText(/回答可能尚未同步/)).toBeVisible();
  await context.setOffline(false);
  await page.getByRole("link", { name: "个人备忘" }).click();
  await expect(page.getByRole("heading", { name: "个人备忘" })).toBeVisible();
  await expect(dialog).toHaveCount(0);
  expect(app.calls.filter((c) => /save_personal_preference_answers|skip_preference_onboarding/.test(c))).toEqual([]);
});

test("空间建议正文与反馈有清晰层级，展开反馈可重试保存", async ({ page }, info) => {
  const app = await fixture(page);
  app.adviceItems.push({ id: "advice-ui", relationship_id: space, title: "给彼此留一个轻松的晚间时刻", advice: "今晚可以试着邀请对方一起散步，不急着讨论要解决的事。\n\n先听一听彼此今天的小事，让交流从轻松的陪伴开始。", accepted: true, is_read: true, created_at: stamp });
  await page.addInitScript((owner) => { localStorage.setItem(`zhijian-welcome-suggestion-${owner}`, "hidden"); }, owner);
  await page.goto("/memo?filter=advice");
  const card = page.locator(".space-advice-card");
  await expect(card.getByRole("heading", { name: "给彼此留一个轻松的晚间时刻" })).toBeVisible();
  const summary = card.locator(".advice-feedback > summary");
  expect(await summary.evaluate((node) => parseFloat(getComputedStyle(node).fontSize))).toBeLessThanOrEqual(12);
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await page.screenshot({ path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-advice-collapsed-${theme}.png`, fullPage: true, animations: "disabled" });
  }
  await summary.click();
  await expect(card.getByRole("combobox")).toHaveCount(0);
  await card.getByRole("button", { name: "没帮助", exact: true }).click();
  await card.getByRole("button", { name: "不符合当下", exact: true }).click();
  await expect(card.getByRole("button", { name: "不符合当下", exact: true })).toHaveAttribute("aria-pressed", "true");
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-advice-expanded-${theme}.png`, fullPage: true, animations: "disabled" });
  }
  app.failFeedback(true);
  await card.getByRole("button", { name: "保存反馈", exact: true }).click();
  await expect(card.getByRole("alert")).toContainText("反馈保存失败");
  await expect(card.getByRole("button", { name: "没帮助", exact: true })).toHaveAttribute("aria-pressed", "true");
  app.failFeedback(false);
  await card.getByRole("button", { name: "保存反馈", exact: true }).click();
  await expect(summary).toContainText("反馈已保存");
  await expect(card.locator(".advice-feedback")).not.toHaveAttribute("open");
  await summary.click();
  await expect(card.getByRole("button", { name: "没帮助", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card.getByRole("button", { name: "不符合当下", exact: true })).toHaveAttribute("aria-pressed", "true");
});
