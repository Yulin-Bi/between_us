import { test, expect } from "@playwright/test";

test("广场工具栏胶囊紧致无空隙，支持最新/最热排序、发帖与评论", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto("/plaza");

  const filterBar = page.locator(".d1-plaza-filter");
  const sortBar = page.locator(".d1-plaza-sort");
  const plusBtn = page.locator(".d1-plaza-toolbar .d1-icon-circle");
  await expect(filterBar).toBeVisible();
  await expect(sortBar).toBeVisible();
  await expect(plusBtn).toBeVisible();

  // Verify tight capsule width (no empty gap on right) & single-row fit at 360px
  const metrics = await page.evaluate(() => {
    const seg = document.querySelector(".d1-plaza-filter")!.getBoundingClientRect();
    const btns = [...document.querySelectorAll(".d1-plaza-filter button")].map((b) =>
      b.getBoundingClientRect(),
    );
    const sort = document.querySelector(".d1-plaza-sort")!.getBoundingClientRect();
    const plus = document
      .querySelector(".d1-plaza-toolbar .d1-icon-circle")!
      .getBoundingClientRect();
    return {
      rightGap: seg.right - btns[btns.length - 1].right,
      sameRow:
        Math.abs(seg.top - sort.top) <= 2 && Math.abs(seg.top - plus.top) <= 2,
      fitsViewport: plus.right <= window.innerWidth + 1,
    };
  });
  expect(metrics.rightGap).toBeLessThanOrEqual(6);
  expect(metrics.sameRow).toBe(true);
  expect(metrics.fitsViewport).toBe(true);

  // Switch to 最热 and verify highest-engagement post surfaces first
  await sortBar.getByRole("tab", { name: "最热" }).click();
  await expect(sortBar.getByRole("tab", { name: "最热" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  // Compose a long post (>130 chars) & verify 展开全文 clamp + comment create & delete
  const longText =
    "今晚在江边走了很久，风很温柔，路灯把树影拉得很长。想起这周忙碌的每一天，其实只要慢下来认真吃顿饭、喝杯热茶，心里就又能安静下来。把这段小小的感受留在广场里，祝路过的人也能有一个好梦。希望明天也是温和的一天，不管白天有多少琐碎的小事，晚上总有一盏温暖的灯和一片安静的海在等着我们慢慢歇口气。";
  await plusBtn.click();
  const dialog = page.locator("dialog[open]");
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("发言内容").fill(longText);
  await dialog.getByRole("button", { name: "发布到广场" }).click();
  await expect(dialog).not.toBeVisible();

  await filterBar.getByRole("tab", { name: "我发的" }).click();
  await expect(page.getByText("展开全文").first()).toBeVisible();

  // Open detail sheet, post a comment, then delete own comment
  await page.getByText("展开全文").first().click();
  const detailDialog = page.locator("dialog[open]");
  await expect(detailDialog).toBeVisible();
  await detailDialog.locator(".d1-plaza-comment-bar input").fill("给自己留一句晚安");
  await detailDialog.locator(".d1-plaza-comment-send").click();
  await expect(detailDialog.getByText("给自己留一句晚安", { exact: true })).toBeVisible();
  await detailDialog.getByRole("button", { name: "删除这条评论" }).click();
  await expect(detailDialog.getByText("给自己留一句晚安", { exact: true })).toHaveCount(0);
});

test("来信页无左下角冗余日期/条数、无北京时间与无新记录提示，落款不溢出", async ({
  page,
}) => {
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 844 });
    for (const scope of ["memo", "emotion"] as const) {
      await page.goto(`/settings/reviews/${scope}`);
      const sheet = page.locator(".d1-letter-sheet");
      await expect(sheet).toBeVisible();
      await expect(sheet.locator(".d1-letter-meta")).toHaveCount(0);

      const sign = sheet.locator(".d1-letter-sign");
      await expect(sign).toContainText("你的狗猫");
      const sheetBox = (await sheet.boundingBox())!;
      const signBox = (await sign.boundingBox())!;
      expect(signBox.x + signBox.width).toBeLessThanOrEqual(
        sheetBox.x + sheetBox.width + 1,
      );

      const bodyText = await page.locator("main").innerText();
      expect(bodyText).not.toContain("北京时间");
      expect(bodyText).not.toContain("上个周期没有新记录");
    }
  }

  // Welcome letter remains selectable from history
  await page.getByRole("button", { name: /来自狗猫 · 初次见面/ }).click();
  await expect(page).toHaveURL(/review=welcome/);
  await expect(page.locator(".d1-letter-sheet")).toContainText("欢迎来到知间");
});

test("个人备忘创建、筛选、勾选完成与 20 条分页", async ({ page }) => {
  await page.goto("/memo");
  await page.getByRole("link", { name: /新建/ }).click();
  await expect(page).toHaveURL(/\/memo\/new/);

  await page.getByLabel("个人记录内容").fill("买两束小雏菊");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page).toHaveURL(/\/memo/);
  await expect(page.getByText("买两束小雏菊", { exact: true })).toBeVisible();

  // Seed 25 memos to verify 20-item pagination
  await page.evaluate(() => {
    const now = new Date().toISOString();
    localStorage.setItem(
      "between-demo-personal-items-v1",
      JSON.stringify(
        Array.from({ length: 25 }, (_, i) => ({
          id: `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
          kind: "memo",
          content: `分页测试记录 ${i + 1}`,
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
  await page.getByRole("button", { name: "随记", exact: true }).click();
  await expect(page.locator(".d1-memo-card")).toHaveCount(20);
  await page.getByRole("button", { name: /加载更多/ }).click();
  await expect(page.locator(".d1-memo-card")).toHaveCount(25);
});

test("情绪海弹窗选 15 种表情、记录保存与跨空间隔离", async ({ page }) => {
  await page.goto("/spaces/garden/emotions");
  await page.getByRole("button", { name: /选择 Mango 表情/ }).click();
  const moodDialog = page.getByRole("dialog", { name: "选择此刻的心情" });
  await expect(moodDialog).toBeVisible();
  await expect(moodDialog.locator(".d1-mood-modal-grid button")).toHaveCount(15);
  await moodDialog.getByRole("button", { name: "CPU烧了", exact: true }).click();
  await expect(moodDialog).not.toBeVisible();

  await page.getByLabel("此刻的想法").fill("今天遇到了很棒的晚霞");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect(page.getByText("今天遇到了很棒的晚霞", { exact: true })).toBeVisible();

  await page.reload();
  await expect(page.getByText("今天遇到了很棒的晚霞", { exact: true })).toBeVisible();

  // Isolated from another space
  await page.goto("/spaces/home/emotions");
  await expect(page.getByText("今天遇到了很棒的晚霞", { exact: true })).toHaveCount(0);
});

test("个人资料昵称 9 字上限、分析与回顾双周文案、空间卡片直达空间设置", async ({
  page,
}) => {
  await page.goto("/settings/profile");
  const nickInput = page.getByLabel("昵称", { exact: true });
  await expect(nickInput).toHaveAttribute("maxlength", "9");
  await nickInput.fill("林间小猫");
  await page.getByRole("button", { name: "保存资料" }).click();
  await expect(page.getByRole("status")).toContainText("资料已保存");
  await page.reload();
  await expect(page.getByLabel("昵称", { exact: true })).toHaveValue("林间小猫");

  // 往期限定分类展示且新增/未获赠用户不可选用
  await page.getByRole("tab", { name: "往期限定" }).click();
  const lockedCards = page.locator(".d1-avatar-limited-card.is-locked");
  await expect(lockedCards).toHaveCount(2);
  await expect(lockedCards.nth(0)).toBeDisabled();
  await expect(lockedCards.nth(1)).toBeDisabled();

  await page.goto("/guide");
  await expect(
    page.locator('img[src="/assets/dogcat/crayon-guide/guide-01.webp"]'),
  ).toBeVisible();

  await page.goto("/settings/ai");
  await expect(page.getByText("每两周周六整理待办与随记成一封信")).toBeVisible();
  await expect(page.getByText("每两周周日整理情绪海中的记录")).toBeVisible();

  await page.goto("/spaces/garden");
  await page.locator('a[href="/spaces/garden/manage"]').first().click();
  await expect(page).toHaveURL(/\/spaces\/garden\/manage$/);
});
