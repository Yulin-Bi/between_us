import { expect, test, type Page } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

function trackAssets(page: Page) {
  const scenes: string[] = [];
  const logos: string[] = [];
  const memberStyles: string[] = [];
  page.on("request", (request) => {
    const file = new URL(request.url()).pathname.split("/").pop() ?? "";
    if (file.startsWith("auth-scene-")) scenes.push(file);
    if (file.startsWith("logo-horizontal-")) logos.push(file);
    if (/^member(?:-[\w-]+)?\.css$/.test(file)) memberStyles.push(file);
  });
  return { scenes, logos, memberStyles };
}

async function expectScene(page: Page, night: boolean) {
  const scene = page.locator(".auth-artscene > img");
  const name = night ? "night" : "day";
  await expect(scene).toHaveAttribute("src", `/assets/dogcat/scenes/auth-scene-${name}.webp`);
  await expect(page.locator(".auth-brand img")).toHaveAttribute(
    "src",
    `/assets/brand/logo/logo-horizontal-${night ? "dark" : "light"}.webp`,
  );
  await page.locator(".auth-artscene img").evaluateAll(async (images) => {
    await Promise.all(images.map((image) => (image as HTMLImageElement).decode()));
  });
}

test("访客入口仅预加载系统主题的主图，切换外观后再请求另一套", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  const { scenes, logos, memberStyles } = trackAssets(page);
  await page.goto("/");
  await expect(page).toHaveURL(/\/welcome$/);
  await expectScene(page, true);
  await expect(page.locator('link[rel="preload"][as="image"]')).toHaveAttribute(
    "href", /auth-scene-night\.webp$/,
  );
  expect(scenes).toEqual(["auth-scene-night.webp"]);
  expect(logos).toEqual(["logo-horizontal-dark.webp"]);
  await page.emulateMedia({ colorScheme: "light" });
  await expectScene(page, false);
  expect(scenes).toEqual(["auth-scene-night.webp", "auth-scene-day.webp"]);
  expect(logos).toEqual(["logo-horizontal-dark.webp", "logo-horizontal-light.webp"]);
  expect(memberStyles).toEqual([]);
});

test("已保存的浅色设置优先于系统深色，注册页不下载夜间图", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript(() => localStorage.setItem("zhijian-appearance", "light"));
  const { scenes, logos, memberStyles } = trackAssets(page);
  await page.goto("/register");
  await expectScene(page, false);
  expect(scenes).toEqual(["auth-scene-day.webp"]);
  expect(logos).toEqual(["logo-horizontal-light.webp"]);
  expect(memberStyles).toEqual([]);
});

test("会话恢复及设置页直达不加载访客主图，手动主题在下次进入仍有效", async ({ page }) => {
  await fixture(page);
  await page.emulateMedia({ colorScheme: "light" });
  const { scenes, memberStyles } = trackAssets(page);
  await page.goto("/");
  await expect(page).toHaveURL(/\/spaces$/);
  await expect(page.getByRole("heading", { name: "关系空间" })).toBeVisible();
  await expect.poll(() => memberStyles.length).toBeGreaterThan(0);
  await page.goto("/settings");
  await page.getByRole("switch", { name: "夜间模式" }).check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(scenes).toEqual([]);
  await page.goto("/login");
  await expectScene(page, true);
  expect(scenes).toEqual(["auth-scene-night.webp"]);
});
