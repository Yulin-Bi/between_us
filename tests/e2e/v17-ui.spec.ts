import { test, expect } from "@playwright/test";

// Runs against an isolated Demo site. These checks verify UI only, not cloud actions.
test("login/register show continuous illustration and aligned actions", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator(".auth-artscene")).toBeVisible();
  const forgot = page.getByRole("button", { name: "忘记密码？" });
  const register = page.getByRole("button", { name: "创建账号" });
  await expect(forgot).toBeVisible();
  await expect(register).toBeVisible();
  const a = await forgot.boundingBox(), b = await register.boundingBox();
  expect(a && b && Math.abs(a.y - b.y) < 14).toBeTruthy();
  await register.click();
  await expect(page).toHaveURL(/\/register$/);
  await expect(page.locator(".welcome .back svg")).toHaveCount(1);
});

test("space create glyph and invite location persist", async ({ page }) => {
  await page.goto("/spaces");
  const tile = page.getByRole("button", { name: /建立新的关系空间/ });
  await expect(tile).toBeVisible();
  await expect(tile.locator("svg")).toHaveCount(1);
  await page.goto("/spaces/garden");
  await expect(page.getByRole("link", { name: /空间管理/ })).toBeVisible();
});

test("reviews display default pending and a separate welcome letter on demand", async ({ page }) => {
  for (const [scope, eyebrow] of [["memo", "LIFE NOTES"], ["emotion", "FEELINGS"]] as const) {
    await page.goto(`/settings/reviews/${scope}`);
    await expect(page.getByText(eyebrow, { exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "往期来信" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "下一封来信，正在路上" })).toBeVisible();
    await page.getByRole("button", { name: /来自狗猫 · 初次见面/ }).click();
    await expect(page).toHaveURL(/review=welcome/);
    await expect(page.locator(".first-letter")).toBeVisible();
    await expect(page.getByText("你的狗猫")).toBeVisible();
  }
});

test("privacy export/remove share a card structure", async ({ page }) => {
  await page.goto("/settings/privacy");
  // Demo 模式下隐私页提供"清空本机演示数据"与"退出登录"两张操作卡。
  await expect(page.locator(".privacy-action-card")).toHaveCount(2);
  await expect(page.getByRole("button", { name: /退出登录/ })).toBeVisible();
  await page.goto("/settings/profile");
  await expect(page.getByRole("button", { name: "保存资料" })).toBeVisible();
  await expect(page.getByRole("link", { name: "返回我的" })).toHaveCount(0);
});

test("calendar does not contain redundant memo redirect", async ({ page }) => {
  await page.goto("/settings/calendar");
  await expect(page.getByText("MY DAYS", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "去个人备忘" })).toHaveCount(0);
});

test("mobile screens have no horizontal overflow", async ({ browser }) => {
  // dev 服务器偶发卡死单个请求（OneDrive 同步锁嫌疑）会永久占用浏览器对源站的
  // 6 个连接；长循环按宽度轮次换新 context，重置连接池避免累积卡死。
  test.setTimeout(120000);
  for (const width of [320,375,390,430]) {
    const context = await browser.newContext({ viewport: { width, height: 844 } });
    const page = await context.newPage();
    for (const route of ["/login", "/register", "/spaces", "/spaces/garden", "/spaces/garden/cards", "/settings", "/settings/privacy", "/settings/reviews/memo", "/settings/calendar"]) {
      await page.goto(route, { waitUntil: "domcontentloaded" });
      await page.locator("main h1").first().waitFor();
      const fits = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
      expect(fits, `${route} at ${width}px`).toBeTruthy();
    }
    await context.close();
  }
});
