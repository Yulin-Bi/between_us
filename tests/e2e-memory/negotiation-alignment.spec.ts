import { expect, test, type Page } from "@playwright/test";
import {
  fixture,
  owner,
  source,
  space,
  stamp,
} from "../e2e-shared/memory-fixture";

const headers = { "access-control-allow-origin": "*" };
const endpoint = "**/v1/negotiation";
const path = "/negotiations/" + source;
const original = "周末先别跟我说工作的事";
const draft = "周末我想先静一静，再聊工作。";
const reply1 = "我先帮你拟了一版更温和的表达，如果你想约好具体再聊的时间，直接告诉我。";
const clarified = "周末先不聊工作，周一午休时再谈。";
const reply2 = "把周一午休再谈的时间加上了，看看顺不顺口？";
const polished = "周末先彻底放松一下，工作我们留到周一午休再聊。";
const reply3 = "语气再放柔和了一点，直接点下方按钮就可以采用。";

const sseHeaders = {
  ...headers,
  "content-type": "text/event-stream; charset=utf-8",
};
function sseReply(reply: string, draft: string | null, extra: Record<string, unknown> = {}) {
  const half = Math.max(1, Math.floor(reply.length / 2));
  const frames = [
    { type: "delta", text: reply.slice(0, half) },
    { type: "delta", text: reply.slice(half) },
    { type: "done", reply, draft, ...extra },
  ];
  return frames.map((f) => `data: ${JSON.stringify(f)}\n\n`).join("");
}

async function setup(page: Page, approved = false) {
  await fixture(page);
  const n = {
    id: source,
    relationship_id: space,
    created_by: owner,
    topic: "周末安排",
    status: approved ? "AGREED" : "COLLECTING",
    current_version: 3,
    expires_at: new Date(Date.now() + 86400000).toISOString(),
    created_at: stamp,
    retry_required: false,
    attempt_count: 0,
    shareable: true,
  };
  const c = {
    private_draft: approved ? clarified : original,
    approved_at: approved ? stamp : null,
    revoked_at: null,
    consent_version: 3,
    share_with_peer: false,
    share_original: false,
    brief_revision: source,
  };
  const contributionVersions = approved
    ? [
        { version: 1, brief: "第一版旧数据", created_at: stamp },
        {
          version: 2,
          brief: "相同的一稿",
          original_brief: "相同的一稿",
          created_at: stamp,
        },
        {
          version: 3,
          brief: clarified,
          original_brief: original,
          created_at: stamp,
        },
      ]
    : [];
  await page.route("**/rpc/get_negotiation_detail", (route) =>
    route.fulfill({
      headers,
      json: { n, c, proposals: [], votes: [], contributionVersions },
    }),
  );
  const requests: Record<string, unknown>[] = [];
  await page.route(endpoint, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const request = route.request().postDataJSON();
    requests.push(request);
    if (request.action !== "align") return route.fulfill({ headers, json: {} });
    const msgs = Array.isArray(request.messages) ? request.messages : [];
    const lastUser = [...msgs].reverse().find((m) => m.role === "user")?.content ?? "";
    if (msgs.length === 0) {
      return route.fulfill({ headers: sseHeaders, body: sseReply(reply1, draft) });
    }
    if (String(lastUser).includes("温和")) {
      return route.fulfill({ headers: sseHeaders, body: sseReply(reply3, polished) });
    }
    return route.fulfill({ headers: sseHeaders, body: sseReply(reply2, clarified) });
  });
  return { requests, c, n };
}

test("点润色打开底部多轮弹窗，可多轮对齐并一键采用，对话不随提交保存", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();

  const dialog = page.getByRole("dialog", { name: "整理表达" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(reply1)).toBeVisible();
  await expect(dialog.getByText(draft)).toBeVisible();

  // Turn 2: user refines via composer
  await dialog.getByLabel("说说想怎么调整").fill("周一午休时再谈");
  await dialog.getByRole("button", { name: "发送" }).click();
  await expect(dialog.getByText(reply2)).toBeVisible();
  await expect(dialog.getByText(clarified)).toBeVisible();

  // Turn 3: user taps quick polish chip
  await dialog.getByRole("button", { name: "语气更温和" }).click();
  await expect(dialog.getByText(reply3)).toBeVisible();
  await expect(dialog.getByText(polished)).toBeVisible();

  // Adopt the latest polished version
  await dialog.getByRole("button", { name: "采用这版表达" }).last().click();
  await expect(dialog).toHaveCount(0);

  const editor = page.getByLabel("我的确认稿", { exact: true });
  await expect(editor).toHaveValue(polished);

  // Re-opening keeps ongoing dialogue history without re-calling turn 1
  await page.getByRole("button", { name: "继续让 Mango 调整" }).click();
  await expect(page.getByRole("dialog", { name: "整理表达" })).toBeVisible();
  await expect(page.getByText("已采用")).toBeVisible();
  await page.getByRole("button", { name: "关闭" }).click();

  await page.getByRole("switch", { name: /允许.*查看/ }).click();
  await page.getByRole("button", { name: "分享原稿" }).click();
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(4);
  expect(requests[0]).toMatchObject({
    action: "align",
    brief: original,
    briefRevision: source,
    version: 3,
    messages: [],
    stream: true,
  });
  expect(Array.isArray(requests[1].messages)).toBe(true);
  expect(Array.isArray(requests[2].messages)).toBe(true);
  expect(requests[3]).toMatchObject({
    action: "approve",
    brief: polished,
    originalBrief: original,
    shareWithPeer: true,
    shareOriginal: true,
  });
  expect(requests[3]).not.toHaveProperty("messages");
});

test("改原稿或确认稿后重新选择分享，手动梳理无需模型", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  const toggle = page.getByRole("switch", { name: /允许.*查看/ });
  await toggle.click();
  await expect(page.locator(".brief-preview")).toContainText(original);
  await page.getByLabel("我的想法", { exact: true }).fill("先保留这个细节");
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await page.getByRole("button", { name: "自己整理" }).click();
  const confirmed = page.getByLabel("我的确认稿", { exact: true });
  await confirmed.fill(draft);
  await toggle.click();
  await expect(page.locator(".brief-preview")).toContainText(draft);
  await page.getByRole("button", { name: "分享原稿" }).click();
  await expect(page.locator(".brief-preview")).toContainText("先保留这个细节");
  await confirmed.fill(clarified);
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await expect(page.locator(".brief-preview")).toHaveCount(0);
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    action: "approve",
    originalBrief: "先保留这个细节",
    brief: clarified,
    shareWithPeer: false,
    shareOriginal: false,
  });
});

const privateReply =
  "放心，你不想公开的部分我会帮你保密，不会写进表达稿里。可以告诉我一句你愿意和对方商量的诉求或安排。";
const secret = "周五我要复诊，这件事请保密。";
const requestOnly = "我希望把聚会改到周六。";

test("仅含保密原因时弹窗先温和追问，补充公开诉求后成稿并默认不分享", async ({ page }) => {
  const { requests } = await setup(page);
  await page.route(endpoint, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    if (body.action !== "align") return route.fallback();
    requests.push(body);
    const msgs = Array.isArray(body.messages)
      ? (body.messages as Array<{ role?: string; content?: string }>)
      : [];
    const hasPublic = msgs.some((m) => m.role === "user" && m.content === requestOnly);
    return route.fulfill({
      headers,
      json: hasPublic
        ? { reply: "好的，已整理成不含隐私原因的表达稿。", draft: requestOnly }
        : { reply: privateReply, draft: null, needsPublicRequest: true },
    });
  });
  await page.goto(path);
  await page.getByLabel("我的想法", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();

  const dialog = page.getByRole("dialog", { name: "整理表达" });
  await expect(dialog.getByText(privateReply)).toBeVisible();
  await expect(dialog.getByRole("button", { name: "采用这版表达" })).toHaveCount(0);

  await dialog.getByLabel("说说想怎么调整").fill(requestOnly);
  await dialog.getByRole("button", { name: "发送" }).click();
  await expect(dialog.getByText(requestOnly).last()).toBeVisible();
  await dialog.getByRole("button", { name: "采用这版表达" }).click();
  await expect(dialog).toHaveCount(0);

  await expect(page.getByLabel("我的确认稿", { exact: true })).toHaveValue(requestOnly);
  await expect(page.getByRole("switch", { name: /允许.*查看/ })).toHaveAttribute("aria-checked", "false");

  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(3);
  expect(requests[2]).toMatchObject({
    action: "approve",
    brief: requestOnly,
    originalBrief: secret,
    referenceOriginal: true,
    shareOriginal: false,
    shareWithPeer: false,
  });
});

test("跨端修改后，旧版整理弹窗自动关闭且不能写入新草稿", async ({ page }) => {
  const { c } = await setup(page);
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(endpoint, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await waiting;
    await route
      .fulfill({ headers: sseHeaders, body: sseReply(reply1, draft) })
      .catch(() => {});
  });
  await page.goto(path);
  const aborted = page.waitForEvent("requestfailed", (req) =>
    req.url().includes("/v1/negotiation"),
  );
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await expect(page.getByRole("button", { name: "停止生成" })).toBeVisible();
  c.private_draft = "另一处变动";
  c.brief_revision = crypto.randomUUID();
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(page.getByText(/另一处更新了草稿/)).toBeVisible();
  await expect(page.getByRole("dialog", { name: "整理表达" })).toHaveCount(0);
  await aborted;
  release();
  await page.getByRole("button", { name: "使用另一处草稿" }).click();
  await expect(page.getByLabel("我的想法", { exact: true })).toHaveValue("另一处变动");
  await expect(page.getByLabel("我的确认稿")).toHaveCount(0);
});

test("整理失败时在弹窗内可重试或收起自己改，原稿保留且可直接提交", async ({ page }) => {
  const { requests } = await setup(page);
  await page.route(endpoint, (route) => {
    if (
      route.request().method() !== "POST" ||
      route.request().postDataJSON().action !== "align"
    )
      return route.fallback();
    return route.fulfill({
      headers,
      status: 502,
      json: { message: "不可显示的服务详情" },
    });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  const dialog = page.getByRole("dialog", { name: "整理表达" });
  await expect(dialog.getByRole("alert")).toContainText("自己整理后提交");
  await dialog.getByRole("button", { name: "收起，自己改" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByLabel("我的想法", { exact: true })).toHaveValue(original);
  await page.getByRole("button", { name: "提交想法" }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    action: "approve",
    brief: original,
    originalBrief: original,
    shareWithPeer: false,
    shareOriginal: false,
  });
});

test("回看不同版本的双稿，确认后才切换分享，随时收回", async ({ page }) => {
  const { c } = await setup(page, true);
  const shares: Record<string, unknown>[] = [];
  await page.route("**/rpc/set_negotiation_share_version", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const data = route.request().postDataJSON();
    shares.push(data);
    c.share_with_peer = data.p_kind !== "private";
    c.share_original = data.p_kind === "original";
    return route.fulfill({ headers, json: {} });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "想法", exact: true }).click();
  await page.getByRole("button", { name: /我的想法.*全文/ }).click();
  const dialog = page.getByRole("dialog", { name: "我的想法" });
  await expect(dialog.getByText(original)).toBeVisible();
  await expect(dialog.getByText(clarified)).toBeVisible();
  await dialog.getByText("第 2 版", { exact: true }).click();
  await expect(dialog.getByText("相同的一稿", { exact: true })).toHaveCount(1);
  await dialog.getByText("第 1 版", { exact: true }).click();
  await expect(dialog.getByText("当时保存的想法")).toBeVisible();
  await dialog.getByRole("button", { name: "关闭完整记录" }).click();
  const toggle = page.getByRole("switch");
  await toggle.click();
  await expect(page.locator(".brief-preview")).toContainText(clarified);
  expect(shares).toHaveLength(0);
  await page.getByRole("button", { name: "确认分享" }).click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "更换分享版本" }).click();
  await expect(page.locator(".brief-preview")).toContainText(original);
  await page.getByRole("button", { name: "确认分享" }).click();
  await expect(toggle).toHaveAccessibleName(/可查看原稿/);
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  expect(shares.map((s) => s.p_kind)).toEqual([
    "confirmed",
    "original",
    "private",
  ]);
  expect(shares[0]).toMatchObject({
    p_negotiation_id: source,
    p_version: 3,
    p_revision: source,
  });
});
