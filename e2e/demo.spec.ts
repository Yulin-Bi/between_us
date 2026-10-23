import { test, expect } from "@playwright/test";
test("演示笔记持久化、空间隔离、不伪造另一方授权", async ({ page }) => {
  await page.goto("/spaces");
  await expect(page.getByText("DEMO MODE", { exact: false })).toBeVisible();
  await page.getByRole("link", { name: /我们的小花园/ }).click();
  await page.locator(".journal-door").click();
  await page.getByLabel("此刻的想法").fill("只留在花园的演示记录");
  await page.getByRole("button", { name: "保存给自己" }).click();
  await page.reload();
  await expect(
    page.getByText("只留在花园的演示记录", { exact: true }),
  ).toBeVisible();
  await page.goto("/spaces/home/notes");
  await expect(
    page.getByText("只留在花园的演示记录", { exact: true }),
  ).toHaveCount(0);
  await page.goto("/spaces/garden/negotiations/new");
  await page.getByLabel("商量的主题").fill("周末安排");
  await page.getByRole("button", { name: "发起议题" }).click();
  await page.getByRole("link", { name: /周末安排/ }).click();
  await page.getByLabel("我的授权摘要").fill("希望留一点休息时间");
  await expect(
    page.getByRole("button", { name: "确认本次授权（演示）" }),
  ).toBeDisabled();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "确认本次授权（演示）" }).click();
  await expect(
    page.getByText("等待另一方明确授权。Demo 不会代替对方同意。"),
  ).toBeVisible();
  await page.getByRole("button", { name: "撤销我的授权" }).click();
  await expect(
    page.getByRole("button", { name: "确认本次授权（演示）" }),
  ).toBeDisabled();
});
for (const width of [375, 390, 768, 1440])
  test(`空间页 ${width}px 无横向溢出`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/spaces");
    await page.screenshot({
      path: `test-results/spaces-${width}.png`,
      fullPage: true,
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true);
  });
