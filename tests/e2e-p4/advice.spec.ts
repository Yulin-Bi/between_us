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
    version = 1,
    feedback: Record<string, unknown> | null = null,
    failOnce = false;
  await page.routeWebSocket("wss://p4-fixture.supabase.co/**", (ws) =>
    ws.close(),
  );
  await page.route("https://agent.fixture.invalid/**", (route) =>
    route.abort(),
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
    if (path === "/rest/v1/rpc/personal_memory_state")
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
      return json([{ relationship_id: rid, enabled, version }]);
    if (path === "/rest/v1/relationship_advice")
      return json(
        new URL(route.request().url()).searchParams.get("accepted") ===
          "eq.true"
          ? [
              {
                id: aid,
                relationship_id: rid,
                title: "留一点轻松相伴的时间",
                advice: "如果彼此方便，可以一起坐坐。",
                is_read: false,
                accepted: true,
                created_at: new Date().toISOString(),
              },
            ]
          : [],
      );
    if (path === "/rest/v1/advice_feedback")
      return json(feedback ? [feedback] : []);
    if (
      path === "/rest/v1/rpc/apply_advice_settings" ||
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
      if (path.endsWith("apply_advice_settings")) {
        const change = data.p_changes.find(
          (item: { relationship_id: string }) => item.relationship_id === rid,
        );
        if (change.expected_version !== version)
          return route.fulfill({
            status: 400,
            json: { message: "SETTINGS_CONFLICT" },
          });
        if (enabled !== change.enabled) version++;
        enabled = change.enabled;
      } else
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
    toggleElsewhere() {
      enabled = !enabled;
      version++;
    },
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
  await expect(dialog).toContainText("该空间的情绪记录");
  await expect(dialog).toContainText("原文和个人画像不会公开");
  await expect(dialog).not.toContainText("可用的确认偏好");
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
    p_owner: uid,
    p_changes: [{ relationship_id: rid, enabled: false, expected_version: 1 }],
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
  expect(state.calls[1].data).toEqual({
    p_owner: uid,
    p_changes: [{ relationship_id: rid, enabled: true, expected_version: 2 }],
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
test("旧表单不能覆盖另一端重新撤销的建议授权", async ({ page }) => {
  const state = await fixture(page);
  state.toggleElsewhere();
  await page.goto("/settings/ai");
  const button = page.getByRole("button", { name: /^关系建议/ });
  await button.click();
  const dialog = page.getByRole("dialog", { name: "关系建议", exact: true });
  await expect(dialog.getByRole("switch")).not.toBeChecked();
  await dialog.getByRole("switch").check();
  state.toggleElsewhere();
  state.toggleElsewhere();
  await dialog.getByRole("button", { name: "确认" }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page.getByRole("alert")).toContainText("设置已在其他设备更改");
  await button.click();
  await expect(dialog.getByRole("switch")).not.toBeChecked();
  expect(state.calls).toHaveLength(1);
  expect(state.calls[0].data.p_changes).toEqual([
    { relationship_id: rid, enabled: true, expected_version: 2 },
  ]);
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
  await page.getByRole("button", { name: "空间建议", exact: true }).click();
  const details = page.locator(".space-advice-card .advice-feedback");
  await expect(details).toHaveCount(1);
  await details.locator("summary").click();
  await details
    .getByRole("button", { name: "没帮助", exact: true })
    .click();
  await details
    .getByRole("group", { name: "补充原因" })
    .getByRole("button", { name: "不符合当下" })
    .click();
  state.failNext();
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(details.getByRole("alert")).toContainText("保存失败");
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(details.locator("summary")).toContainText("反馈已保存");
  expect(state.calls.at(-1)?.data).toEqual({
    p_advice: aid,
    p_feedback: "not_helpful",
    p_reason: "not_relevant",
  });
  await page.reload();
  await details.locator("summary").click();
  await expect(
    details.getByRole("button", { name: "没帮助", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await details
    .getByRole("button", { name: "暂时不需要", exact: true })
    .click();
  await expect(
    details.getByRole("group", { name: "补充原因" }),
  ).toHaveCount(0);
  await details.getByRole("button", { name: "有帮助", exact: true }).click();
  await details.getByRole("button", { name: "保存反馈" }).click();
  await expect(details).not.toHaveAttribute("open", "");
  expect(state.calls.at(-1)?.data).toEqual({
    p_advice: aid,
    p_feedback: "helpful",
    p_reason: null,
  });
  await page.reload();
  await details.locator("summary").click();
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

test("已收录建议和未读分开查询，历史建议可翻页并按北京时间选择", async ({
  page,
}) => {
  await fixture(page);
  const stamp = "2026-11-01T00:00:00.000123+00:00";
  const accepted = Array.from({ length: 21 }, (_, i) => ({
    id: String(21 - i),
    created_at: stamp,
    relationship_id: rid,
    is_read: true,
    accepted: true,
    title: "已收录建议 " + i,
    advice: "回看一条建议 " + i,
  }));
  let day = "";
  await page.route(
    "https://p4-fixture.supabase.co/rest/v1/rpc/calendar_active_days",
    (route) => {
      const body = route.request().postDataJSON();
      expect(body).toEqual({
        p_month: expect.stringMatching(/^\d{4}-\d{2}-01$/),
        p_source: "advice",
        p_relationship_id: null,
        p_filter: null,
      });
      day = String(body.p_month);
      return route.fulfill({ json: [day] });
    },
  );
  await page.route(
    "https://p4-fixture.supabase.co/rest/v1/relationship_advice?*",
    (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const args = new URL(route.request().url()).searchParams;
      const json = (body: unknown) => route.fulfill({ json: body });
      if (args.get("accepted") === "eq.false") {
        expect(args.get("is_read")).toBe("eq.false");
        return json([]);
      }
      expect(args.get("accepted")).toBe("eq.true");
      expect(args.get("target_user_id")).toBe("eq." + uid);
      const bounds = args.getAll("created_at");
      expect(args.get("order")).toBe("created_at.desc,id.desc");
      if (bounds.length) {
        expect(
          bounds.map((v) => Date.parse(v.slice(v.indexOf(".") + 1))),
        ).toEqual([
          Date.parse(day + "T00:00:00+08:00"),
          Date.parse(day + "T00:00:00+08:00") + 86400_000,
        ]);
        return json([{ ...accepted[20], title: "日历上的历史建议" }]);
      }
      if (!args.has("or")) return json(accepted);
      expect(args.get("or")).toContain(`created_at.eq.${stamp},id.lt.2`);
      return json(accepted.slice(20));
    },
  );
  await page.goto("/memo?filter=advice");
  const cards = page.locator(".space-advice-card");
  await expect(cards).toHaveCount(20);
  await page.getByRole("button", { name: "加载更多建议" }).click();
  await expect(cards).toHaveCount(21);
  await page.getByRole("button", { name: "选择日期", exact: true }).click();
  await page.getByRole("button", { name: /，有记录$/ }).click();
  await expect(cards).toHaveCount(1);
  await expect(cards).toContainText("日历上的历史建议");
});

for (const action of ["收入建议", "暂不需要"]) {
  test(`未读建议点击${action}后 RPC 返回错误，提醒仍可重试`, async ({
    page,
  }) => {
    await fixture(page);
    let calls = 0;
    await page.route(
      "https://p4-fixture.supabase.co/rest/v1/relationship_advice?*",
      (route) => {
        if (route.request().method() !== "GET") return route.fallback();
        const args = new URL(route.request().url()).searchParams;
        return route.fulfill({
          json:
            args.get("accepted") === "eq.false" && calls < 2
              ? [
                  {
                    id: aid,
                    relationship_id: rid,
                    accepted: false,
                    is_read: false,
                    created_at: new Date().toISOString(),
                    title: "待处理建议",
                    advice: "可以稍后再看。",
                  },
                ]
              : [],
        });
      },
    );
    const rpc = action === "收入建议" ? "accept_advice" : "mark_advice_read";
    await page.route(
      "https://p4-fixture.supabase.co/rest/v1/rpc/" + rpc,
      (route) => {
        if (route.request().method() !== "POST") return route.fallback();
        expect(route.request().postDataJSON()).toEqual({ advice_id: aid });
        calls++;
        return route.fulfill(
          calls === 1
            ? { status: 400, json: { message: "synthetic failure" } }
            : { status: 204 },
        );
      },
    );
    await page.goto("/memo");
    const notice = page.getByRole("button", { name: /待处理建议/ });
    await notice.click();
    await page.getByRole("button", { name: action, exact: true }).click();
    if (action === "暂不需要") {
      const readOnlyBtn = page.getByRole("button", {
        name: "仅标记已读",
        exact: true,
      });
      await readOnlyBtn.click();
      await expect(page.getByRole("alert")).toContainText("失败，请重试");
      await readOnlyBtn.click();
    } else {
      await expect(page.getByRole("alert")).toContainText("失败，请重试");
      await notice.click();
      await page.getByRole("button", { name: action, exact: true }).click();
    }
    await expect.poll(() => calls).toBe(2);
    await expect(notice).toHaveCount(0);
  });
}
