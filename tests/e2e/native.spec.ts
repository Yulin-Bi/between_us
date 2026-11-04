import { test, expect } from "@playwright/test";
test("减少透明度时导航使用不透明回退", async ({ page, context }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/spaces/garden");
  const session = await context.newCDPSession(page);
  await session.send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-transparency", value: "reduce" }],
  });
  const dock = page.locator("[data-lg-role=dock]");
  await expect(dock).not.toHaveClass(/refractive/);
  await expect(dock).toHaveCSS("backdrop-filter", "none");
  await expect(dock).toBeVisible();
});
test("意愿卡须先预览，演示不伪造回应", async ({ page }) => {
  await page.goto("/spaces/garden");
  await page.getByRole("link", { name: /传达心意/ }).click();
  await page.getByRole("link", { name: /发个小邀请/ }).click();
  await page.getByLabel("想对你说").fill("周末一起喝杯咖啡？");
  await page.getByRole("button", { name: "发出邀请", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("button", { name: "返回修改" }).click();
  await expect(page.locator(".sent-card")).toHaveCount(0);
  await page.getByRole("button", { name: "发出邀请", exact: true }).click();
  await page.getByRole("button", { name: "确认保存演示卡片" }).click();
  await page.getByRole("button", { name: "发出的", exact: true }).click();
  await expect(page.locator(".sent-card")).toHaveCount(1);
  await page.reload();
  await page.getByRole("button", { name: "发出的", exact: true }).click();
  await expect(page.getByText("等待对方", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "愿意，成为约定" }),
  ).toHaveCount(0);
  await page.locator(".sent-card").getByRole("button", { name: "撤回", exact: true }).click();
  await page.getByRole("dialog").getByRole("button",{name:"确认",exact:true}).click();
  await expect(page.getByText("已撤回", { exact: true })).toBeVisible();
});
for (const colorScheme of ["light", "dark"] as const)
  for (const width of [390, 768, 1440])
    test(`原生式导航 ${colorScheme} ${width}`, async ({ page }, info) => {
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/spaces/garden");
      await expect(
        page.getByRole("heading", { name: "我们的小花园" }),
      ).toBeVisible();
      await page.screenshot({
        path: info.outputPath(`native-${colorScheme}-${width}.png`),
        fullPage: true,
      });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      if (width < 700) {
        const dock = page.locator("[data-lg-role=dock]");
        await expect(dock).toBeVisible();
        const r = await dock.boundingBox();
        expect(Math.abs(r!.x + r!.width / 2 - width / 2)).toBeLessThan(1);
        for (const a of await dock.locator("a").all()) {
          const box = await a.boundingBox();
          expect(box!.width).toBeGreaterThanOrEqual(44);
          expect(box!.height).toBeGreaterThanOrEqual(44);
        }
      }
      expect(errors).toEqual([]);
    });
test("键盘关闭创建面板与大字不溢出", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/spaces");
  await page.getByRole("button", { name: "新的空间", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).not.toBeVisible();
  await page.evaluate(() => {
    document.documentElement.style.fontSize = "34px";
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
