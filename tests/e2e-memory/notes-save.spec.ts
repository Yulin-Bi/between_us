import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

const space = "20000000-0000-4000-8000-000000000001";
const id = "30000000-0000-4000-8000-000000000001";
const headers = { "access-control-allow-origin": "*" };

test("情绪海提交时继续输入，保留新草稿，返回空间立即刷新计数", async ({ page }) => {
  await fixture(page);
  let saved = false;
  let submitted = false;
  let summaryCalls = 0;
  let resolve!: () => void;
  const writing = new Promise<void>((done) => { resolve = done; });
  const row = { id, relationship_id: space, content: "第一段", mood: "平静",
    created_at: new Date().toISOString(), revision: 1 };
  await page.route("http://127.0.0.1:54321/rest/v1/rpc/space_cards", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    summaryCalls++;
    return route.fulfill({ headers, json: { [space]: {
      members: 2, received: 0, open: 0, peerAvatar: 1, alerts: 0, emotionCount: Number(saved),
    } } });
  });
  await page.route("http://127.0.0.1:54321/rest/v1/private_notes?*", async (route) => {
    const req = route.request();
    if (req.method() === "GET") return route.fulfill({ headers, json: saved ? [row] : [] });
    if (req.method() !== "POST") return route.fallback();
    expect(req.postDataJSON().content).toBe("第一段");
    submitted = true;
    await writing;
    saved = true;
    return route.fulfill({ headers, json: row });
  });
  await page.goto("/spaces/" + space);
  await expect.poll(() => summaryCalls).toBeGreaterThan(0);
  await page.getByRole("link", { name: /情绪海/ }).click();
  const text = page.getByRole("textbox", { name: "此刻的想法" });
  await text.fill("第一段");
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect.poll(() => submitted).toBe(true);
  await text.fill("尚未提交的第二段");
  resolve();
  await expect(page.getByText("第一段", { exact: true })).toBeVisible();
  await expect(text).toHaveValue("尚未提交的第二段");
  const previous = summaryCalls;
  await page.locator(".journal-page .back").click();
  await expect(page.getByText("1 篇心情", { exact: true })).toBeVisible();
  expect(summaryCalls).toBeGreaterThan(previous);
});

test("编辑中的记录已被删除，零行更新应提示冲突并保留输入", async ({ page }) => {
  await fixture(page);
  let removed = false;
  await page.route("http://127.0.0.1:54321/rest/v1/private_notes?*", (route) => {
    const req = route.request();
    if (req.method() === "GET") return route.fulfill({ headers, json: removed ? [] : [{
      id, relationship_id: space, content: "旧记录", mood: "平静",
      created_at: new Date().toISOString(), revision: 7,
    }] });
    if (req.method() !== "PATCH") return route.fallback();
    const args = new URL(req.url()).searchParams;
    expect(args.get("id")).toBe("eq." + id);
    expect(args.get("revision")).toBe("eq.7");
    expect(args.get("select")).toContain("revision");
    removed = true;
    return route.fulfill({ headers, json: [] });
  });
  await page.goto(`/spaces/${space}/emotions`);
  await page.getByText("旧记录", { exact: true }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "编辑" }).click();
  const input = page.getByRole("textbox", { name: "此刻的想法" });
  await input.fill("另一端删除后的修改");
  await page.getByRole("button", { name: "保存修改" }).click();
  await expect(page.getByText(/已在别处修改或删除/)).toBeVisible();
  await expect(input).toHaveValue("另一端删除后的修改");
});
