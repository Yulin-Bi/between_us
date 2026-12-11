import { test, expect } from "@playwright/test";
test("全局导航固定，备忘按筛选新增，资料持久化", async ({ page }, info) => {
  for (const path of [
    "/spaces",
    "/spaces/garden",
    "/spaces/garden/emotions",
    "/spaces/garden/negotiations",
    "/spaces/garden/tasks",
    "/memo",
    "/settings",
  ]) {
    await page.goto(path);
    await expect(page.locator(".app-dock a")).toHaveText([
      "关系空间",
      "个人备忘",
      "我的",
    ]);
    await expect(page.locator(".app-dock a.active")).toHaveCount(1);
  }
  await page.goto("/memo");
  await page.getByRole("button", { name: "随记", exact: true }).click();
  await page.getByRole("link", { name: "新建", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "随记", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.getByLabel("个人记录内容").fill("筛选随记后新增");
  await page.getByRole("button", { name: "保存记录" }).click();
  await expect(page.locator(".personal-record")).toContainText(
    "筛选随记后新增",
  );
  await page.getByRole("button", { name: "待办", exact: true }).click();
  await page.getByRole("link", { name: "新建", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "待办", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.locator(".app-main").getByRole("link", { name: "个人备忘", exact: true }).click();
  await page.goto("/settings");
  await page.locator('a[href="/settings/profile"]').click();
  await page.getByLabel("昵称", { exact: true }).fill("林间的小猫");
  await page.getByRole("button", { name: "头像 3", exact: true }).click();
  const avatarSource = await page.getByRole("button", { name: "头像 3", exact: true }).locator("img").getAttribute("src");
  await page.getByRole("button", { name: "保存资料" }).click();
  await expect(page.getByRole("status")).toContainText("资料已保存");
  await page.reload();
  await expect(page.getByRole("heading", { name: "林间的小猫" })).toBeVisible();
  await expect(page.locator(".cartoon-avatar img")).toHaveAttribute("src", avatarSource!);
  await expect(page.getByRole("switch")).toHaveCount(0);
  for (const width of [320, 390, 1440])
    for (const colorScheme of ["light", "dark"] as const) {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      if (width === 390)
        await page.screenshot({
          path: info.outputPath(`profile-${colorScheme}.png`),
          fullPage: true,
        });
    }
});
