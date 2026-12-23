import { test, expect, type Page } from "@playwright/test";
const uid = "50000000-0000-4000-8000-000000000001",
  rid = "50000000-0000-4000-8000-000000000002";
const tid = "50000000-0000-4000-8000-000000000003",
  userId = "50000000-0000-4000-8000-000000000004",
  assistantId = "50000000-0000-4000-8000-000000000005";
const answer = "可以先休息一下，再选择一个你觉得舒服的时机。",
  message = "我今天有点累";
const result = {
  status: "completed",
  mode: "buffered",
  threadId: tid,
  answer,
  message,
  userMessageId: userId,
  assistantMessageId: assistantId,
};
async function fixture(
  page: Page,
  mode: "normal" | "lost-done" | "reload" | "cancelled" | "uncertain" | "history"
    | "limited" | "missing" | "failed" | "stopped" | "invitation",
  sent: unknown[] = [],
) {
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
    ({ user, token, expires, mode, rid, uid }) => {
      localStorage.setItem(
        "sb-p2-fixture-auth-token",
        JSON.stringify({
          access_token: token,
          refresh_token: "fixture",
          expires_at: expires,
          expires_in: 3600,
          token_type: "bearer",
          user,
        }),
      );
      if (["reload", "missing", "failed", "stopped"].includes(mode) && !sessionStorage.getItem("recovery-seeded")) {
        sessionStorage.setItem(
          `chat-request:${uid}:${rid}`,
          JSON.stringify({
            requestId: "50000000-0000-4000-8000-000000000006",
            relationshipId: rid,
          }),
        );
        sessionStorage.setItem("recovery-seeded", "1");
      }
    },
    { user, token, expires, mode, rid, uid },
  );
  const posts: { requestId: string; message: string }[] = [];
  let saved = mode === "reload" || mode === "history" || mode === "invitation",
    cancelled = false;
  const sameTimestamp = "2026-10-28T01:00:00+00:00";
  const history = Array.from({ length: 22 }, (_, index) => ({
    id: `50000000-0000-4000-8000-${String(200 - index).padStart(12, "0")}`,
    role: index === 20 ? "user" : "assistant",
    content: index === 20 ? "同一轮的问题" : index === 19 ? "同一轮的回答" : `旧消息 ${index}`,
    created_at: sameTimestamp,
  }));
  await page.routeWebSocket("wss://p2-fixture.supabase.co/**", (ws) =>
    ws.close(),
  );
  await page.route(/^https:\/\/(?:p2-fixture\.supabase\.co|p2-agent\.fixture\.invalid)\//, async (route) => {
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
    if (path === "/rest/v1/rpc/personal_memory_state")
      return json({
        version: 0,
        onboarding_status: "existing",
        analysis_enabled: false,
        paused: false,
        entries: [],
        memories: [],
      });
    if (path === "/rest/v1/rpc/chat_threads_page")
      return json(
        saved
          ? [
              {
                thread_id: tid,
                created_at: new Date().toISOString(),
                message_count: 2,
                title: message,
                last_message: answer,
              },
            ]
          : [],
      );
    if (path === "/rest/v1/agent_messages" && mode === "history") {
      const params = new URL(route.request().url()).searchParams;
      expect(params.get("order")).toBe("created_at.desc,id.desc");
      const filter = params.get("or");
      if (filter) {
        expect(filter).toContain(`created_at.eq.${sameTimestamp},id.lt.${history[19].id}`);
        return json(history.slice(20));
      }
      return json(history.slice(0, 21));
    }
    if (path === "/rest/v1/agent_messages")
      return json(
        saved
          ? [
              {
                id: assistantId,
                role: "assistant",
                content: answer,
                metadata: mode === "invitation" ? {
                  draftActions: [{ kind: "invitation", title: "周末", detail: "周六一起去公园吗？", requires_confirmation: true }],
                  draftStates: sent.length ? { "0": "saved" } : {},
                } : null,
                created_at: "2026-10-28T01:00:00.001Z",
              },
              {
                id: userId,
                role: "user",
                content: message,
                created_at: "2026-10-28T01:00:00Z",
              },
            ]
          : [],
      );
    if (path === "/rest/v1/rpc/recover_chat_request") {
      const req = route.request();
      expect(req.headers()["x-expected-user-id"]).toBe(uid);
      expect(req.headers().authorization).toBe(`Bearer ${token}`);
      expect(req.postDataJSON()).toEqual({
        p_request: "50000000-0000-4000-8000-000000000006",
        p_relationship: rid,
      });
      if (saved) return json(result);
      if (mode === "failed") return json({ status: "failed" });
      if (mode === "stopped") return json({ status: "running" });
      // An absent ID is reserved as cancelled in the same transaction.
      return json({ status: "cancelled", code: "CANCELLED" });
    }
    if (path === "/rest/v1/rpc/chat_request_status")
      return json(
        saved
          ? result
          : mode === "failed" ? { status: "failed" }
          : mode === "stopped" ? { status: "running" }
          : cancelled &&
              route.request().postDataJSON().p_request === posts[0]?.requestId
            ? { status: "cancelled", code: "CANCELLED" }
            : { status: "missing" },
      );
    if (path === "/rest/v1/rpc/cancel_chat_request")
      return json(saved ? result : { status: "cancelled" });
    if (path === "/v1/wish-cards" && mode === "invitation") {
      sent.push(route.request().postDataJSON());
      return json({ state: "saved" });
    }
    if (path === "/v1/personal-agent") {
      posts.push(route.request().postDataJSON());
      if (mode === "limited" && posts.length === 1)
        return route.fulfill({ status: 429, json: { code: "RATE_LIMITED" } });
      if (mode === "uncertain" && posts.length === 1)
        return route.fulfill({
          status: 503,
          json: { message: "暂时无法确认请求状态" },
        });
      const event = (data: unknown) => `data: ${JSON.stringify(data)}\n\n`;
      if (mode === "cancelled" && posts.length === 1) {
        cancelled = true;
        return route.fulfill({
          contentType: "text/event-stream",
          body:
            event({ type: "mode", mode: "buffered" }) +
            event({ type: "error", code: "CANCELLED" }),
        });
      }
      saved = true;
      const body =
        event({ type: "mode", mode: "buffered" }) +
        event({ type: "delta", text: answer }) +
        (mode === "lost-done" ? "" : event({ type: "done", ...result }));
      return route.fulfill({ contentType: "text/event-stream", body });
    }
    if (path.startsWith("/rest/v1/")) return json([]);
    return route.abort();
  });
  return posts;
}
test("a rejected prompt can be edited and sent with a fresh request ID", async ({ page }) => {
  const posts = await fixture(page, "limited");
  await page.goto(`/spaces/${rid}/assistant`);
  const input = page.getByRole("textbox");
  await input.fill(message);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("模型暂时繁忙");
  await expect(input).toHaveValue(message);
  expect(await page.evaluate(() => Object.keys(sessionStorage).some(k => k.startsWith("chat-request:")))).toBe(false);
  await input.fill("修改后发送");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts[0].requestId).not.toBe(posts[1].requestId);
  expect(posts[1].message).toBe("修改后发送");
});
for (const mode of ["missing", "failed", "stopped"] as const) {
  test(`ID-only recovery ${mode} asks for new text instead of retrying an empty prompt`, async ({ page }) => {
    const posts = await fixture(page, mode);
    await page.goto(`/spaces/${rid}/assistant`);
    if (mode === "stopped") await page.getByRole("button", { name: "停止生成" }).click();
    await expect(page.getByText(/原文未保存在本机，请重新输入/)).toBeVisible();
    await expect(page.getByRole("button", { name: /^(重试|重新生成|收回输入|恢复回复)$/ })).toHaveCount(0);
    expect(posts).toHaveLength(0);
    await page.getByRole("textbox").fill(message);
    await page.getByRole("button", { name: "发送", exact: true }).click();
    await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
    expect(posts).toHaveLength(1);
  });
}
test("loads an older question sharing its answer's timestamp", async ({ page }) => {
  await fixture(page, "history");
  await page.goto(`/spaces/${rid}/assistant`);
  await expect(page.getByText("同一轮的回答")).toBeVisible();
  await expect(page.getByText("同一轮的问题")).toHaveCount(0);
  await page.getByRole("button", { name: "加载更早消息" }).click();
  await expect(page.getByText("同一轮的问题", { exact: true })).toHaveCount(1);
  await expect(page.getByText("同一轮的回答", { exact: true })).toHaveCount(1);
  const messages = await page.getByText(/同一轮的/).allTextContents();
  expect(messages).toEqual(["同一轮的问题", "同一轮的回答"]);
});
test("小邀请只在确认后发送，回退不再显示已发送的草稿", async ({ page }) => {
  const sent: unknown[] = [];
  await fixture(page, "invitation", sent);
  await page.goto(`/spaces/${rid}/assistant`);
  await page.getByRole("button", { name: "编辑小邀请" }).click();
  const editor = page.getByLabel("想对你说", { exact: true });
  await expect(editor).toHaveValue("周六一起去公园吗？");
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain("公园");
  await editor.fill("周日一起去公园吗？");
  await page.getByRole("button", { name: "预览发送" }).click();
  expect(sent).toHaveLength(0);
  await page.getByRole("button", { name: "确认发出邀请" }).click();
  await expect(page).toHaveURL(/cards\?filter=sent/);
  expect(sent).toEqual([expect.objectContaining({
    kind: "invitation", sourceMessageId: assistantId, draftIndex: 0, relationshipId: rid,
    content: "周日一起去公园吗？", confirm: true,
  })]);
  await page.goBack();
  await expect(page).toHaveURL(/\/assistant$/);
  await expect(page.getByText("已发送小邀请")).toBeVisible();
  await expect(page.getByRole("button", { name: "编辑小邀请" })).toHaveCount(0);
  await expect(editor).toHaveCount(0);
});

test("buffered saved response stays single after reload", async ({ page }) => {
  const posts = await fixture(page, "normal");
  await page.goto(`/spaces/${rid}/assistant`);
  await page.getByRole("textbox").fill(message);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts).toHaveLength(1);
  expect(posts[0].requestId).toMatch(/^[\da-f-]{36}$/);
  await page.reload();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts).toHaveLength(1);
});
test("lost done restores a new conversation without another generation", async ({
  page,
}) => {
  const posts = await fixture(page, "lost-done");
  await page.goto(`/spaces/${rid}/assistant`);
  await page.getByRole("textbox").fill(message);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(posts).toHaveLength(1);
  await expect
    .poll(() =>
      page.evaluate(() =>
        Object.keys(sessionStorage).filter((k) =>
          k.startsWith("chat-request:"),
        ),
      ),
    )
    .toEqual([]);
});
test("reload with only pending ID restores committed result and thread", async ({
  page,
}) => {
  const posts = await fixture(page, "reload");
  await page.goto(`/spaces/${rid}/assistant`);
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts).toHaveLength(0);
});
test("confirmed cancellation permits an explicit new request ID", async ({
  page,
}) => {
  const posts = await fixture(page, "cancelled");
  await page.goto(`/spaces/${rid}/assistant`);
  await page.getByRole("textbox").fill(message);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts).toHaveLength(2);
  expect(posts[0].requestId).not.toBe(posts[1].requestId);
});
test("an uncertain request retains its ID and a newly typed draft until recovery", async ({
  page,
}) => {
  const posts = await fixture(page, "uncertain");
  await page.goto(`/spaces/${rid}/assistant`);
  await page.getByRole("textbox").fill(message);
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("textbox").fill("这是一条新的草稿");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(page.getByRole("textbox")).toHaveValue("这是一条新的草稿");
  expect(posts).toHaveLength(1);
  await page.getByRole("button", { name: "重试", exact: true }).click();
  await expect(page.getByText(answer, { exact: true })).toHaveCount(1);
  expect(posts).toHaveLength(2);
  expect(posts[0].requestId).toBe(posts[1].requestId);
  expect(posts[1].message).toBe(message);
  await expect(page.getByRole("textbox")).toHaveValue("这是一条新的草稿");
});

test("恢复请求结束且会话列表加载失败时仍能单独重试列表", async ({ page }) => {
  const posts = await fixture(page, "missing");
  let available = false;
  let threadReads = 0;
  let messageReads = 0;
  await page.route("https://p2-fixture.supabase.co/rest/v1/**", async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fallback();
    const path = new URL(req.url()).pathname;
    if (path.endsWith("/agent_messages")) messageReads++;
    if (path.endsWith("/chat_threads_page")) {
      threadReads++;
      if (!available)
        return route.fulfill({ status: 400, json: { message: "暂时无法连接" } });
    }
    return route.fallback();
  });
  await page.goto("/spaces/" + rid + "/assistant");
  await expect(page.getByText(/原文未保存在本机/)).toBeVisible();
  const retry = page.getByRole("button", { name: "重试读取会话" });
  await expect(retry).toBeVisible();
  await expect(page.getByRole("textbox")).toBeDisabled();
  const before = threadReads;
  available = true;
  await retry.click();
  await expect(page.getByRole("textbox")).toBeEnabled();
  await expect(retry).toHaveCount(0);
  expect(threadReads).toBe(before + 1);
  expect(messageReads).toBe(0);
  expect(posts).toHaveLength(0);
});

test("停止生成后收回输入需确认才能替换新草稿", async ({ page }) => {
  await fixture(page, "normal");
  const endpoint = "https://p2-agent.fixture.invalid/v1/personal-agent";
  let release!: () => void;
  const hold = new Promise<void>((resolve) => { release = resolve; });
  await page.route(endpoint, async (route) => {
    if (route.request().method() === "OPTIONS") return route.fallback();
    await hold;
    return route.abort();
  });
  try {
    await page.goto("/spaces/" + rid + "/assistant");
    const input = page.getByRole("textbox");
    await input.fill(message);
    const sent = page.waitForRequest((r) => r.url() === endpoint && r.method() === "POST");
    await page.getByRole("button", { name: "发送", exact: true }).click();
    await sent;
    await input.fill("新写的草稿");
    await page.getByRole("button", { name: "停止生成" }).click();
    const restore = page.getByRole("button", { name: "收回输入" });
    await restore.click();
    const dialog = page.getByRole("dialog", { name: "替换当前草稿？" });
    await dialog.getByRole("button", { name: "先不" }).click();
    await expect(input).toHaveValue("新写的草稿");
    await restore.click();
    await dialog.getByRole("button", { name: "确认" }).click();
    await expect(input).toHaveValue(message);
    await expect(restore).toHaveCount(0);
  } finally {
    release();
  }
});
