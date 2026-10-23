import { test, expect } from "@playwright/test";

/** Run after npm ci with: npx playwright test e2e/v18-ui.spec.ts */
test("login/register hero and actions have consistent hierarchy", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator(".auth-artscene")).toBeVisible();
  await expect(page.getByRole("button", { name: "忘记密码？" })).toBeVisible();
  await expect(page.getByRole("button", { name: "创建账号" })).toBeVisible();
  const a = await page.getByRole("button", { name: "忘记密码？" }).boundingBox();
  const b = await page.getByRole("button", { name: "创建账号" }).boundingBox();
  expect(a && b && Math.abs(a.y - b.y) <= 14).toBeTruthy();
  await page.getByRole("button", { name: "创建账号" }).click();
  await expect(page).toHaveURL(/\/register$/);
  await expect(page.locator(".auth-artscene img")).toHaveCount(1);
});

test("memo editor keeps only primary save CTA", async ({ page }) => {
  await page.goto("/memo/new");
  await expect(page.getByText("类型", { exact:true })).toBeVisible();
  await expect(page.getByText("记录内容", { exact:true })).toBeVisible();
  await expect(page.getByRole("button", { name: "保存记录" })).toBeVisible();
  await expect(page.getByRole("link", { name: "取消" })).toHaveCount(0);
  await expect(page.getByText("记录事实和待办。狗猫是否分析")).toHaveCount(0);
});

test("cards show two modes without a global agreement link", async ({ page }) => {
  await page.goto("/spaces/garden/cards");
  await expect(page.getByRole("link", { name: /说句心里话/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /发个小邀请/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /查看已达成的共同约定/ })).toHaveCount(0);
});

test("private pages have consistent actions and invite join route", async ({ page }) => {
  await page.goto("/settings/privacy");
  await expect(page.getByRole("heading", { name: "数据管理方式" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "数据授权管理" })).toBeVisible();
  await expect(page.getByRole("button", { name:/退出登录/ })).toBeVisible();
  await page.goto("/join#"+"0".repeat(64));
  await expect(page.getByRole("heading", { name: /有一份邀请/ })).toBeVisible();
});

test("phone widths do not overflow", async ({ page }) => {
  for (const width of [320,375,390,430]) {
    await page.setViewportSize({width,height:844});
    for (const route of ["/login","/register","/spaces","/spaces/garden/cards","/memo/new","/settings/privacy","/join"]) {
      await page.goto(route);
      const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      expect(scrollWidth, `${route} width ${width}`).toBeLessThanOrEqual(width + 1);
    }
  }
});

test("a completed invitation has its own agreement link while pending ones do not", async ({page}) => {
  await page.goto("/login");
  await page.evaluate(() => {
    const fixture = [
      { id:"test-accepted",relationship_id:"garden",sender_id:"demo-peer",recipient_id:"demo",public_content:"周六散步好吗？\n时间：下午",status:"accepted",created_at:new Date().toISOString() },
      { id:"test-pending",relationship_id:"garden",sender_id:"demo-peer",recipient_id:"demo",public_content:"下周见面好吗？",status:"sent",created_at:new Date().toISOString() },
    ];
    localStorage.setItem("between-demo-wishes-v1",JSON.stringify(fixture));
  });
  await page.goto("/spaces/garden/cards?filter=received");
  const accepted = page.locator(".sent-card").filter({hasText:"周六散步好吗？"});
  const pending = page.locator(".sent-card").filter({hasText:"下周见面好吗？"});
  await expect(accepted.getByRole("link",{name:/查看这项共同约定/})).toBeVisible();
  await expect(pending.getByRole("link",{name:/查看这项共同约定/})).toHaveCount(0);
  await expect(pending.getByRole("button",{name:/愿意，一起去/})).toBeVisible();
  await expect(pending.getByRole("button",{name:/换个时间/})).toBeVisible();
  await expect(pending.getByRole("button",{name:/暂不/})).toBeVisible();
});
