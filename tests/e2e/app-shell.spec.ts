import { test, expect } from "@playwright/test";

const CORE_ROUTES = [
  "/spaces",
  "/spaces/garden",
  "/spaces/garden/emotions",
  "/spaces/garden/cards",
  "/spaces/garden/negotiations",
  "/spaces/garden/tasks",
  "/spaces/garden/manage",
  "/memo",
  "/memo/new",
  "/plaza",
  "/plaza/sea",
  "/settings",
  "/settings/profile",
  "/settings/ai",
  "/settings/memory",
  "/settings/memory/preferences",
  "/settings/memory/portrait",
  "/settings/privacy",
  "/settings/calendar",
  "/settings/reviews/memo",
  "/settings/reviews/emotion",
];

test("全局 4 入口底部导航固定、可触达，且支持减少透明度回退", async ({
  page,
  context,
}) => {
  for (const path of ["/spaces", "/memo", "/plaza", "/settings"]) {
    await page.goto(path);
    await expect(page.locator(".app-dock a")).toHaveText([
      "关系空间",
      "个人备忘",
      "广场",
      "我的",
    ]);
    await expect(page.locator(".app-dock a.active")).toHaveCount(1);
  }

  // Mobile touch target & centered dock check
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/spaces/garden");
  const dock = page.locator("[data-lg-role=dock]");
  await expect(dock).toBeVisible();
  for (const link of await dock.locator("a").all()) {
    const box = await link.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(44);
    expect(box!.height).toBeGreaterThanOrEqual(44);
  }

  // Reduced transparency accessibility fallback
  const cdp = await context.newCDPSession(page);
  await cdp.send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-transparency", value: "reduce" }],
  });
  await expect(dock).toHaveCSS("backdrop-filter", "none");
});

test("手动切换夜间/日间模式可覆盖系统偏好并持久化", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
  await page.goto("/settings");
  const toggle = page.getByRole("switch", { name: "夜间模式" });
  await toggle.check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const darkBg = await page.evaluate(() =>
    getComputedStyle(document.documentElement).getPropertyValue("--bg").trim(),
  );
  expect(darkBg).toBe("#121519");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.getByRole("switch", { name: "夜间模式" }).uncheck();
  await page.emulateMedia({ colorScheme: "dark" });
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

for (const theme of ["light", "dark"] as const) {
  test(`核心页面无报错、无 404、可见图片完整加载且无横向溢出 (${theme})`, async ({
    page,
  }) => {
    test.setTimeout(90_000);
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    page.on("response", (res) => {
      if (res.status() === 404) {
        errors.push(`404 ${new URL(res.url()).pathname}`);
      }
    });

    for (const route of CORE_ROUTES) {
      await page.goto(route, { waitUntil: "domcontentloaded" });
      await expect(page.locator("main h1").first()).toBeVisible();

      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1,
      );
      expect(overflow, `${route} (${theme}) horizontal overflow`).toBe(false);

      const visibleImages = page.locator('img[src^="/assets/"]:visible');
      const count = await visibleImages.count();
      if (count > 0) {
        await expect
          .poll(
            () =>
              visibleImages.evaluateAll((imgs) =>
                imgs.every(
                  (img) =>
                    (img as HTMLImageElement).complete &&
                    (img as HTMLImageElement).naturalWidth > 0,
                ),
              ),
            { message: `${route} (${theme}) broken asset image` },
          )
          .toBe(true);
      }
    }

    expect(errors).toEqual([]);
  });
}
