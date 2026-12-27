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
const path = "/spaces/" + space + "/negotiations";

test("发起商量丢失响应时复用编号，成功后允许再次发起同一主题", async ({
  page,
}) => {
  await fixture(page);
  const ids: string[] = [];
  await page.route(endpoint, (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    ids.push(req.postDataJSON().requestId);
    if (ids.length === 1 || ids.length === 3)
      return route.fulfill({
        status: 503,
        headers,
        json: { message: "未确认发起结果" },
      });
    return route.fulfill({ headers, json: { id: ids.at(-1) } });
  });
  await page.route("**/rpc/list_negotiation_topics", (route) =>
    route.fulfill({
      headers,
      json: { items: [], attention: null, pendingCount: 0, clock: null },
    }),
  );
  await page.goto(path + "/new");
  const subject = page.getByLabel("商量的主题", { exact: true });
  const submit = page.getByRole("button", { name: "发起", exact: true });
  async function retry(revisedTopic?: string) {
    await subject.fill("周末散步");
    await submit.click();
    await expect(page.getByText("未确认发起结果")).toBeVisible();
    if (revisedTopic) await subject.fill(revisedTopic);
    await submit.click();
    await expect(page).toHaveURL(path);
  }
  await retry();
  await page.getByRole("link", { name: "发起商量" }).click();
  await retry("周末看展");
  expect(ids).toHaveLength(4);
  expect(ids[0]).toBeTruthy();
  expect(ids[1]).toBe(ids[0]);
  expect(ids[2]).not.toBe(ids[1]);
  expect(ids[3]).not.toBe(ids[2]);
});

async function mockDetail(page: Page, agreed = false) {
  await fixture(page);
  const c = {
    private_draft: "初稿",
    approved_at: agreed ? stamp : null,
    revoked_at: null,
    consent_version: 1,
    share_with_peer: false,
    brief_revision: source,
  };
  const n = {
    id: source,
    relationship_id: space,
    created_by: owner,
    topic: "周末散步",
    status: agreed ? "AGREED" : "COLLECTING",
    current_version: 1,
    expires_at: new Date(Date.now() + 86400000).toISOString(),
    created_at: stamp,
    retry_required: false,
    attempt_count: 0,
    shareable: true,
  };
  const proposals = agreed
    ? [
        {
          id: source,
          version: 1,
          title: "周末散步",
          description: "周日",
          status: "agreed",
          tasks_json: [],
          rationale_public: "",
        },
      ]
    : [];
  await page.route("**/rpc/get_negotiation_detail", (route) =>
    route.fulfill({
      headers,
      json: { n, c, proposals, contributionVersions: [], votes: [] },
    }),
  );
  return c;
}

test("草稿冲突保留本机输入，选择版本前禁止覆盖，重新提交默认不共享", async ({
  page,
}) => {
  const remote = await mockDetail(page);
  const updates: {
    brief: string;
    briefRevision: string;
    shareWithPeer?: boolean;
  }[] = [];
  await page.route(endpoint, (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    updates.push(route.request().postDataJSON());
    if (updates.length === 1) {
      remote.private_draft = "另一台设备的修改";
      remote.brief_revision = crypto.randomUUID();
      return route.fulfill({
        status: 409,
        headers,
        json: { message: "草稿已改变" },
      });
    }
    return route.fulfill({ headers, json: {} });
  });
  await page.goto("/negotiations/" + source);
  const draft = page.getByLabel("我的想法", { exact: true });
  const share = page.getByRole("switch", { name: /允许.*查看/ });
  const approve = page.getByRole("button", { name: "提交想法" });
  await draft.fill("本机意见");
  await share.click();
  await expect(share).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "保存草稿" }).click();
  await expect(page.getByText(/另一处更新了草稿/)).toBeVisible();
  await expect(draft).toHaveValue("本机意见");
  await expect(approve).toBeDisabled();
  await expect(share).toBeDisabled();
  await page.getByText("查看另一处草稿").click();
  await expect(page.getByText(remote.private_draft)).toBeVisible();
  await page.getByRole("button", { name: "保留本机输入" }).click();
  await expect(share).toHaveAttribute("aria-checked", "false");
  expect(updates).toHaveLength(1);
  await approve.click();
  await expect
    .poll(() => updates[1])
    .toMatchObject({
      brief: "本机意见",
      briefRevision: remote.brief_revision,
      shareWithPeer: false,
    });
});

test("回到页面发现另一处草稿时，可以放弃本机修改且不会自动写入", async ({
  page,
}) => {
  const remote = await mockDetail(page);
  let writes = 0;
  await page.route(endpoint, (route) => {
    writes++;
    return route.abort();
  });
  await page.goto("/negotiations/" + source);
  const draft = page.getByLabel("我的想法", { exact: true });
  await draft.fill("本机意见");
  remote.private_draft = "另一台设备的修改";
  remote.brief_revision = crypto.randomUUID();
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
  await page.getByRole("button", { name: "使用另一处草稿" }).click();
  await expect(draft).toHaveValue(remote.private_draft);
  await expect(draft).toBeEditable();
  expect(writes).toBe(0);
});

test("从已确认的共同建议直接查看协商共识，进行中列表不会误称无约定", async ({
  page,
}) => {
  await mockDetail(page, true);
  await page.route("**/rpc/list_relationship_agreements", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const items =
      route.request().postDataJSON().p_filter === "negotiation"
        ? [
            {
              id: source,
              origin: "negotiation",
              title: "周末散步",
              mine: null,
              peer: null,
              done: true,
              card_id: null,
              created_at: stamp,
            },
          ]
        : [];
    return route.fulfill({
      headers,
      json: {
        items,
        clock: "1",
        counts: { ongoing: 0, done: 0, negotiation: 1 },
      },
    });
  });
  await page.goto("/negotiations/" + source);
  await page.getByRole("link", { name: "查看我们的约定" }).click();
  await expect(page.getByRole("button", { name: /^协商/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(
    page.locator(".d1-agreement-todo-item.is-consensus"),
  ).toContainText("周末散步");
  await page.getByRole("button", { name: /^进行中/ }).click();
  await expect(
    page.getByText("双方确认的方案可以在「协商」中查看。"),
  ).toBeVisible();
});
