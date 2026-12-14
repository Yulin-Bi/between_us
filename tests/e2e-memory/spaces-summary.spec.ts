import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

test("两张空间卡片共用一次请求，显示各自的提醒", async ({ page }) => {
  await fixture(page);
  const requests: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "OPTIONS") return;
    const name = new URL(req.url()).pathname.split("/").pop() ?? "";
    if (["space_cards", "get_space_summary", "negotiations", "relationship_members"].includes(name))
      requests.push(name);
  });
  await page.goto("/spaces");
  const footer = page.locator(".d1-space-foot");
  await expect(footer).toHaveCount(2);
  await expect(footer.first()).toContainText("1 张心意卡等你回应");
  await expect(footer.last()).toContainText("等待对方加入");
  expect(requests).toEqual(["space_cards"]);
});
