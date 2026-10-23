import { test, expect } from "@playwright/test";

test("日记编辑聚焦、取消不修改原文、保存保持空间隔离", async ({ page }) => {
  await page.goto("/spaces/garden/notes");
  await page
    .getByLabel("此刻的想法", { exact: true })
    .fill("评审验收：原始日记");
  await page.getByRole("button", { name: "保存给自己" }).click();
  const entry = page
    .locator(".journal-entry")
    .filter({ hasText: "评审验收：原始日记" });
  await entry.getByRole("button", { name: "编辑", exact: true }).click();
  await expect(page.getByLabel("此刻的想法", { exact: true })).toBeFocused();
  await page.getByLabel("此刻的想法", { exact: true }).fill("不应保存的修改");
  await page.getByRole("button", { name: "取消修改" }).click();
  await expect(entry).toContainText("评审验收：原始日记");
  await expect(page.getByLabel("此刻的想法", { exact: true })).toHaveValue("");
  await entry.getByRole("button", { name: "编辑", exact: true }).click();
  await page
    .getByLabel("此刻的想法", { exact: true })
    .fill("评审验收：已修改日记");
  await page.getByRole("button", { name: "保存修改" }).click();
  await page.reload();
  await expect(page.locator(".journal-entry")).toContainText(
    "评审验收：已修改日记",
  );
  await page.goto("/spaces/home/notes");
  await expect(page.locator(".journal-entry")).toHaveCount(0);
});

test("邀请确认与实际正文一致，筛选为空有提示", async ({ page }) => {
  await page.goto("/spaces/garden/cards/new/invitation");
  await page.getByLabel("想对你说", { exact: true }).fill("周末一起讨论安排");
  await page.getByRole("button", { name: "发出邀请", exact: true }).click();
  await expect(
    page.getByRole("dialog").getByRole("heading", { name: "确认发送邀请" }),
  ).toBeVisible();
  await expect(page.getByRole("dialog").locator(".postcard")).toHaveClass(
    /plan/,
  );
  await page.getByRole("button", { name: "确认保存演示卡片" }).click();
  await page.getByRole("button", { name: "收到的", exact: true }).click();
  await expect(page.getByText("还没有收到卡片", { exact: true })).toBeVisible();
  await expect(page.locator(".sent-card")).toHaveCount(0);
});

test("展开邀请后插画加载，协商标识不模拟双方授权", async ({ page }) => {
  await page.goto("/spaces/garden/invite");
  const invitation = page.locator(".invite-panel img");
  await invitation.scrollIntoViewIfNeeded();
  await expect
    .poll(() =>
      invitation.evaluate((image) => (image as HTMLImageElement).naturalWidth),
    )
    .toBeGreaterThan(0);
  await page.goto("/spaces/garden/negotiations/new");
  await page.getByLabel("商量的主题").fill("评审协商测试");
  await page.getByRole("button", { name: "发起议题" }).click();
  await page.getByRole("link", { name: /评审协商测试/ }).click();
  await expect(page.locator('[aria-current="step"]')).toHaveText(/邀请参与/);
  await expect(
    page.getByRole("button", { name: "确认本次授权（演示）" }),
  ).toBeDisabled();
  await page.getByLabel("我的授权摘要").fill("希望周末一起商量安排");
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

for (const width of [320, 375, 390, 430, 1440])
  for (const colorScheme of ["light", "dark"] as const) {
    test(`内页 ${width} ${colorScheme}`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({
        colorScheme,
        reducedMotion: "reduce",
        contrast: "more",
      });
      const failures: string[] = [];
      page.on("pageerror", (error) => failures.push(error.message));
      page.on("response", (response) => {
        if (response.status() === 404)
          failures.push("404 " + new URL(response.url()).pathname);
      });
      for (const [name, path] of Object.entries({
        journal: "/spaces/garden/notes",
        assistant: "/spaces/garden/assistant",
        negotiation: "/spaces/garden/negotiations",
        agreements: "/spaces/garden/tasks",
        welcome: "/welcome",
        invitation: "/join",
      })) {
        await page.goto(path);
        await expect(page.locator("h1")).toBeVisible();
        await expect
          .poll(() =>
            page
              .locator('img[src^="/assets/brand/"]')
              .evaluateAll((images) =>
                images.every(
                  (image) =>
                    (image as HTMLImageElement).complete &&
                    (image as HTMLImageElement).naturalWidth > 0,
                ),
              ),
          )
          .toBe(true);
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        ).toBe(true);
        if ([390, 1440].includes(width))
          await page.screenshot({
            path: `docs/screenshots/review-v3/${name}-${width}-${colorScheme}-${testInfo.project.name}.png`,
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
      expect(failures).toEqual([]);
    });
  }
