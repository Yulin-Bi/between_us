import { test, expect, type Page } from "@playwright/test";
const uid = "60000000-0000-4000-8000-000000000001",
  rid = "60000000-0000-4000-8000-000000000002",
  otherRid = "60000000-0000-4000-8000-000000000004",
  mid = "60000000-0000-4000-8000-000000000003";
async function fixture(page: Page, defaultEnabled = true) {
  const user = {
      id: uid,
      aud: "authenticated",
      role: "authenticated",
      email: "fixture@example.test",
      user_metadata: {},
      app_metadata: { provider: "email" },
      created_at: new Date().toISOString(),
    },
    expires = Math.floor(Date.now() / 1000) + 3600;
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
        "sb-p3-fixture-auth-token",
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
  const candidate = {
    id: mid,
    content: "你最近可能更关注休息的节奏",
    type: "goal",
    version: 1,
    relationship_id: null,
    confirmation_state: "candidate",
    lifecycle_state: "active",
    updated_at: new Date().toISOString(),
    source_kind: "inferred",
    source_refs: [],
    factual_basis: [{ source_id: mid, quote: "虚构来源：希望逐步规律休息" }],
  };
  const memory = {
    version: 1,
    onboarding_status: "existing",
    analysis_enabled: defaultEnabled,
    paused: false,
    entries: [
      {
        id: mid,
        field: "care",
        value: "只在用户偏好展示的手填答案",
        version: 1,
        suppressed: false,
      },
    ],
    memories: [candidate],
  };
  let consent = {
    purpose: "source_memory",
    relationship_id: null,
    enabled: defaultEnabled,
    effective_enabled: defaultEnabled,
    source_tables: defaultEnabled ? ["personal_items", "private_notes"] : [],
    since_at: new Date().toISOString(),
  };
  const spaceConsents = new Map<
    string,
    {
      purpose: string;
      relationship_id: string;
      enabled: boolean;
      effective_enabled: boolean;
      source_tables: string[];
      since_at: string;
    }
  >();
  for (const id of [rid, otherRid])
    spaceConsents.set(id, {
      purpose: "space_memory",
      relationship_id: id,
      enabled: defaultEnabled,
      effective_enabled: defaultEnabled,
      source_tables: [
        "relationship_wish_cards",
        "lightweight_agreements",
        "proposals",
      ],
      since_at: new Date().toISOString(),
    });
  let failSpaceOnce: string | null = null;
  const shared = {
    member_count: 2,
    enabled: defaultEnabled,
    peer_enabled: true,
    items: [
      {
        id: mid,
        version: 1,
        type: "pattern",
        content: "我们最近可能更喜欢轻松的散步",
        confirmation_state: "candidate",
        confirmed_by_me: false,
        factual_basis: [{ quote: "虚构共同记录：一起散步" }],
      },
    ],
  };
  const calls: { name: string; data: Record<string, unknown> }[] = [];
  await page.routeWebSocket("wss://p3-fixture.supabase.co/**", (ws) =>
    ws.close(),
  );
  await page.route("https://p3-fixture.supabase.co/**", async (route) => {
    const path = new URL(route.request().url()).pathname,
      method = route.request().method();
    const json = (body: unknown) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (method === "OPTIONS") return route.fulfill({ status: 204 });
    if (path === "/auth/v1/user") return json(user);
    if (path === "/rest/v1/relationships")
      return json([
        { id: rid, name: "测试空间", type: "friend" },
        { id: otherRid, name: "另一空间", type: "family" },
      ]);
    if (path === "/rest/v1/relationship_members")
      return json([{ user_id: uid }]);
    if (path === "/rest/v1/review_runtime")
      return json({ id: true, ready: true });
    if (path === "/rest/v1/ai_permissions")
      return json(
        ["memo", "emotion"].map((scope) => ({
          scope,
          enabled: defaultEnabled,
          auto_enabled: defaultEnabled,
          version: 1,
          cadence_days: scope === "memo" ? 7 : 5,
          next_run_at: new Date(
            Date.now() + (scope === "memo" ? 7 : 5) * 86400000,
          ).toISOString(),
        })),
      );
    if (path === "/rest/v1/rpc/personal_memory_state")
      return json({ ...memory, portrait_count: memory.memories.length });
    if (path === "/rest/v1/rpc/personal_portraits") return json(memory);
    if (path === "/rest/v1/rpc/list_memory_consents")
      return json([consent, ...spaceConsents.values()]);
    if (path === "/rest/v1/rpc/memory_suppressed_sources") return json([]);
    if (path === "/rest/v1/rpc/get_memory_sources")
      return json([{ id: mid, table: "personal_items", content: candidate.factual_basis[0].quote, created_at: candidate.updated_at }]);
    if (path === "/rest/v1/rpc/shared_memory_state")
      return json({ ...shared, items: shared.enabled ? shared.items : [] });
    if (path === "/rest/v1/rpc/set_memory_consent") {
      const data = route.request().postDataJSON();
      calls.push({ name: "set_memory_consent", data });
      if (data.p_purpose === "source_memory")
        consent = {
          ...consent,
          enabled: data.p_enabled,
          effective_enabled: data.p_enabled,
          source_tables: data.p_sources,
          since_at:
            data.p_since ??
            (consent.enabled ? consent.since_at : new Date().toISOString()),
        };
      else {
        if (failSpaceOnce === data.p_relationship) {
          failSpaceOnce = null;
          return route.fulfill({
            status: 400,
            contentType: "application/json",
            body: JSON.stringify({ message: "synthetic failure" }),
          });
        }
        spaceConsents.set(data.p_relationship, {
          purpose: "space_memory",
          relationship_id: data.p_relationship,
          enabled: data.p_enabled,
          effective_enabled: data.p_enabled,
          source_tables: data.p_sources,
          since_at: data.p_enabled
            ? new Date().toISOString()
            : (spaceConsents.get(data.p_relationship)?.since_at ??
              new Date().toISOString()),
        });
        if (data.p_relationship === rid) shared.enabled = data.p_enabled;
      }
      return json({ id: mid, version: 1, enabled: data.p_enabled });
    }
    if (path === "/rest/v1/rpc/correct_memory") {
      const data = route.request().postDataJSON();
      calls.push({ name: "correct_memory", data });
      candidate.content = data.p_content;
      candidate.version++;
      candidate.confirmation_state = "confirmed";
      return json(null);
    }
    if (path === "/rest/v1/rpc/manage_shared_memory") {
      const data = route.request().postDataJSON();
      calls.push({ name: "manage_shared_memory", data });
      shared.items[0].confirmed_by_me = true;
      return json(null);
    }
    if (path.startsWith("/rest/v1/")) return json([]);
    return route.abort();
  });
  return {
    calls,
    spaceConsents,
    failSharedSaveOnce(id: string) {
      failSpaceOnce = id;
    },
    peerConfirm() {
      shared.items[0].confirmation_state = "confirmed";
      shared.items[0].version++;
    },
  };
}
test("analysis defaults are enabled and individual opt-outs survive reload without history controls", async ({
  page,
}, info) => {
  const state = await fixture(page);
  await page.goto("/settings/ai");
  const preference = page.getByRole("switch", { name: "允许分析你的个人偏好" }),
    memo = page.getByRole("switch", { name: "随记中的目标与偏好" });
  await expect(preference).toBeChecked();
  await expect(memo).toBeChecked();
  await expect(
    page.getByRole("switch", { name: "近期情绪模式" }),
  ).toBeChecked();
  await expect(
    page.getByRole("switch", { name: "最近生活", exact: true }),
  ).toBeChecked();
  await expect(
    page.getByRole("switch", { name: "情绪回顾", exact: true }),
  ).toBeChecked();
  await expect(page.getByRole("button", { name: /^共同记忆/ })).toContainText(
    "已授权 2 个空间",
  );
  const analysis = page.getByRole("heading", { name: "个人画像分析", exact: true })
    .locator("../following-sibling::div[1]");
  await expect(
    analysis.getByRole("switch", { name: "允许分析你的个人偏好" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "个人偏好", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "关系空间", exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/30天/)).toHaveCount(0);
  await memo.click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(memo).not.toBeChecked();
  await expect(preference).toBeChecked();
  expect(state.calls[0].data.p_purpose).toBe("source_memory");
  expect(state.calls[0].data.p_sources).toEqual(["private_notes"]);
  expect(state.calls[0].data.p_since).toBeNull();
  await page.reload();
  await expect(memo).not.toBeChecked();
  await expect(preference).toBeChecked();
  await expect(
    page.getByRole("switch", { name: "近期情绪模式" }),
  ).toBeChecked();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("source-settings.png"),
    fullPage: true,
  });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await page.screenshot({
    path: info.outputPath("source-settings-dark.png"),
    fullPage: true,
  });
});
test("portrait shows real evidence, keeps questionnaire separate, and supports versioned correction", async ({
  page,
}, info) => {
  const state = await fixture(page);
  await page.goto("/settings/memory/portrait");
  await expect(page.getByText("只在用户偏好展示的手填答案")).toHaveCount(0);
  await page.getByRole("link", { name: /你最近可能更关注休息的节奏/ }).click();
  await expect(page.getByText("虚构来源：希望逐步规律休息")).toBeVisible();
  await page.getByRole("button", { name: "更正", exact: true }).click();
  await page
    .getByRole("textbox", { name: "修正画像" })
    .fill("经我更正：近期想规律休息");
  await page.getByRole("button", { name: "保存更正", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(
    page.getByText("经我更正：近期想规律休息", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText("已确认", { exact: true })).toBeVisible();
  expect(
    state.calls.find((c) => c.name === "correct_memory")?.data.p_version,
  ).toBe(1);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("portrait.png"),
    fullPage: true,
  });
});
test("joint memory keeps own permission and two-person confirmation distinct", async ({
  page,
}, info) => {
  const state = await fixture(page, false);
  await page.goto("/settings/ai");
  await page.getByRole("button", { name: /^共同记忆/ }).click();
  const settings = page.getByRole("dialog", { name: "共同记忆", exact: true });
  await settings.getByRole("switch", { name: "测试空间", exact: true }).check();
  await settings.getByRole("button", { name: "确认", exact: true }).click();
  await expect(settings).not.toBeVisible();
  await page.goto("/settings");
  await expect(
    page.getByRole("heading", { name: "记忆管理", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: /^空间记忆 / })
    .click();
  await expect(page).toHaveURL(/\/settings\/memory\/spaces$/);
  await page.getByRole("link", { name: /测试空间/ }).click();
  await expect(page).toHaveURL(`/settings/memory/spaces/${rid}`);
  await page.getByRole("link", { name: /我们最近可能更喜欢轻松的散步/ }).click();
  await expect(page.getByRole("switch")).toHaveCount(0);
  expect(state.calls[0].data.p_relationship).toBe(rid);
  await page
    .getByRole("button", { name: "符合我们的情况", exact: true })
    .click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(page.getByText("等待对方确认", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "符合我们的情况", exact: true }),
  ).toHaveCount(0);
  state.peerConfirm();
  await page.getByRole("link", { name: "共同记忆", exact: true }).click();
  await page.getByRole("button", { name: "刷新共同记忆", exact: true }).click();
  await expect(page.getByText("双方已确认", { exact: true })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: info.outputPath("joint-memory.png"),
    fullPage: true,
  });
  await page.getByRole("link", { name: "空间记忆", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "空间记忆", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "我的", exact: true }).first().click();
  await expect(page).toHaveURL("/settings");
  await page.goto("/spaces/" + rid + "/memory");
  await expect(page.getByRole("main")).toContainText("找不到这个页面。");
});

test("shared permission saves only changed spaces and keeps other analysis independent", async ({
  page,
}, info) => {
  const state = await fixture(page, false);
  await page.goto("/settings/ai");
  const row = page.getByRole("button", { name: /^共同记忆/ });
  const sheet = page.getByRole("dialog", { name: "共同记忆", exact: true });
  await row.click();
  await sheet.getByRole("switch", { name: "测试空间", exact: true }).check();
  await expect(sheet.getByText(/30天/)).toHaveCount(0);
  await sheet.getByRole("button", { name: "确认", exact: true }).click();
  await expect(sheet).not.toBeVisible();
  expect(state.calls).toHaveLength(1);
  expect(state.calls[0].data).toMatchObject({
    p_purpose: "space_memory",
    p_relationship: rid,
    p_enabled: true,
  });
  const firstSince = state.spaceConsents.get(rid)!.since_at;
  expect(Date.now() - Date.parse(firstSince)).toBeLessThan(60000);
  expect(state.calls[0].data.p_since).toBeNull();
  expect(state.spaceConsents.get(otherRid)?.enabled).toBe(false);
  await row.click();
  await sheet.getByRole("button", { name: "确认", exact: true }).click();
  await expect(sheet).not.toBeVisible();
  expect(state.calls).toHaveLength(1);
  expect(state.spaceConsents.get(rid)!.since_at).toBe(firstSince);
  await row.click();
  await sheet.getByRole("switch", { name: "测试空间", exact: true }).uncheck();
  await sheet.getByRole("switch", { name: "另一空间", exact: true }).check();
  await page.screenshot({
    path: info.outputPath("shared-settings.png"),
  });
  await sheet.getByRole("button", { name: "确认", exact: true }).click();
  await expect(sheet).not.toBeVisible();
  expect(state.calls).toHaveLength(3);
  expect(state.spaceConsents.get(rid)).toMatchObject({
    enabled: false,
    since_at: firstSince,
  });
  expect(state.spaceConsents.get(otherRid)?.enabled).toBe(true);
  expect(
    Date.now() - Date.parse(state.spaceConsents.get(otherRid)!.since_at),
  ).toBeLessThan(60000);
  await expect(
    page.getByRole("switch", { name: "允许分析你的个人偏好" }),
  ).not.toBeChecked();
  await expect(
    page.getByRole("switch", { name: "随记中的目标与偏好" }),
  ).not.toBeChecked();
  await expect(page.getByRole("button", { name: /^关系建议/ })).toContainText(
    "已开启 2 个空间",
  );
  await page.reload();
  await row.click();
  await expect(
    sheet.getByRole("switch", { name: "测试空间", exact: true }),
  ).not.toBeChecked();
  await expect(
    sheet.getByRole("switch", { name: "另一空间", exact: true }),
  ).toBeChecked();
  await sheet.getByRole("switch", { name: "测试空间", exact: true }).check();
  await sheet.getByRole("button", { name: "取消", exact: true }).click();
  expect(state.calls).toHaveLength(3);
  await page.getByRole("button", { name: /^关系建议/ }).click();
  const advice = page.getByRole("dialog", { name: "关系建议", exact: true });
  await advice.getByRole("switch", { name: "另一空间", exact: true }).uncheck();
  await page.screenshot({ path: info.outputPath("advice-switches.png") });
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await page.screenshot({ path: info.outputPath("advice-switches-dark.png") });
  await advice.getByRole("button", { name: "取消", exact: true }).click();
});

test("a partially failed shared permission save retries only the remaining space", async ({
  page,
}) => {
  const state = await fixture(page, false);
  state.failSharedSaveOnce(otherRid);
  await page.goto("/settings/ai");
  const row = page.getByRole("button", { name: /^共同记忆/ });
  await row.click();
  const sheet = page.getByRole("dialog", { name: "共同记忆", exact: true });
  await sheet.getByRole("switch", { name: "测试空间", exact: true }).check();
  await sheet.getByRole("switch", { name: "另一空间", exact: true }).check();
  await sheet.getByRole("button", { name: "确认", exact: true }).click();
  await expect(sheet.getByRole("alert")).toHaveText(
    "部分空间已保存，其余设置失败，请重试。",
  );
  const firstSince = state.spaceConsents.get(rid)!.since_at;
  expect(state.calls).toHaveLength(2);
  await sheet.getByRole("button", { name: "确认", exact: true }).click();
  await expect(sheet).not.toBeVisible();
  expect(state.calls).toHaveLength(3);
  expect(state.calls[2].data.p_relationship).toBe(otherRid);
  expect(state.spaceConsents.get(rid)!.since_at).toBe(firstSince);
  expect(state.spaceConsents.get(otherRid)?.enabled).toBe(true);
});
