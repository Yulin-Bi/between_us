import { test, expect, type Page } from "@playwright/test";
test("品牌升级后三页真实操作：创建、邀请、卡片与约定概览", async ({ browser }) => {
  const contexts = await Promise.all([browser.newContext(), browser.newContext()]);
  const [a, b] = await Promise.all(contexts.map(c => c.newPage()));
  const login = async (page: Page, label: string) => {
    await page.goto("/welcome");
    await page.getByLabel("邮箱", { exact: true }).fill(process.env[`E2E_${label}_EMAIL`]!);
    await page.getByLabel("密码", { exact: true }).fill(process.env[`E2E_${label}_PASSWORD`]!);
    await page.getByRole("button", { name: "登录", exact: true }).click();
    await expect(page).toHaveURL(/\/spaces$/);
  };
  try {
    await login(a, "A"); await login(b, "B");
    const name = "验收-品牌-" + Date.now();
    await a.getByRole("button", { name: "新的空间", exact: true }).click();
    await a.getByLabel("空间名称").fill(name);
    await a.getByRole("button", { name: "创建空间", exact: true }).click();
    await a.getByRole("link", { name: new RegExp(name) }).click();
    await expect(a.getByText("只有我 · 可邀请一人", { exact: true })).toBeVisible();
    await a.getByText("邀请与空间设置", { exact: true }).click();
    await a.getByRole("button", { name: "生成一次性邀请", exact: true }).click();
    await b.goto(await a.getByLabel("复制链接并自行发送给对方").inputValue());
    await b.getByRole("button", { name: "我愿意加入这个空间" }).click();
    await expect(b.getByText("我与对方 · 两人已加入", { exact: true })).toBeVisible();
    const home = b.url();
    await a.goto(home + "/cards"); await b.goto(home + "/cards");
    await a.getByRole("button", { name: /一起计划/ }).click();
    const content = "品牌验收：周末一起散步，时间待商量。";
    await a.getByLabel("想对你说", { exact: true }).fill(content);
    await expect(a.locator(".card-preview-panel .postcard-message")).toHaveText(content);
    await a.getByRole("button", { name: "预览意愿卡" }).click();
    await expect(a.getByRole("dialog").getByText(new RegExp(name))).toBeVisible();
    await a.getByRole("button", { name: "确认并发送给对方" }).click();
    await expect(a.getByRole("dialog")).not.toBeVisible();
    await expect(b.locator(".sent-card .postcard-message")).toHaveText(content, { timeout: 20000 });
    await b.getByRole("button", { name: "愿意，成为约定" }).click();
    await expect(b.getByText("已成为共同约定", { exact: true })).toBeVisible();
    await a.goto(home);
    await expect(a.locator(".agreement-overview li")).toHaveCount(1);
    await expect(a.locator(".agreement-overview li")).toHaveText(content);
    await expect(a.getByText("我与对方 · 两人已加入", { exact: true })).toBeVisible();
  } finally { await Promise.all(contexts.map(c => c.close())); }
});
