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
const question = "你希望什么时候再聊？";
const clarified = "周末先不聊工作，周一午休时再谈。";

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
    return route.fulfill({
      headers,
      json:
        request.action === "align"
          ? request.clarification
            ? { draft: clarified, question: null, contextUsed: false, referenceContext: false }
            : {
                question,
                draft,
                contextUsed: true,
                contextHint: "仅自己知道的细节",
              }
          : {},
    });
  });
  return { requests, c, n };
}

test("补充里的拒查在编辑确认稿后仍随审批提交", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await page.getByLabel("补充我的想法").fill("这次别参考我的近况");
  await page.getByRole("button", { name: "根据补充再整理" }).click();
  const editor = page.getByLabel("我的确认稿", { exact: true });
  await expect(editor).toHaveValue(clarified);
  await editor.fill("我们先商量一个时间。");
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(3);
  expect(requests[2]).toMatchObject({ action: "approve", referenceContext: false });
  expect(requests[2]).not.toHaveProperty("clarification");
});

test("改原稿或确认稿后重新选择分享，手动梳理无需模型", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  const toggle = page.getByRole("switch");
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

test("Mango 只追问一轮，不自动提交，问答不随双稿保存", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await expect(page.getByText(question)).toBeVisible();
  await expect(page.getByLabel("仅给我的提示")).toContainText(
    "仅自己知道的细节",
  );
  await expect(page.getByLabel("我的确认稿")).toHaveValue(draft);
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  await expect(page.getByRole("switch", { name: /近况/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "确认并提交" })).toBeDisabled();
  const clarification = "下周一午休后";
  await page.getByLabel("补充我的想法").fill(clarification);
  await page.getByRole("button", { name: "根据补充再整理" }).click();
  await expect(page.getByLabel("我的确认稿")).toHaveValue(clarified);
  await expect(page.getByLabel("补充我的想法")).toHaveCount(0);
  await expect(page.getByLabel("仅给我的提示")).toHaveCount(0);
  expect(requests).toHaveLength(2);
  expect(requests[0]).toMatchObject({
    action: "align",
    brief: original,
    briefRevision: source,
    version: 3,
  });
  expect(requests[1]).toMatchObject({
    action: "align",
    brief: original,
    question,
    clarification,
  });
  await page.getByRole("switch").click();
  await page.getByRole("button", { name: "分享原稿" }).click();
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(3);
  expect(requests[2]).toMatchObject({
    action: "approve",
    brief: clarified,
    originalBrief: original,
    shareWithPeer: true,
    shareOriginal: true,
  });
  expect(requests[2]).not.toHaveProperty("question");
  expect(requests[2]).not.toHaveProperty("clarification");
  for (const req of requests) {
    expect(req).not.toHaveProperty("useContext");
    expect(JSON.stringify(req)).not.toContain("仅自己知道的细节");
  }
});

const privateQuestion =
  "请补充一句你愿意用于协商的诉求，不需要说明私下的原因。";
const secret = "周五我要复诊，这件事请保密。";
const requestOnly = "我希望把聚会改到周六。";

async function askForPublicRequest(page: Page) {
  const { requests } = await setup(page);
  await page.route(endpoint, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    if (body.action !== "align") return route.fallback();
    requests.push(body);
    return route.fulfill({
      headers,
      json:
        body.clarification === requestOnly
          ? { draft: requestOnly, question: null }
          : { draft: "", question: privateQuestion, needsPublicRequest: true },
    });
  });
  await page.goto(path);
  await page.getByLabel("我的想法", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await expect(page.getByText(privateQuestion)).toBeVisible();
  await expect(page.getByRole("button", { name: "确认并提交" })).toBeDisabled();
  await expect(page.getByRole("switch")).toHaveCount(0);
  await expect(page.getByLabel("我的确认稿", { exact: true })).toHaveCount(0);
  return requests;
}

test("保密范围不明时可再次补充，保留原稿且不默认分享", async ({ page }) => {
  const requests = await askForPublicRequest(page);
  const input = page.getByLabel("补充我的想法");
  await input.fill("先别告诉他。");
  await page.getByRole("button", { name: "根据补充再整理" }).click();
  await expect(input).toHaveValue("");
  await expect(page.getByRole("button", { name: "确认并提交" })).toBeDisabled();
  await input.fill(requestOnly);
  await page.getByRole("button", { name: "根据补充再整理" }).click();
  await expect(page.getByLabel("我的确认稿", { exact: true })).toHaveValue(
    requestOnly,
  );
  await expect(page.getByRole("switch")).toHaveAttribute(
    "aria-checked",
    "false",
  );
  expect(requests).toHaveLength(3);
  expect(requests[2]).toMatchObject({
    brief: secret,
    question: privateQuestion,
    clarification: requestOnly,
  });
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(4);
  expect(requests[3]).toMatchObject({
    action: "approve",
    brief: requestOnly,
    originalBrief: secret,
    referenceOriginal: true,
    shareOriginal: false,
    shareWithPeer: false,
  });
  expect(requests[3]).not.toHaveProperty("clarification");
  expect(requests[3]).not.toHaveProperty("question");
});

test("保密追问可以改为手写，空稿不可提交，也可返回原稿", async ({ page }) => {
  const requests = await askForPublicRequest(page);
  await page.getByRole("button", { name: "跳过，自己改" }).click();
  const confirmed = page.getByLabel("我的确认稿", { exact: true });
  await expect(confirmed).toHaveValue("");
  await expect(page.getByRole("button", { name: "确认并提交" })).toBeDisabled();
  await confirmed.fill(requestOnly);
  await expect(page.getByRole("button", { name: "确认并提交" })).toBeEnabled();
  await page.getByRole("button", { name: "改用原稿" }).click();
  await expect(page.getByLabel("我的想法", { exact: true })).toHaveValue(
    secret,
  );
  expect(requests).toHaveLength(1);
});

test("跳过追问后可以编辑并仅分享确认稿", async ({ page }) => {
  const { requests } = await setup(page);
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await page.getByRole("button", { name: "跳过，自己改" }).click();
  await page.getByLabel("我的确认稿").fill(clarified);
  await page.getByRole("switch").click();
  await expect(page.locator(".brief-preview")).toContainText(clarified);
  await expect(page.locator(".brief-preview")).not.toContainText(original);
  await expect(page.locator(".brief-preview")).not.toContainText(
    "仅自己知道的细节",
  );
  await page.getByRole("button", { name: "确认并提交" }).click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1]).toMatchObject({
    action: "approve",
    brief: clarified,
    originalBrief: original,
    shareWithPeer: true,
    shareOriginal: false,
  });
});

test("跨端修改后，旧版整理结果不能写入新草稿", async ({ page }) => {
  const { c } = await setup(page);
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(endpoint, async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    await waiting;
    await route.fulfill({ headers, json: { draft, question } });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await expect(page.getByText("停止等待")).toBeVisible();
  c.private_draft = "另一处变动";
  c.brief_revision = crypto.randomUUID();
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(page.getByText(/另一处更新了草稿/)).toBeVisible();
  const done = page.waitForResponse(endpoint);
  release();
  await done;
  await page.getByRole("button", { name: "使用另一处草稿" }).click();
  await expect(page.getByLabel("我的想法", { exact: true })).toHaveValue(
    "另一处变动",
  );
  await expect(page.getByLabel("我的确认稿")).toHaveCount(0);
});

test("私人整理失败时可保留原稿，直接提交不申请近况", async ({ page }) => {
  const { requests } = await setup(page);
  await page.route(endpoint, async (route) => {
    if (
      route.request().method() !== "POST" ||
      route.request().postDataJSON().action !== "align"
    )
      return route.fallback();
    await route.fulfill({
      headers,
      status: 502,
      json: { message: "不可显示的服务详情" },
    });
  });
  await page.goto(path);
  await page.getByRole("button", { name: "让 Mango 帮我整理" }).click();
  await expect(page.getByRole("alert")).toContainText("自己整理后提交");
  await expect(page.getByLabel("我的想法", { exact: true })).toHaveValue(
    original,
  );
  await page.getByRole("button", { name: "提交想法" }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).toMatchObject({
    action: "approve",
    brief: original,
    originalBrief: original,
    shareWithPeer: false,
    shareOriginal: false,
  });
  expect(requests[0]).not.toHaveProperty("useContext");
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
