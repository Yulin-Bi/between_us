import { test, expect } from "@playwright/test";
test("个人备忘创建、完成、编辑、分页与删除", async ({ page }) => {
  await page.goto("/memo");
  await page.getByRole("link", { name: "新建", exact: true }).click();
  await expect(page).toHaveURL(/\/memo\/new/);
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await page.getByLabel("个人记录内容").fill("个人待办验收");
  await page.getByRole("button", { name: "保存记录" }).click();
  const row = page
    .locator(".personal-record")
    .filter({ hasText: "个人待办验收" });
  await expect(row).toBeVisible();
  await row.getByRole("checkbox").check();
  await expect(row.getByRole("checkbox")).toBeChecked();
  await row.getByRole("link", { name: "编辑" }).click();
  await page.getByRole("button", { name: "随记", exact: true }).click();
  await page.getByRole("button", { name: "保存修改" }).click();
  await page.reload();
  await expect(row.getByRole("checkbox")).toHaveCount(0);
  await page.getByRole("button", { name: "待办", exact: true }).click();
  await expect(page.locator(".personal-record")).toHaveCount(0);
  await page.getByRole("button", { name: "随记", exact: true }).click();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "删除" }).click();
  await page.getByRole("dialog").getByRole("button",{name:"先不",exact:true}).click();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "删除" }).click();
  await page.getByRole("dialog").getByRole("button",{name:"确认",exact:true}).click();
  await expect(row).toHaveCount(0);
  await page.evaluate(() => {
    const now = new Date().toISOString();
    localStorage.setItem(
      "between-demo-personal-items-v1",
      JSON.stringify(
        Array.from({ length: 25 }, (_, i) => ({
          id: crypto.randomUUID(),
          kind: "memo",
          content: `分页 ${i}`,
          due_at: null,
          completed_at: null,
          ai_opt_in: false,
          created_at: now,
          updated_at: now,
        })),
      ),
    );
  });
  await page.reload();
  await expect(page.locator(".personal-record")).toHaveCount(20);
  await page.getByRole("button", { name: "加载更多" }).click();
  await expect(page.locator(".personal-record")).toHaveCount(25);
});
test("旧笔记兼容情绪海与协商所属空间导航", async ({ page }) => {
  await page.goto("/spaces/garden/notes");
  await page.getByLabel("此刻的想法", { exact: true }).fill("旧入口写入的心情");
  await page.getByRole("button", { name: /选择 Mango 表情/ }).click();
  await page.getByRole("button", { name: "期待", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "选择 Mango 表情：期待" }),
  ).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "保存给自己" }).click();
  await page.goto("/spaces/garden/emotions");
  await expect(page.locator(".journal-entry")).toContainText(
    "旧入口写入的心情",
  );
  await expect(page.locator('.journal-entry img[alt="期待"]')).toBeVisible();
  await page.goto("/spaces/home/emotions");
  await expect(page.locator(".journal-entry")).toHaveCount(0);
  await page.goto("/spaces/garden/negotiations/new");
  await page.getByLabel("商量的主题").fill("空间导航测试");
  await page.getByRole("button", { name: "发起议题" }).click();
  await page.getByRole("link", { name: /空间导航测试/ }).click();
  await expect(
    page.locator(".app-dock a").filter({ hasText: "关系空间" }),
  ).toHaveClass(/active/);
  await expect(page.locator(".app-dock a")).toHaveCount(3);
  await page.goto("/settings/ai");
  // 演示模式：偏好分析可交互；来源分析（随记/情绪）与自动回顾默认开启且不可操作。
  await expect(page.getByRole("switch")).toHaveCount(5);
  for (const name of [
    "随记中的目标与偏好",
    "近期情绪模式",
    "最近生活",
    "情绪回顾",
  ]) {
    await expect(page.getByRole("switch", { name })).toBeChecked();
    await expect(page.getByRole("switch", { name })).toBeDisabled();
  }
  await expect(
    page.getByRole("switch", { name: "允许分析你的个人偏好" }),
  ).toBeChecked();
  await expect(
    page.getByRole("switch", { name: "允许分析你的个人偏好" }),
  ).toBeEnabled();
});
for (const width of [320, 375, 390, 430, 1440])
  for (const colorScheme of ["light", "dark"] as const)
    test(`个人中心 ${width} ${colorScheme}`, async ({ page }, info) => {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ colorScheme });
      for (const [name, path] of Object.entries({
        memo: "/memo",
        emotions: "/spaces/garden/emotions",
        permissions: "/settings/ai",
      })) {
        await page.goto(path);
        await expect(page.locator("h1")).toBeVisible();
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        ).toBe(true);
        if (width === 390)
          await page.screenshot({
            path: `docs/screenshots/personal-hub/${name}-${colorScheme}-${info.project.name}.png`,
            fullPage: true,
          });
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
