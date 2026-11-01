import { test, expect, type Page } from "@playwright/test";
import type { SharedMemoryState } from "../src/features/memory/shared-service";

const owner = "10000000-0000-4000-8000-000000000001";
const peer = "10000000-0000-4000-8000-000000000002";
const space = "20000000-0000-4000-8000-000000000001";
const solo = "20000000-0000-4000-8000-000000000002";
const source = "30000000-0000-4000-8000-000000000001";
const stamp = "2026-10-30T03:00:00Z";
const pattern = {
  id: "40000000-0000-4000-8000-000000000001",
  type: "pattern",
  version: 1,
  content: "你们常把散步当作忙碌后重新靠近彼此的方式。",
  confirmation_state: "candidate",
  confirmed_by_me: false,
  updated_at: stamp,
  factual_basis: [
    { source_id: source, quote: "晚饭后一起去散步，慢慢聊今天的小事。" },
  ],
  source_refs: [{ table: "relationship_wish_cards", id: source, version: 1 }],
};
const fact = {
  ...pattern,
  id: "40000000-0000-4000-8000-000000000002",
  type: "shared_fact",
  content: "不应在共同记忆重复的小邀请",
};
const personal = {
  version: 1,
  onboarding_status: "existing",
  analysis_enabled: true,
  paused: false,
  entries: [
    {
      id: source,
      field: "care",
      value: "先听我说，再给一点建议",
      version: 1,
      suppressed: false,
    },
  ],
  memories: [
    {
      ...pattern,
      source_kind: "inferred",
      lifecycle_state: "active",
      relationship_id: null,
      type: "goal",
      content: "最近想为晚上的自己留出一点安静的时间。",
    },
    {
      ...pattern,
      id: source,
      source_kind: "user_confirmed",
      lifecycle_state: "active",
      relationship_id: null,
      type: "preference",
      content: "不能重复展示的原始偏好",
    },
  ],
};

async function fixture(page: Page, portrait: typeof personal = personal) {
  const state: SharedMemoryState = {
    enabled: true,
    peer_enabled: true,
    member_count: 2,
    items: [structuredClone(pattern), structuredClone(fact)],
  };
  let gate: Promise<void> | null = null;
  let failed = false;
  let notes: object[] = [];
  const calls: string[] = [];
  const token = `${Buffer.from(JSON.stringify({ alg: "HS256", typ: "JWT" })).toString("base64url")}.${Buffer.from(JSON.stringify({ sub: owner, role: "authenticated", exp: Math.floor(Date.now() / 1000) + 3600 })).toString("base64url")}.fixture`;
  await page.addInitScript(
    ({ token, owner }) => {
      localStorage.setItem(
        "sb-127-auth-token",
        JSON.stringify({
          access_token: token,
          refresh_token: "local-fixture",
          token_type: "bearer",
          expires_at: Math.floor(Date.now() / 1000) + 3600,
          expires_in: 3600,
          user: {
            id: owner,
            aud: "authenticated",
            role: "authenticated",
            app_metadata: {},
            user_metadata: {},
          },
        }),
      );
    },
    { token, owner },
  );
  await page.route("http://127.0.0.1:54321/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.split("/").pop()!;
    calls.push(`${req.method()} ${path}`);
    const headers = {
      "access-control-allow-origin": "*",
      "access-control-allow-headers": "*",
      "access-control-allow-methods": "GET,HEAD,POST,PATCH,DELETE,OPTIONS",
      "access-control-expose-headers": "content-range",
      "content-type": "application/json",
    };
    if (req.method() === "OPTIONS")
      return route.fulfill({ status: 204, headers });
    let data: unknown = [];
    if (path === "get_personal_memory") data = portrait;
    if (path === "shared_memory_state") {
      if (gate) await gate;
      if (failed)
        return route.fulfill({
          status: 500,
          headers,
          body: JSON.stringify({ message: "fixture error" }),
        });
      data = state;
    }
    if (path === "manage_shared_memory") {
      expect(req.postDataJSON().p_action).toBe("confirm");
      state.items[0].confirmed_by_me = true;
      data = null;
    }
    if (path === "shared_memory_overview")
      data = [
        {
          relationship_id: space,
          enabled: true,
          peer_enabled: true,
          member_count: 2,
          pattern_count: 1,
          pending_count: 1,
          updated_at: stamp,
        },
        {
          relationship_id: solo,
          enabled: true,
          peer_enabled: false,
          member_count: 1,
          pattern_count: 0,
          pending_count: 0,
          updated_at: null,
        },
      ];
    if (path === "relationships")
      data = [
        { id: space, name: "一起慢慢走的日子", type: "partner" },
        { id: solo, name: "等你加入的小空间", type: "friend" },
      ];
    if (path === "relationship_members")
      data = [{ user_id: owner }, { user_id: peer }];
    if (path === "profiles")
      data = [
        { id: owner, display_name: "测试者", avatar: 0 },
        { id: peer, display_name: "同伴", avatar: 0 },
      ];
    if (path === "private_notes") {
      if (req.method() === "POST")
        notes.push({
          ...req.postDataJSON(),
          id: source,
          relationship_id: space,
          created_at: stamp,
        });
      if (req.method() === "DELETE") notes = [];
      if (req.method() === "HEAD")
        return route.fulfill({
          status: 200,
          headers: { ...headers, "content-range": `0-0/${notes.length}` },
          body: "",
        });
      data = notes;
    }
    await route.fulfill({
      status: 200,
      headers: { ...headers, "content-range": "*/0" },
      body: JSON.stringify(data),
    });
  });
  return {
    state,
    calls,
    fail: (value: boolean) => {
      failed = value;
    },
    hold: () => {
      let release!: () => void;
      gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      return release;
    },
  };
}

test("加载、错误与空态互斥，重试能恢复", async ({ page }) => {
  const app = await fixture(page);
  const release = app.hold();
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(page.getByRole("status")).toContainText("正在取回");
  await expect(page.getByText("相处的默契，慢慢长出来")).toHaveCount(0);
  await expect(page.getByText("等待对方开启")).toHaveCount(0);
  app.fail(true);
  release();
  await expect(page.getByRole("alert")).toContainText("暂时没能读到共同记忆");
  await expect(page.getByText("相处的默契，慢慢长出来")).toHaveCount(0);
  app.fail(false);
  await page.getByRole("button", { name: "重新载入" }).click();
  await expect(page.getByText(pattern.content, { exact: true })).toBeVisible();
});

test("共同页仅展示模式，只允许确认且触控区足够", async ({ page }) => {
  const app = await fixture(page);
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(page.locator(".shared-pattern-card")).toHaveCount(1);
  await expect(page.getByText(fact.content)).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /归档|不再记忆|重新允许记忆/ }),
  ).toHaveCount(0);
  const confirm = page.getByRole("button", { name: "符合我们的情况" });
  const box = (await confirm.boundingBox())!;
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(box.width).toBeGreaterThanOrEqual(44);
  await confirm.click();
  await expect(page.getByText("等待对方确认", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "你已确认" })).toBeDisabled();
  expect(
    app.calls.filter((c) => c === "POST manage_shared_memory"),
  ).toHaveLength(1);
});

test("单人空间显示邀请入口，不提示等待授权", async ({ page }) => {
  const app = await fixture(page);
  app.state.member_count = 1;
  app.state.peer_enabled = false;
  app.state.items = [];
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(
    page.getByRole("heading", { name: "等对方加入，一起留下回忆" }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "邀请对方" })).toHaveAttribute(
    "href",
    `/spaces/${space}/invite`,
  );
  await expect(
    page.getByText("等对方开启共同记忆", { exact: true }),
  ).toHaveCount(0);
});

test("空态解释模式如何形成，并指向原记录", async ({ page }) => {
  const app = await fixture(page);
  app.state.items = [];
  await page.goto(`/settings/memory/spaces/${space}`);
  await expect(
    page.getByRole("heading", { name: "相处的默契，慢慢长出来" }),
  ).toBeVisible();
  await expect(
    page.getByText("记忆跟着经历更新", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "回到关系空间" }),
  ).toHaveAttribute("href", `/spaces/${space}`);
});

test("个人画像保留分析结果，原始事实不重复展示，操作区至少44px", async ({
  page,
}) => {
  await fixture(page);
  await page.goto("/settings/memory/portrait");
  await expect(page.locator(".portrait-card")).toHaveCount(1);
  await expect(page.getByText("不能重复展示的原始偏好")).toHaveCount(0);
  for (const button of await page
    .locator(".memory-card-actions button")
    .all()) {
    const box = (await button.boundingBox())!;
    expect(box.height).toBeGreaterThanOrEqual(44);
    expect(box.width).toBeGreaterThanOrEqual(44);
  }
});

test("新增和删除情绪后，空间数量立即刷新", async ({ page }) => {
  await fixture(page);
  await page.goto(`/spaces/${space}`);
  await expect(page.locator(".door-count")).toHaveText("0 条记录");
  await page.getByRole("link", { name: /情绪海/ }).click();
  await page
    .getByRole("textbox", { name: "此刻的想法" })
    .fill("这是一条用于验证数量刷新的测试心情。");
  await page.getByRole("button", { name: "保存给自己" }).click();
  await expect(page.getByRole("textbox", { name: "此刻的想法" })).toHaveValue(
    "",
  );
  await page.locator(".journal-page .back").click();
  await expect(page.locator(".door-count")).toHaveText("1 条记录");
  await page.getByRole("link", { name: /情绪海/ }).click();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(
    page.getByText("这是一条用于验证数量刷新的测试心情。", { exact: true }),
  ).toHaveCount(0);
  await page.locator(".journal-page .back").click();
  await expect(page.locator(".door-count")).toHaveText("0 条记录");
});

test("画像按主题组织、同主题保留多条发现，日期使用北京时间", async ({
  page,
}, info) => {
  const portrait = {
    ...personal,
    memories: [
      {
        ...personal.memories[0],
        context_tag: "goal",
        content: "最近想为晚上的自己留出一点安静的时间。",
        updated_at: "2026-10-29T16:30:00Z",
      },
      {
        ...personal.memories[0],
        id: "40000000-0000-4000-8000-000000000003",
        type: "preference",
        context_tag: "care",
        content: "心情低落时，你更希望先有人耐心听完。",
      },
      {
        ...personal.memories[0],
        id: "40000000-0000-4000-8000-000000000004",
        type: "preference",
        context_tag: "care",
        content: "忙碌的日子里，一句简短的问候也能让你安心。",
        updated_at: "2026-10-28T03:00:00Z",
      },
      personal.memories[1],
    ],
  };
  await fixture(page, portrait);
  await page.goto("/settings/memory/portrait");
  const care = page.getByRole("region", { name: "关心与支持" });
  await expect(care.locator(".portrait-card")).toHaveCount(2);
  await expect(care.locator(".portrait-card").first()).toContainText(
    "心情低落时",
  );
  await expect(page.getByRole("region", { name: "近期关注" })).toContainText(
    "整理于 2026/10/30",
  );
  await expect(page.locator(".portrait-card")).toHaveCount(3);
  await expect(page.getByText("不能重复展示的原始偏好")).toHaveCount(0);
  await expect(page.getByText("提及于", { exact: false })).toHaveCount(0);
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({
      path: `doc/audit-assets/2026-10-30-learning/${info.project.name}-portrait-${theme}.png`,
      fullPage: true,
      animations: "disabled",
    });
  }
});

test("记忆页面明暗主题与小屏布局", async ({ page }, info) => {
  await fixture(page);
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    for (const [name, path] of [
      ["personal", "/settings/memory"],
      ["spaces", "/settings/memory/spaces"],
      ["shared", `/settings/memory/spaces/${space}`],
      ["portrait", "/settings/memory/portrait"],
    ]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      if (name === "shared")
        await expect(page.locator(".shared-pattern-card")).toHaveCount(1);
      if (name === "spaces")
        await expect(
          page.getByText("等待对方加入", { exact: true }),
        ).toBeVisible();
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      await page.screenshot({
        path: `doc/audit-assets/2026-10-30-fixes/${info.project.name}-${name}-${theme}.png`,
        fullPage: true,
      });
    }
  }
});
