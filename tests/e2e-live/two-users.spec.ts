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
    await a.getByRole("button", { name: /建立新的关系空间/ }).click();
    await a.getByLabel("空间名称").fill(name);
    await a.getByRole("button", { name: "创建空间", exact: true }).click();
    await a.getByRole("link", { name: new RegExp(name) }).click();
    const rid = a.url().split("/").pop()!;
    await a.getByRole("link", { name: /还没有邀请对方/ }).click();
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
    await a.getByRole("button", { name: "保存", exact: true }).click();
    await expect(a.getByLabel("此刻的想法")).toHaveValue("");
    await expect(
      a
        .locator(".d1-emotion-card-content")
        .filter({ hasText: "E2E fixture: 我希望有一些休息时间" }),
    ).toBeVisible();
    await a.reload();
    await expect(
      a
        .locator(".d1-emotion-card-content")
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
    await a.getByRole("button", { name: "发送", exact: true }).click();
    await expect(a.locator(".chat-assistant:not(.is-live):not(.is-pending)")).toBeVisible({
      timeout: 60000,
    });
    await a.screenshot({ path: "docs/screenshots/review-v3/live-chat-390.png", fullPage: true });
    await a.goto("/spaces/" + rid + "/negotiations");
    await a.getByRole("link", { name: "发起商量" }).click();
    await a.getByLabel("商量的主题").fill("周末共同安排");
    await a.getByRole("button", { name: "发起", exact: true }).click();
    await a.getByRole("link", { name: /周末共同安排/ }).first().click();
    await expect(a).toHaveURL(/\/negotiations\/[0-9a-f-]{36}$/);
    await b.goto(a.url());
    await b.getByRole("button", { name: "愿意参与" }).click();
    await expect(b.getByLabel("我的想法", { exact: true })).toBeVisible();
    await a.reload();
    await expect(a.locator('[aria-current="step"]')).toHaveText(/想法/);
    await a.screenshot({ path: "docs/screenshots/review-v3/live-consent-390.png", fullPage: true });
    await a
      .getByLabel("我的想法", { exact: true })
      .fill("希望周末留有一些休息时间，也愿意一起活动");
    await a.getByRole("button", { name: "提交想法" }).click();
    await expect(a.locator(".d1-brief-card")).toBeVisible({ timeout: 20000 });
    await expect(a.getByRole("button", { name: "愿意", exact: true })).toHaveCount(0);
    await b
      .getByLabel("我的想法", { exact: true })
      .fill("希望有一次轻松的共同活动，时间可以商量");
    // The second submission starts generation automatically. Respect the
    // five-second AI budget after the earlier assistant turn.
    await a.waitForTimeout(5100);
    await b.getByRole("button", { name: "提交想法" }).click();
    const accept = (page: Page) => page.getByRole("button", { name: "愿意", exact: true });
    await expect(accept(b)).toBeVisible({ timeout: 90000 });
    await a.reload();
    await accept(a).click();
    await expect(a.getByText(/你已同意这一版/)).toBeVisible();
    await b.reload();
    await accept(b).click();
    await expect(b.getByRole("link", { name: "查看我们的约定" })).toBeVisible();
    for (const page of [a, b]) {
      await page.goto("/spaces/" + rid + "/tasks");
      await page.getByRole("button", { name: /^协商/ }).click();
      const consensus = page.locator(".d1-agreement-todo-item.is-consensus");
      await expect(consensus).toHaveCount(1);
      await expect(consensus).toContainText("周末共同安排");
      await expect(consensus).toContainText("协商共识 · 双方已确认");
      await expect(page.getByRole("checkbox")).toHaveCount(0);
    }
    const hidden = await clients[2].rpc("list_relationship_agreements", {
      p_relationship: rid,
      p_filter: "all",
    });
    expect(hidden.error).toBeNull();
    expect(hidden.data).toEqual({
      items: [],
      counts: { ongoing: 0, done: 0, negotiation: 0 },
      clock: null,
    });
  } finally {
    await Promise.allSettled(clients.map((c) => c.auth.signOut()));
    await Promise.allSettled(contexts.map((c) => c.close()));
  }
});
