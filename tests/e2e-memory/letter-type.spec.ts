import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

const review = {
  id: "60000000-0000-4000-8000-000000000001",
  scope: "memo",
  title: "这一周，你把生活过得很具体",
  summary:
    "这一周你记下了很多小事：买菜、修灯、给朋友回信。它们看起来零散，但都指向同一件事——你在认真照顾自己的日常。",
  advice: "下周可以给自己留一个没有安排的晚上。",
  source_count: 4,
  period_start: "2026-10-27T00:00:00Z",
  period_end: "2026-11-03T00:00:00Z",
  created_at: "2026-11-03T12:00:00Z",
};

test("信件正文与收尾段同字号", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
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
    if (name === "personal_reviews")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-0/1" },
        body: JSON.stringify([review]),
      });
    if (name === "ai_permissions")
      return route.fulfill({
        status: 200,
        headers: { ...headers, "content-range": "0-0/1" },
        body: JSON.stringify([
          {
            scope: "memo",
            enabled: true,
            auto_enabled: true,
            cadence_days: 7,
            version: 1,
            next_run_at: "2026-11-10T12:00:00Z",
          },
        ]),
      });
    return route.fallback();
  });
  await page.goto("/settings/reviews/memo");
  const postcard = page.locator(".review-postcard.first-letter").first();
  await expect(postcard).toBeVisible();
  const sizes = await page.evaluate(() => {
    const summary = document.querySelector(".first-letter .review-summary");
    const note = document.querySelector(".first-letter .first-letter-note");
    return {
      summary: summary ? getComputedStyle(summary).fontSize : null,
      note: note ? getComputedStyle(note).fontSize : null,
    };
  });
  // 正文与收尾段是同一封信，字号必须一致。
  expect(sizes.summary).toBe("15px");
  expect(sizes.note).toBe("15px");
  // 文楷按需加载：信纸渲染时字体声明必须已经在文档里，否则会掉回系统字体。
  const fontDeclared = await page.evaluate(() =>
    [...document.styleSheets].some((sheet) => {
      try {
        return [...sheet.cssRules].some(
          (rule) =>
            rule instanceof CSSFontFaceRule &&
            rule.style.fontFamily.includes("LXGW"),
        );
      } catch {
        return false;
      }
    }),
  );
  expect(fontDeclared).toBe(true);
});
