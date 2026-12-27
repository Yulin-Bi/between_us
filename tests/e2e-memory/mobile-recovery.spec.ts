import { test, expect, type Page } from "@playwright/test";
import { fixture, owner } from "../e2e-shared/memory-fixture";

const settingsModule =
  /\/(features\/auth\/pages\.tsx|assets\/pages-[\w-]+\.js)(\?|$)/;

async function start(page: Page) {
  await fixture(page);
  await page.route("**/auth/v1/user", (route) =>
    route.fulfill({
      headers: {
        "access-control-allow-origin": "*",
        "access-control-allow-headers": "*",
      },
      json: {
        id: owner,
        role: "authenticated",
        app_metadata: {},
        user_metadata: {},
      },
    }),
  );
  await page.goto("/spaces");
  await expect(page.locator(".d1-create-space-tile")).toBeVisible();
  await page.evaluate(() => {
    document.documentElement.dataset.firstLoad = "yes";
  });
}

test("网络抖动只补读一次偏好状态，后台联网回到前台仍会复核", async ({
  page,
}) => {
  let reads = 0;
  page.on("response", (response) => {
    if (
      response.url().endsWith("/rpc/personal_memory_state") &&
      response.request().method() === "POST" &&
      response.ok()
    )
      reads++;
  });
  await start(page);
  await expect.poll(() => reads).toBe(1);
  await page.evaluate(async () => {
    for (let i = 0; i < 10; i++) {
      window.dispatchEvent(new Event("offline"));
      window.dispatchEvent(new Event("online"));
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
  });
  await expect.poll(() => reads).toBe(2);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", {
      configurable: true,
      value: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("offline"));
    window.dispatchEvent(new Event("online"));
  });
  await page.waitForTimeout(600);
  expect(reads).toBe(2);
  await page.evaluate(() => {
    Reflect.deleteProperty(document, "hidden");
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => reads).toBe(3);
});

test("断网进入新页面，恢复网络后原地打开，无需整页刷新", async ({ page }) => {
  await start(page);
  await page.context().setOffline(true);
  await page.locator('a[href="/settings"]').last().click();
  await expect(page.getByText("这个页面还没加载")).toBeVisible();
  await page.context().setOffline(false);
  await expect(page.locator(".profile-summary-card")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-first-load", "yes");
  await page.context().setOffline(true);
  await page.goBack();
  await expect(page.locator(".d1-create-space-tile")).toBeVisible();
});

test("离开等待中的页面后，恢复网络不再打开该页面", async ({ page }) => {
  await start(page);
  let requested = false;
  page.on("request", (request) => {
    if (settingsModule.test(request.url())) requested = true;
  });
  await page.context().setOffline(true);
  await page.locator('a[href="/settings"]').last().click();
  await expect(page.getByText("这个页面还没加载")).toBeVisible();
  await page.goBack();
  await page.context().setOffline(false);
  await expect(page.locator(".d1-create-space-tile")).toBeVisible();
  await page.waitForTimeout(600);
  await expect(page).toHaveURL(/\/spaces$/);
  expect(requested).toBe(false);
});

test("在线时分包加载失败，系统返回键仍可恢复上一页", async ({ page }) => {
  await start(page);
  await page.route(settingsModule, (route) => route.abort());
  await page.locator('a[href="/settings"]').last().click();
  await expect(page.getByText("页面遇到一点小波动")).toBeVisible();
  await page.goBack();
  await expect(page.locator(".d1-create-space-tile")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-first-load", "yes");
});
