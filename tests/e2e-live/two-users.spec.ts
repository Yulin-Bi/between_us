import { test, expect, type Page } from "@playwright/test";
import { createClient } from "@supabase/supabase-js";
import { agentPost } from "./agent-post";
function required(name: string) {
  const value = process.env[name];
  if (!value) throw Error(`Missing test configuration: ${name}`);
  return value;
}
async function login(page: Page, email: string, password: string) {
  await page.goto("/welcome");
  await page.getByLabel("邮箱", { exact: true }).fill(email);
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page).toHaveURL(/\/spaces$/, { timeout: 20000 });
}
test("真实 A/B/C 权限与双浏览器完整协商（需要测试项目，调用两次模型）", async ({
  browser,
}) => {
  const url = required("VITE_SUPABASE_URL"),
    key = required("VITE_SUPABASE_PUBLISHABLE_KEY");
  const emails = ["A", "B", "C"].map((x) => required(`E2E_${x}_EMAIL`));
  const passwords = ["A", "B", "C"].map((x) => required(`E2E_${x}_PASSWORD`));
  const contexts = await Promise.all([
    browser.newContext(),
    browser.newContext(),
  ]);
  const [a, b] = await Promise.all(contexts.map((c) => c.newPage()));
  // Match the application's browser transport. Node direct TLS can be reset by
  // this workstation's network while Chromium and Windows HTTPS work normally.
  await a.goto("/welcome");
  const browserFetch: typeof fetch = async (input, init) => {
    const request = new Request(input, init);
    const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.text();
    const result = await a.evaluate(async ({ url, method, headers, body }) => {
      const response = await fetch(url, { method, headers, body, signal: AbortSignal.timeout(20000) });
      return { status: response.status, headers: Object.fromEntries(response.headers), body: await response.text() };
    }, { url: request.url, method: request.method, headers: Object.fromEntries(request.headers), body });
    return new Response([204, 205, 304].includes(result.status) ? null : result.body, { status: result.status, headers: result.headers });
  };
  const clients = emails.map(() =>
    createClient(url, key, {
      auth: { persistSession: false, autoRefreshToken: false },
      global: { fetch: browserFetch },
    }),
  );
  for (let i = 0; i < 3; i++) {
    const { error } = await clients[i].auth.signInWithPassword({
      email: emails[i],
      password: passwords[i],
    });
    if (error) throw Error(`Test account ${["A", "B", "C"][i]} login failed: ${error.code ?? "unknown"} (${error.status ?? "transport"})`);
  }
  try {
    await login(a, emails[0], passwords[0]);
    await login(b, emails[1], passwords[1]);
    await expect(a.getByText("DEMO MODE", { exact: false })).toHaveCount(0);
    const name = "验收-" + Date.now();
    await a.getByRole("button", { name: "新的空间", exact: true }).click();
    await a.getByLabel("空间名称").fill(name);
    await a.getByRole("button", { name: "创建空间", exact: true }).click();
    await a.getByRole("link", { name: new RegExp(name) }).click();
    const rid = a.url().split("/").pop()!;
    await a.getByText("邀请与空间设置", { exact: true }).click();
    await a.getByRole("button", { name: "生成一次性邀请" }).click();
    const link = await a.getByLabel("或复制邀请链接发送给对方").inputValue();
    await b.goto(link);
    await b.getByRole("button", { name: "我愿意加入这个空间" }).click();
    await expect(b).toHaveURL(new RegExp("/spaces/" + rid + "$"));
    const token = link.split("#")[1];
    const reuse = await agentPost(clients[2], "relationships", { action: "accept", token }, browserFetch);
    expect([400, 403, 409]).toContain(reuse.status);
    await a.goto("/spaces/" + rid + "/notes");
    await a.getByLabel("此刻的想法").fill("E2E fixture: 我希望有一些休息时间");
    await a.getByRole("button", { name: "保存给自己" }).click();
    await expect(a.getByLabel("此刻的想法")).toHaveValue("");
    await expect(
      a
        .locator("article.journal-entry p")
        .filter({ hasText: "E2E fixture: 我希望有一些休息时间" }),
    ).toBeVisible();
    await a.reload();
    await expect(
      a
        .locator("article.journal-entry p")
        .filter({ hasText: "E2E fixture: 我希望有一些休息时间" }),
    ).toBeVisible();
    const own = await clients[0]
      .from("private_notes")
      .select("id")
      .eq("relationship_id", rid);
    expect(own.data).toHaveLength(1);
    expect(
      (
        await clients[1]
          .from("private_notes")
          .select("id")
          .eq("id", own.data![0].id)
      ).data,
    ).toHaveLength(0);
    expect(
      (await clients[2].from("relationships").select("id").eq("id", rid)).data,
    ).toHaveLength(0);
    await a.goto("/spaces/" + rid + "/assistant");
    await a.setViewportSize({ width: 390, height: 844 });
    await a.getByLabel("给私人助手的话").fill("请帮我整理希望休息的想法");
    await a.getByRole("checkbox").first().check();
    await a.getByRole("button", { name: "发送给私人助手" }).click();
    await expect(a.locator(".chat-assistant")).toBeVisible({
      timeout: 60000,
    });
    await a.screenshot({ path: "docs/screenshots/review-v3/live-chat-390.png", fullPage: true });
    await a.goto("/spaces/" + rid + "/negotiations");
    await a.getByLabel("商量的主题").fill("周末共同安排");
    await a.getByRole("button", { name: "发起议题" }).click();
    await a.getByRole("link", { name: /周末共同安排/ }).click();
    const discussion = a.url();
    await b.goto(discussion);
    await b.getByRole("button", { name: "我愿意参与讨论" }).click();
    await expect(b.getByLabel("我愿意授权的内容")).toBeVisible();
    await a.reload();
    await expect(a.locator('[aria-current="step"]')).toHaveText(/私人摘要与授权/);
    await a.screenshot({ path: "docs/screenshots/review-v3/live-consent-390.png", fullPage: true });
    await a
      .getByLabel("我愿意授权的内容")
      .fill("希望周末留有一些休息时间，也愿意一起活动");
    await a
      .getByLabel("我自愿授权本次摘要给协调 AI，了解生成结果双方可见。")
      .check();
    await a.getByRole("button", { name: "确认本次授权" }).click();
    await expect(a.getByLabel("我愿意授权的内容")).toBeDisabled({ timeout: 20000 });
    await expect(a.getByRole("button", { name: "生成共同提案" })).toHaveCount(
      0,
    );
    await b
      .getByLabel("我愿意授权的内容")
      .fill("希望有一次轻松的共同活动，时间可以商量");
    await b
      .getByLabel("我自愿授权本次摘要给协调 AI，了解生成结果双方可见。")
      .check();
    await b.getByRole("button", { name: "确认本次授权" }).click();
    await expect(b.getByRole("button", { name: "生成共同提案" })).toBeVisible({ timeout: 20000 });
    await a.reload();
    // Respect the server's per-user five-second AI request budget.
    await a.waitForTimeout(5100);
    await a.getByRole("button", { name: "生成共同提案" }).click();
    await expect(a.getByRole("button", { name: "接受这一版本" })).toBeVisible({
      timeout: 60000,
    });
    await a.getByRole("button", { name: "接受这一版本" }).click();
    await expect(a.getByText(/你已接受这一版本/)).toBeVisible();
    await b.reload();
    await b.getByRole("button", { name: "接受这一版本" }).click();
    await expect(b.getByRole("link", { name: "查看我们的约定" })).toBeVisible();
    await a.goto("/spaces/" + rid + "/tasks");
    await b.goto("/spaces/" + rid + "/tasks");
    await expect(a.getByRole("checkbox").first()).toBeVisible();
    await expect(b.getByRole("checkbox").first()).toBeVisible();
    await a.reload();
    await expect(a.getByRole("checkbox").first()).toBeVisible();
    const hidden = await clients[2]
      .from("shared_tasks")
      .select("id")
      .eq("relationship_id", rid);
    expect(hidden.data).toHaveLength(0);
  } finally {
    await Promise.allSettled(clients.map((c) => c.auth.signOut()));
    await Promise.allSettled(contexts.map((c) => c.close()));
  }
});
