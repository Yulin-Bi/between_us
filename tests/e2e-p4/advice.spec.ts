import { test, expect, type Page } from "@playwright/test";
const uid = "80000000-0000-4000-8000-000000000001",
  rid = "80000000-0000-4000-8000-000000000002",
  aid = "80000000-0000-4000-8000-000000000003";
async function fixture(page: Page) {
  const user = {
    id: uid,
    aud: "authenticated",
    role: "authenticated",
    email: "fixture@example.test",
    user_metadata: {},
    app_metadata: { provider: "email" },
    created_at: new Date().toISOString(),
  };
  const expires = Math.floor(Date.now() / 1000) + 3600;
  const token = [
    { alg: "HS256", typ: "JWT" },
    { sub: uid, exp: expires, role: "authenticated" },
    "signature",
  ]
    .map((v) =>
      Buffer.from(typeof v === "string" ? v : JSON.stringify(v)).toString(
        "base64url",
      ),
    )
    .join(".");
  await page.addInitScript(
    ({ user, token, expires }) =>
      localStorage.setItem(
        "sb-p4-fixture-auth-token",
        JSON.stringify({
          access_token: token,
          refresh_token: "fixture",
          expires_at: expires,
          expires_in: 3600,
          token_type: "bearer",
          user,
        }),
      ),
    { user, token, expires },
  );
  const calls: { path: string; data: Record<string, unknown> }[] = [];
  let enabled = true,
    feedback: Record<string, unknown> | null = null,
    failOnce = false;
  await page.routeWebSocket("wss://p4-fixture.supabase.co/**", (ws) =>
    ws.close(),
  );
  await page.route("https://p4-fixture.supabase.co/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (body: unknown) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (route.request().method() === "OPTIONS")
      return route.fulfill({ status: 204 });
    if (path === "/auth/v1/user") return json(user);
    if (path === "/rest/v1/relationships")
      return json([{ id: rid, name: "测试空间", type: "friend" }]);
    if (path === "/rest/v1/relationship_members")
      return json([{ user_id: uid }]);
    if (path === "/rest/v1/review_runtime")
      return json({ id: true, ready: true });
    if (path === "/rest/v1/rpc/get_personal_memory")
      return json({
        version: 1,
        onboarding_status: "existing",
        analysis_enabled: true,
        paused: false,
        entries: [],
        memories: [],
      });
    if (path === "/rest/v1/rpc/list_memory_consents") return json([]);
    if (path === "/rest/v1/relationship_advice_settings")
      return json([{ relationship_id: rid, enabled }]);
    if (path === "/rest/v1/relationship_advice")
      return json([
        {
          id: aid,
          relationship_id: rid,
          title: "留一点轻松相伴的时间",
          advice: "如果彼此方便，可以一起坐坐。",
          is_read: false,
          accepted: true,
          created_at: new Date().toISOString(),
        },
      ]);
    if (path === "/rest/v1/advice_feedback")
      return json(feedback ? [feedback] : []);
    if (
      path === "/rest/v1/rpc/set_advice_settings" ||
      path === "/rest/v1/rpc/submit_advice_feedback"
    ) {
      const data = route.request().postDataJSON();
      calls.push({ path, data });
      if (failOnce) {
        failOnce = false;
        return route.fulfill({
          status: 400,
          contentType: "application/json",
          body: JSON.stringify({ message: "synthetic failure" }),
        });
      }
      if (path.endsWith("set_advice_settings"))
        enabled = data.items.find(
          (item: { relationshipId: string }) => item.relationshipId === rid,
        ).enabled;
      else
        feedback = {
          advice_id: aid,
          feedback: data.p_feedback,
          reason: data.p_reason,
          updated_at: new Date().toISOString(),
        };
      return json(null);
    }
    if (path.startsWith("/rest/v1/")) return json([]);
    return route.abort();
  });
  return {
    calls,
    failNext() {
      failOnce = true;
    },
  };
}
test("one existing advice switch persists on/off with no enhancement control or extra acknowledgement", async ({
  page,
}, info) => {
  const state = await fixture(page);
  await page.goto("/settings/ai");
  const button = page.getByRole("button", { name: /^关系建议/ });
  await expect(page.getByRole("button", { name: /偏好增强/ })).toHaveCount(0);
  await expect(button).toContainText("已开启 1 个空间");
  await button.click();
  const dialog = page.getByRole("dialog", { name: "关系建议", exact: true });
  await expect(dialog.getByRole("switch")).toBeChecked();
  await expect(dialog).toContainText("可用的确认偏好");
  await expect(dialog.getByRole("checkbox")).toHaveCount(0);
  await dialog.getByRole("switch").uncheck();
  const box = await dialog.boundingBox();
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.y + box!.height).toBeLessThanOrEqual(
    page.viewportSize()!.height + 1,
  );
  await page.screenshot({ path: info.outputPath("p4-consent.png") });
  await dialog.getByRole("button", { name: "确认", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  expect(state.calls[0].data).toEqual({
    items: [{ relationshipId: rid, enabled: false }],
  });
  await page.reload();
  await expect(button).toContainText("点击选择空间");
  await button.click();
  await dialog.getByRole("switch").check();
  await dialog.getByRole("button", { name: "取消" }).click();
  expect(state.calls).toHaveLength(1);
  await button.click();
  await expect(dialog.getByRole("switch")).not.toBeChecked();
  await dialog.getByRole("switch").check();
  await dialog.getByRole("button", { name: "确认", exact: true }).click();
  await expect(button).toContainText("已开启 1 个空间");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
test("failed advice-setting save remains open and can retry without pretending success", async ({
  page,
}) => {
  const state = await fixture(page);
  await page.goto("/settings/ai");
  await page.getByRole("button", { name: /^关系建议/ }).click();
  const dialog = page.getByRole("dialog", { name: "关系建议", exact: true });
  await dialog.getByRole("switch").uncheck();
  state.failNext();
  await dialog.getByRole("button", { name: "确认", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("保存失败");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "确认", exact: true }).click();
  await expect(dialog).not.toBeVisible();
});
test("receiver feedback saves, reloads, updates and exposes failure with no spoofed owner or policy", async ({
  page,
}, info) => {
  const state = await fixture(page);
  await page.goto("/memo");
  const details = page.locator(".advice-feedback").first();
  await details.locator("summary").click();
  await details
    .getByRole("button", { name: "暂时不需要", exact: true })
    .click();
  await details
    .getByRole("combobox", { name: "补充原因" })
    .selectOption("not_relevant");
  state.failNext();
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(details.getByRole("alert")).toContainText("保存失败");
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(details.getByRole("status")).toContainText("反馈已保存");
  expect(state.calls.at(-1)?.data).toEqual({
    p_advice: aid,
    p_feedback: "not_now",
    p_reason: "not_relevant",
  });
  await page.reload();
  await details.locator("summary").click();
  await expect(
    details.getByRole("button", { name: "暂时不需要", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await details.getByRole("button", { name: "有帮助", exact: true }).click();
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(
    details.getByRole("button", { name: "有帮助", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.screenshot({
    path: info.outputPath("p4-feedback.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
