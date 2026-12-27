import { expect, test, type Locator, type Page } from "@playwright/test";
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

async function imageFile(locator: Locator) {
  return locator.evaluate(async (image: HTMLImageElement) => {
    await image.decode();
    return new URL(image.currentSrc).pathname.split("/").pop()!;
  });
}

async function expectScene(page: Page, night: boolean, highDpi = false) {
  const scene = page.locator(".auth-artscene > img");
  const name = night ? "night" : "day";
  await expect(scene).toHaveClass(`auth-scene-${name}`);
  const file = await imageFile(scene);
  const logo = await imageFile(page.locator(".auth-brand img"));
  expect(file).toMatch(
    new RegExp(`^auth-scene-${name}-${highDpi ? "" : "480-"}[\\w-]{8}\\.webp$`),
  );
  expect(logo).toMatch(
    new RegExp(
      `^logo-horizontal-${night ? "dark" : "light"}-${highDpi ? 224 : 96}-[\\w-]{8}\\.webp$`,
    ),
  );
  return { file, logo };
}

async function expectMatchingPreload(page: Page) {
  const image = page.locator(".auth-artscene > img");
  const preload = page.locator('link[rel="preload"][as="image"]');
  for (const [attr, target] of [
    ["href", "src"],
    ["imagesrcset", "srcset"],
    ["imagesizes", "sizes"],
  ]) {
    const value = await image.getAttribute(target);
    expect(value).toBeTruthy();
    await expect(preload).toHaveAttribute(attr, value!);
  }
}

test("访客入口仅预加载系统主题的主图，切换外观后再请求另一套", async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: "dark" });
  const { scenes, logos, memberStyles } = trackAssets(page);
  await page.goto("/");
  await expect(page).toHaveURL(/\/welcome$/);
  const dark = await expectScene(page, true);
  await expectMatchingPreload(page);
  expect(scenes).toEqual([dark.file]);
  expect(logos).toEqual([dark.logo]);
  await page.emulateMedia({ colorScheme: "light" });
  const light = await expectScene(page, false);
  expect(scenes).toEqual([dark.file, light.file]);
  expect(logos).toEqual([dark.logo, light.logo]);
  expect(memberStyles).toEqual([]);
});

test("已保存的浅色设置优先于系统深色，注册页不下载夜间图", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript(() =>
    localStorage.setItem("zhijian-appearance", "light"),
  );
  const { scenes, logos, memberStyles } = trackAssets(page);
  await page.goto("/register");
  const light = await expectScene(page, false);
  await expectMatchingPreload(page);
  expect(scenes).toEqual([light.file]);
  expect(logos).toEqual([light.logo]);
  expect(memberStyles).toEqual([]);
});

test("会话恢复及设置页直达不加载访客主图，手动主题在下次进入仍有效", async ({
  page,
}) => {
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
  await page.goto("/guide");
  await expect(page.locator(".guide-dots")).toHaveCSS("display", "flex");
  await expect(page.locator(".guide-page .back svg")).toBeVisible();
  await imageFile(
    page.locator(".d1-guide-card.is-front .d1-guide-visual img").first(),
  );
  expect(scenes).toEqual([]);
  await page.goto("/login");
  const dark = await expectScene(page, true);
  expect(scenes).toEqual([dark.file]);
});

test.describe("高分屏", () => {
  test.use({ deviceScaleFactor: 3 });

  test("重置密码页面按设备像素选图且只下载一次", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light" });
    const { scenes, logos } = trackAssets(page);
    await page.goto("/reset");
    const light = await expectScene(page, false, true);
    await expectMatchingPreload(page);
    expect(scenes).toEqual([light.file]);
    expect(logos).toEqual([light.logo]);
  });

  test("空间使用缩略图，点击头像才加载原图", async ({ page }) => {
    await fixture(page);
    const full: string[] = [];
    page.on("request", (request) => {
      const file = new URL(request.url()).pathname.split("/").pop()!;
      if (/^pastel-01(?:-[\w-]{8})?\.webp$/.test(file)) full.push(file);
    });
    await page.goto("/spaces");
    const cover = page.locator(".d1-avatar-stack img").first();
    expect(await imageFile(cover)).toMatch(/^pastel-01-96-[\w-]{8}\.webp$/);
    await page.goto("/settings/profile");
    const selected = page.getByAltText("已选头像");
    expect(await imageFile(selected)).toMatch(/^pastel-01-192-[\w-]{8}\.webp$/);
    expect(full).toEqual([]);
    await page.getByRole("button", { name: "点击放大查看当前头像" }).click();
    const preview = await imageFile(
      page.locator(".d1-avatar-lightbox-circle img"),
    );
    expect(preview).toMatch(/^pastel-01-[\w-]{8}\.webp$/);
    expect(full).toEqual([preview]);
  });
});
