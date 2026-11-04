import { test, expect } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const common = {
      relationship_id: "garden",
      kind: "message",
      status: "sent",
      created_at: "2026-11-03T04:00:00Z",
    };
    localStorage.setItem(
      "between-demo-wishes-v1",
      JSON.stringify([
        {
          ...common,
          id: "received-note",
          sender_id: "demo-peer",
          recipient_id: "demo",
          public_content: "谢谢你昨天耐心听我说话。",
        },
        {
          ...common,
          id: "sent-note",
          sender_id: "demo",
          recipient_id: "demo-peer",
          public_content: "发错的测试内容",
        },
      ]),
    );
  });
});

test("收到的心里话只在主动回复时展开输入", async ({ page }, info) => {
  await page.goto("/spaces/garden/cards");
  const card = page.locator(".sent-card");
  await expect(card).toHaveCount(1);
  await expect(card.getByRole("textbox")).toHaveCount(0);
  await expect(
    card
      .locator(".wish-status-side")
      .getByRole("button", { name: "回复", exact: true }),
  ).toBeVisible();
  await expect(card.locator(".wish-single-action")).toHaveCount(0);
  await expect(page.getByText(/心意卡 · 无需确认|小邀请 · 已接受/)).toHaveCount(
    0,
  );
  await page.screenshot({
    path: `docs/audit-assets/2026-11-03-ui/${info.project.name}-received-note.png`,
    fullPage: true,
  });
  await card.getByRole("button", { name: "回复", exact: true }).click();
  await expect(card.getByRole("textbox", { name: "回复心里话" })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await card.getByRole("button", { name: "取消", exact: true }).click();
  await expect(card.getByRole("textbox")).toHaveCount(0);
});

test("确认撤回后直接移除心里话，无需再次删除", async ({ page }) => {
  await page.goto("/spaces/garden/cards?filter=sent");
  await page.getByRole("button", { name: "撤回", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText("从双方列表中移除");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "先不", exact: true })
    .click();
  await expect(page.getByText("发错的测试内容", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "撤回", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText("从双方列表中移除");
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(page.getByText("发错的测试内容", { exact: true })).toHaveCount(
    0,
  );
  await expect(page.locator(".sent-card")).toHaveCount(0);
  expect(
    await page.evaluate(() =>
      JSON.parse(localStorage.getItem("between-demo-wishes-v1")!).some(
        (c: { id: string }) => c.id === "sent-note",
      ),
    ),
  ).toBe(false);
});
