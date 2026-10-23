import { test, expect } from "@playwright/test";
for (const width of [320, 375, 390, 430, 768, 1440]) {
  for (const mode of ["light", "dark"] as const) {
    test(`brand ${width} ${mode}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ colorScheme: mode, reducedMotion: "reduce" });
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(e.message));
      for (const [name, path] of [
        ["spaces", "/spaces"],
        ["home", "/spaces/garden"],
        ["cards", "/spaces/garden/cards"],
      ]) {
        await page.goto(path);
        await expect(page.locator("main h1")).toBeVisible();
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        ).toBe(true);
        // Images inside closed disclosure panels are intentionally lazy-loaded.
        const assets = page.locator('img[src^="/assets/"]:visible');
        await expect(assets.first()).toBeVisible();
        await expect
          .poll(() =>
            assets.evaluateAll((images) =>
              images.every(
                (image) =>
                  (image as HTMLImageElement).complete &&
                  (image as HTMLImageElement).naturalWidth > 0,
              ),
            ),
          )
          .toBe(true);
        if ([390, 1440].includes(width))
          await page.evaluate(() => {
            (document.activeElement as HTMLElement)?.blur();
            window.scrollTo(0, 0);
          });
        if ([390, 1440].includes(width))
          await page.screenshot({
            path: `docs/screenshots/brand-${process.env.BRAND_PHASE ?? "after"}/${name}-${width}-${mode}.png`,
            fullPage: true,
          });
      }
      expect(errors).toEqual([]);
    });
  }
}

test("配色持久化、卡片编辑返回保留草稿、长文确认与大字", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto("/spaces/garden/manage");
  await page.getByRole("button", { name: "雾蓝" }).click();
  await page.goto("/spaces/garden");
  await page.reload();
  await expect(page.locator(".cover-detail")).toHaveClass(/theme-blue/);
  await page.goto("/spaces/garden/cards/new/invitation");
  const draft = "这是用户亲自写下的内容，切换题材不应覆盖。".repeat(20);
  await page.getByLabel("想对你说", { exact: true }).fill(draft);
  await expect(page.getByLabel("想对你说", { exact: true })).toHaveValue(draft);
  await expect(
    page.locator(".card-preview-panel .postcard-message"),
  ).toHaveText(draft);
  await page.getByRole("button", { name: "发出邀请", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  const bounds = await dialog.boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(320);
  expect(bounds!.height).toBeLessThanOrEqual(740);
  await page.getByRole("button", { name: "返回修改" }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page.getByLabel("想对你说", { exact: true })).toHaveValue(draft);
  for (const path of ["/spaces", "/spaces/garden", "/spaces/garden/cards"]) {
    await page.goto(path);
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "34px";
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  }
});

test("底部操作可滚动到导航上方，缩短视口后编辑器可见", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/spaces/garden");
  await page
    .getByRole("link", { name: "空间管理", exact: true })
    .scrollIntoViewIfNeeded();
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  const settings = await page
    .getByRole("link", { name: "空间管理", exact: true })
    .boundingBox();
  const dock = await page.locator(".app-dock").boundingBox();
  expect(settings!.y + settings!.height).toBeLessThan(dock!.y);
  await page.goto("/spaces/garden/cards/new/invitation");
  await page.setViewportSize({ width: 390, height: 360 });
  const editor = page.getByLabel("想对你说", { exact: true });
  await editor.fill("缩短视口下的输入测试");
  await editor.scrollIntoViewIfNeeded();
  const bounds = await editor.boundingBox();
  expect(bounds!.y).toBeGreaterThanOrEqual(0);
  expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(360);
});
