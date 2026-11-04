import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

/** 空间封面页脚同时展示「待回应的卡片」与「进行中的约定」，两者不能重复同一句。 */
test("空间封面页脚不重复待回应文案", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await fixture(page);
  await page.route("http://127.0.0.1:54321/**", async (route) => {
    const url = new URL(route.request().url());
    const name = url.pathname.split("/").pop();
    const headers = {
      "access-control-allow-origin": "*",
      "access-control-expose-headers": "content-range",
      "content-type": "application/json",
    };
    if (route.request().method() === "OPTIONS")
      return route.fulfill({ status: 204, headers });
    if (name === "relationship_members")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-1/2" },
        body: JSON.stringify([{ user_id: "a" }, { user_id: "b" }]),
      });
    if (name === "shared_tasks")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-0/1" },
        body: JSON.stringify([{ id: "t1", title: "一起买菜" }]),
      });
    if (name === "lightweight_agreements")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-0/1" },
        body: JSON.stringify([{ id: "a1", title: "睡前聊十分钟" }]),
      });
    if (name === "relationship_wish_cards")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-0/1" },
        body: JSON.stringify([]),
      });
    return route.fallback();
  });
  await page.goto("/spaces");
  const footer = page.locator(".cover-footer").first();
  await expect(footer).toBeVisible();
  // 概览是二次请求，先等它落地，避免在「读取中…」时断言。
  await expect(footer).toContainText("张卡片待回应");
  const text = (await footer.innerText()).replace(/\s+/g, " ").trim();
  expect(text).toContain("张卡片待回应");
  expect(text.split("待回应").length - 1).toBe(1);
  expect(text).toContain("件约定进行中");
  // 两项指标之间要有「·」衔接，而不是被 space-between 推到两端。
  const separator = await page
    .locator(".cover-footer-more")
    .first()
    .evaluate((el) => getComputedStyle(el, "::before").content);
  expect(separator).toContain("·");
});
