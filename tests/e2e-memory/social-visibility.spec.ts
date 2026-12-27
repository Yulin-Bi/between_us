import { expect, test } from "@playwright/test";
import { fixture, owner, space, stamp, source } from "../e2e-shared/memory-fixture";

const headers = { "access-control-allow-origin": "*" };
const rpc = "http://127.0.0.1:54321/rest/v1/rpc/";

test("小邀请可以标记完成，协商共识在列表和详情中只读", async ({ page }) => {
  await fixture(page);
  const topic = "50000000-0000-4000-8000-000000000001";
  const card = "60000000-0000-4000-8000-000000000001";
  await page.route(rpc + "**", async (route) => {
    const request = route.request();
    if (request.method() !== "POST") return route.fallback();
    if (request.url().endsWith("/agenda_clock"))
      return route.fulfill({ headers, json: "1" });
    if (!request.url().endsWith("/list_relationship_agreements"))
      return route.fallback();
    const filter = request.postDataJSON().p_filter;
    const items = filter === "negotiation"
      ? [{
          id: topic, title: "完成了关于「周末安排」的协商", origin: "negotiation",
          mine: null, peer: null, done: true, card_id: null, negotiation_id: topic,
          created_at: stamp,
        }]
      : [{
          id: source, title: "一起散步", origin: "card", mine: false, peer: true,
          done: false, card_id: card, negotiation_id: null, created_at: stamp,
        }];
    return route.fulfill({
      headers,
      json: { items, clock: "1", counts: { ongoing: 1, done: 0, negotiation: 1 } },
    });
  });
  await page.goto("/spaces/" + space + "/tasks");
  await expect(page.getByRole("checkbox", { name: "完成约定：一起散步" })).toBeEnabled();
  await page.getByText("一起散步", { exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "约定详情" });
  await expect(dialog.getByRole("button", { name: "标记已完成" })).toBeEnabled();
  await dialog.getByRole("button", { name: "关闭", exact: true }).click();
  await page.getByRole("button", { name: /^协商/ }).click();
  await expect(page.getByText("协商共识 · 双方已确认")).toBeVisible();
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await page.getByText("完成了关于「周末安排」的协商").click();
  await expect(dialog).toContainText("双方已确认");
  await expect(dialog.getByRole("button", { name: /完成/ })).toHaveCount(0);
});

test("已达成的商量断网后清除原文，重新核对后才显示，到期立即关闭", async ({ page }) => {
  await page.clock.install();
  await fixture(page);
  const deadline = new Date(Date.now() + 30_000).toISOString();
  const brief = "只在分享有效期内展示的原文";
  let hold = false;
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => { release = resolve; });
  await page.route(rpc + "get_negotiation_detail", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    if (hold) await waiting;
    await route.fulfill({
      headers,
      json: {
        n: { id: source, relationship_id: space, created_by: owner, topic: "测试原文",
          status: "AGREED", current_version: 1, expires_at: deadline, created_at: stamp,
          retry_required: true, attempt_count: 1, shareable: true },
        c: { private_draft: "我的想法记录", approved_at: stamp, revoked_at: null,
          consent_version: 1, share_with_peer: false, brief_revision: source },
        proposals: [], contributionVersions: [], votes: [],
        peerBrief: { peerName: "同伴", hasSubmitted: true, shared: true, brief },
      },
    });
  });
  await page.goto("/negotiations/" + source);
  await page.getByRole("button", { name: "想法", exact: true }).click();
  const card = page.locator(".d1-brief-card.is-peer");
  const reader = page.getByRole("dialog", { name: "同伴分享的想法" });
  await card.click();
  await expect(reader).toContainText(brief);
  hold = true;
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(page.getByText(brief, { exact: true })).toHaveCount(0);
  const refresh = page.waitForRequest(rpc + "get_negotiation_detail");
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await refresh;
  await expect(page.getByText(brief, { exact: true })).toHaveCount(0);
  release();
  await card.click();
  await expect(reader).toContainText(brief);
  await page.clock.fastForward(31_000);
  await expect(page.getByText(brief, { exact: true })).toHaveCount(0);
  await expect(page.getByRole("switch", { name: "允许同伴查看这段话" })).toBeDisabled();
});

test("海边约定弹窗盖住回信时不发送已读，关闭后才确认当前正文", async ({ page }) => {
  await fixture(page);
  const read: string[] = [];
  const now = Date.now();
  const body = "被弹窗暂时遮住的回信";
  const state = {
    activeBottle: null,
    lastPickDate: null,
    todayKey: new Date(now + 28_800_000).toISOString().slice(0, 10),
    cooldownUntil: null,
  };
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => { release = resolve; });
  await page.route(rpc + "**", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const action = req.url().split("/").pop();
    if (action === "drift_get_state")
      return route.fulfill({ headers, json: {
        ...state, unreadEchoCount: read.length ? 0 : 1,
        latestEcho: read.length ? null : { id: source, body },
      } });
    if (action === "drift_list_history") {
      await waiting;
      return route.fulfill({ headers, json: [{
        id: source, mood: "平静", body: "测试瓶子", createdAt: now - 60_000,
        cursorAt: new Date(now).toISOString(),
        echoReply: { body, unread: true, alias: "旅人", repliedAt: now },
      }] });
    }
    if (action === "drift_mark_echo_read") {
      read.push(...req.postDataJSON().p_ids);
      return route.fulfill({ headers, json: null });
    }
    return route.fallback();
  });
  await page.goto("/plaza/sea?tab=thrown");
  await page.getByRole("button", { name: "海边约定" }).click();
  release();
  const reply = page.getByText(body, { exact: true });
  await expect(reply).toBeAttached();
  await reply.evaluate((node) => node.scrollIntoView({ block: "center" }));
  await expect(reply).toBeInViewport();
  await page.evaluate(() => new Promise<void>((resolve) =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  expect(read).toEqual([]);
  await page.getByRole("button", { name: "知道了" }).click();
  await reply.scrollIntoViewIfNeeded();
  await expect.poll(() => read).toEqual([source]);
});
