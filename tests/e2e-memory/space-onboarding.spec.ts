import { expect, test, type Page } from "@playwright/test";
import { fixture, owner, peer, solo, stamp } from "../e2e-shared/memory-fixture";

const headers = { "access-control-allow-origin": "*" };
const api = "https://agent.fixture.invalid/v1/relationships";
const ensure = "**/rest/v1/rpc/ensure_companion_space";

test("新账号首次加载陪伴空间失败，可原地重试", async ({ page }) => {
  await fixture(page);
  let attempts = 0;
  await page.route("**/rest/v1/rpc/space_directory", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const spaces = attempts < 2
      ? []
      : [{ id: solo, name: "Mango 猫狗", type: "custom", is_companion: true }];
    return route.fulfill({ headers, json: { spaces, cards: {} } });
  });
  await page.route(ensure, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().headers()["x-expected-user-id"]).toBe(owner);
    if (++attempts === 1)
      return route.fulfill({ headers, status: 500, json: { message: "offline" } });
    return route.fulfill({ headers, json: solo });
  });
  await page.goto("/spaces");
  await expect(page.getByRole("alert")).toContainText("Mango");
  await expect(page.getByText("建立新的关系空间", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "重新加载" }).click();
  await expect(page.getByRole("link", { name: "进入Mango 猫狗", exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(attempts).toBe(2);
});

test("合法空结果跨页面只初始化一次，空白空间名显示可读提示", async ({ page }) => {
  await fixture(page);
  let attempts = 0;
  await page.route(ensure, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    attempts++;
    return route.fulfill({ headers, body: "null", contentType: "application/json" });
  });
  await page.goto("/spaces");
  await page.locator(".d1-create-space-tile").click();
  await page.getByPlaceholder("给这个空间起个名字").fill("   ");
  await page.getByRole("button", { name: "创建空间", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("请输入 1 至 40 个字的空间名称。");
  await page.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("link", { name: "进入等你加入的小空间", exact: true }).click();
  await expect(page.getByText("还没有邀请对方", { exact: true })).toBeVisible();
  expect(attempts).toBe(1);
});

test("目录还在初始化时切到空间，两个页面共用一次请求", async ({ page }) => {
  const { calls } = await fixture(page);
  let release!: () => void;
  const hold = new Promise<void>((resolve) => { release = resolve; });
  let attempts = 0;
  await page.route(ensure, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    attempts++;
    await hold;
    await route.fulfill({ headers, body: "null", contentType: "application/json" });
  });
  await page.goto("/spaces");
  try {
    await expect.poll(() => attempts).toBe(1);
    await page.evaluate((id) => {
      history.pushState(null, "", "/spaces/" + id);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }, solo);
    await expect.poll(() => calls.includes("GET relationships")).toBe(true);
  } finally {
    release();
  }
  await expect(page.getByText("还没有邀请对方", { exact: true })).toBeVisible();
  expect(attempts).toBe(1);
});

async function switchStoredUser(page: Page) {
  // Another tab updated auth storage before this page received the auth event.
  await page.evaluate((id) => {
    const key = "sb-127-auth-token";
    const session = JSON.parse(localStorage.getItem(key)!);
    session.user.id = id;
    const fields = session.access_token.split(".");
    fields[1] = btoa(JSON.stringify({
      sub: id, role: "authenticated", exp: session.expires_at,
    })).replace(/=+$/, "");
    session.access_token = fields.join(".");
    localStorage.setItem(key, JSON.stringify(session));
  }, peer);
}

for (const path of ["/spaces", "/join"]) {
  test(path + " 已输入邀请码后换号，不会替新账号加入", async ({ page }) => {
    await fixture(page);
    let writes = 0;
    await page.route(api, (route) => {
      if (route.request().method() === "POST") writes++;
      return route.fulfill({ headers, json: { id: solo } });
    });
    await page.goto(path);
    if (path === "/spaces") await page.locator(".d1-join-space-link").click();
    const code = page.getByPlaceholder("如 AB2C-9XYZ");
    await code.fill("abcd2345");
    await expect(code).toHaveValue("ABCD-2345");
    await switchStoredUser(page);
    await page.getByRole("button", { name: /加入这个空间/ }).click();
    await expect(page.getByRole("alert")).toContainText(/登录状态已变化|账号已切换/);
    expect(writes).toBe(0);
  });
}

test("撤销成功后补读失败，旧码不再显示为可分享", async ({ page }) => {
  await fixture(page);
  let revoked = false;
  await page.route("**/rest/v1/rpc/list_relationship_invites", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    expect(route.request().headers()["x-expected-user-id"]).toBe(owner);
    if (revoked) return route.fulfill({ headers, status: 500, json: { message: "offline" } });
    return route.fulfill({
      headers,
      json: [{
        id: solo, created_at: stamp, expires_at: new Date(Date.now() + 3600000).toISOString(),
        used_at: null, revoked_at: null, short_code: "ABCD-2345", status: "pending",
      }],
    });
  });
  await page.route(api, (route) => {
    if (route.request().method() === "POST")
      revoked = route.request().postDataJSON().action === "revoke-invite";
    return route.fulfill({ headers, json: {} });
  });
  await page.goto("/spaces/" + solo + "/invite");
  await expect(page.getByText("ABCD-2345", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "撤销未使用的邀请" }).click();
  const panel = page.locator(".invite-panel");
  await expect(panel.getByRole("alert")).toContainText("邀请状态读取失败");
  await expect(panel.getByRole("status")).toContainText("已撤销");
  await expect(panel).not.toContainText(/ABCD-2345|待接受|分享给对方/);
});
