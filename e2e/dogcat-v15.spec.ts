import { test, expect } from "@playwright/test";

const routes = [
  "/welcome",
  "/join",
  "/spaces",
  "/spaces/garden",
  "/memo",
  "/settings",
  "/settings/privacy",
  "/settings/ai",
  "/settings/calendar",
  "/settings/reviews/memo",
  "/settings/reviews/emotion",
  "/spaces/garden/emotions",
  "/spaces/garden/assistant",
  "/spaces/garden/cards",
  "/spaces/garden/negotiations",
  "/spaces/garden/tasks",
  "/register",
  "/settings/profile",
  "/guide",
  "/spaces/garden/manage",
  "/spaces/garden/invite",
  "/memo/new",
  "/spaces/garden/cards/new/message",
  "/spaces/garden/cards/new/invitation",
  "/spaces/garden/negotiations/new",
];
for (const theme of ["light", "dark"] as const) {
  test(`v15 页面、图片、文字对比度 ${theme}`, async ({ page }, testInfo) => {
    test.setTimeout(90000);
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    for (const route of routes) {
      await page.goto(route);
      await expect(page.locator("main h1").first()).toBeVisible();
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        route,
      ).toBe(true);
      expect(await page.locator("main").innerText(), route).not.toMatch(
        /\bAI\b/,
      );
      // Trigger lazy loading, including assets below the initial viewport.
      for (const image of await page
        .locator('img[src^="/assets/dogcat/"]:visible')
        .all()) {
        await image.scrollIntoViewIfNeeded();
        await expect
          .poll(() =>
            image.evaluate((el) => (el as HTMLImageElement).naturalWidth),
          )
          .toBeGreaterThan(0);
      }
      const failures = await page.evaluate(() => {
        const rgba = (s: string) => (s.match(/[\d.]+/g) ?? []).map(Number);
        const over = (a: number[], b: number[]) =>
          a
            .slice(0, 3)
            .map((v, i) => v * (a[3] ?? 1) + b[i] * (1 - (a[3] ?? 1)));
        const luminance = (a: number[]) =>
          a
            .slice(0, 3)
            .map((v) => {
              const s = v / 255;
              return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
            })
            .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
        return [
          ...document.querySelectorAll<HTMLElement>("main *, .app-dock a"),
        ].flatMap((el) => {
          if (
            !el.checkVisibility() ||
            el.closest("[disabled]") ||
            ![...el.childNodes].some(
              (n) => n.nodeType === Node.TEXT_NODE && n.textContent?.trim(),
            )
          )
            return [];
          const style = getComputedStyle(el);
          let bg = [255, 255, 255];
          const ancestors: Element[] = [];
          for (let node: Element | null = el; node; node = node.parentElement)
            ancestors.unshift(node);
          for (const node of ancestors)
            bg = over(rgba(getComputedStyle(node).backgroundColor), bg);
          const fg = over(rgba(style.color), bg),
            a = luminance(fg),
            b = luminance(bg);
          const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
          const large =
            parseFloat(style.fontSize) >= 24 ||
            (parseFloat(style.fontSize) >= 18.66 &&
              Number(style.fontWeight) >= 700);
          return ratio + 0.01 < (large ? 3 : 4.5)
            ? [
                `${el.tagName}.${el.className}: ${el.textContent?.trim().slice(0, 32)} = ${ratio.toFixed(2)}`,
              ]
            : [];
        });
      });
      expect(failures, route).toEqual([]);
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({
        path: `docs/screenshots/v15/${testInfo.project.name}-${theme}-${route.replaceAll("/", "_")}.png`,
        fullPage: true,
      });
    }
    expect(errors).toEqual([]);
  });
}

test("13 种情绪可选择，保存后贴纸有对应无障碍名称", async ({ page }) => {
  await page.goto("/spaces/garden/emotions");
  await expect(page.locator(".mood-picker")).toHaveCount(0);
  await page.getByRole("button", { name: /选择狗猫表情/ }).click();
  await expect(page.locator(".mood-picker button")).toHaveCount(13);
  await page.getByRole("button", { name: "惊喜", exact: true }).click();
  await expect(page.locator(".mood-picker")).toHaveCount(0);
  await page.getByLabel("此刻的想法").fill("贴纸回归样例");
  await page.getByRole("button", { name: "保存给自己" }).click();
  await expect(page.locator('.journal-entry img[alt="惊喜"]')).toBeVisible();
  await page.reload();
  await expect(page.locator('.journal-entry img[alt="惊喜"]')).toBeVisible();
});
