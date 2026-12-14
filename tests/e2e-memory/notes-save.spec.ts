import { test, expect } from "@playwright/test";
import { fixture } from "../e2e-shared/memory-fixture";

const space = "20000000-0000-4000-8000-000000000001";
const id = "30000000-0000-4000-8000-000000000001";
const headers = { "access-control-allow-origin": "*" };

test("情绪海提交时继续输入，保留新草稿，返回空间立即刷新计数", async ({
  page,
}) => {
  await fixture(page);
  let saved = false;
  let submitted = false;
  let summaryCalls = 0;
  let resolve!: () => void;
  const writing = new Promise<void>((done) => {
    resolve = done;
  });
  const row = {
    id,
    relationship_id: space,
    content: "第一段",
    mood: "平静",
    created_at: new Date().toISOString(),
    revision: 1,
  };
  await page.route(
    "http://127.0.0.1:54321/rest/v1/rpc/space_cards",
    (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      summaryCalls++;
      return route.fulfill({
        headers,
        json: {
          [space]: {
            members: 2,
            received: 0,
            open: 0,
            peerAvatar: 1,
            alerts: 0,
            emotionCount: Number(saved),
          },
        },
      });
    },
  );
  await page.route(
    "http://127.0.0.1:54321/rest/v1/private_notes?*",
    async (route) => {
      const req = route.request();
      if (req.method() === "GET")
        return route.fulfill({ headers, json: saved ? [row] : [] });
      return route.fallback();
    },
  );
  await page.route(
    "http://127.0.0.1:54321/rest/v1/rpc/create_private_note",
    async (route) => {
      const req = route.request();
      if (req.method() !== "POST") return route.fallback();
      expect(req.postDataJSON().p_content).toBe("第一段");
      submitted = true;
      await writing;
      saved = true;
      return route.fulfill({ headers, json: row });
    },
  );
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
  await page.route(
    "http://127.0.0.1:54321/rest/v1/private_notes?*",
    (route) => {
      const req = route.request();
      if (req.method() === "GET")
        return route.fulfill({
          headers,
          json: removed
            ? []
            : [
                {
                  id,
                  relationship_id: space,
                  content: "旧记录",
                  mood: "平静",
                  created_at: new Date().toISOString(),
                  revision: 7,
                },
              ],
        });
      if (req.method() !== "PATCH") return route.fallback();
      const args = new URL(req.url()).searchParams;
      expect(args.get("id")).toBe("eq." + id);
      expect(args.get("revision")).toBe("eq.7");
      expect(args.get("select")).toContain("revision");
      removed = true;
      return route.fulfill({ headers, json: [] });
    },
  );
  await page.goto(`/spaces/${space}/emotions`);
  await page.getByText("旧记录", { exact: true }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "编辑" }).click();
  const input = page.getByRole("textbox", { name: "此刻的想法" });
  await input.fill("另一端删除后的修改");
  await page.getByRole("button", { name: "保存修改" }).click();
  await expect(page.getByText(/已在别处修改或删除/)).toBeVisible();
  await expect(input).toHaveValue("另一端删除后的修改");
});

test("响应丢失后重试复用创建编号，主动再发同一内容使用新编号", async ({
  page,
}) => {
  await fixture(page);
  const ids: string[] = [];
  await page.route("**/rest/v1/rpc/create_private_note", async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.fallback();
    const input = req.postDataJSON();
    ids.push(input.p_id);
    if (ids.length === 1)
      return route.fulfill({
        status: 503,
        headers,
        json: { message: "response lost" },
      });
    return route.fulfill({
      headers,
      json: {
        id: input.p_id,
        relationship_id: space,
        content: input.p_content,
        mood: input.p_mood,
        created_at: new Date().toISOString(),
        revision: 1,
      },
    });
  });
  await page.goto("/spaces/" + space + "/emotions");
  const text = page.getByRole("textbox", { name: "此刻的想法" });
  const save = page.getByRole("button", { name: "保存", exact: true });
  await text.fill("相同正文");
  await save.click();
  await expect(page.getByText(/保存失败/)).toBeVisible();
  await save.click();
  await expect(text).toHaveValue("");
  await text.fill("相同正文");
  await save.click();
  await expect(text).toHaveValue("");
  expect(ids).toHaveLength(3);
  expect(ids[0]).toBe(ids[1]);
  expect(ids[2]).not.toBe(ids[1]);
});

test("编辑单条情绪不会重读历史分页，同时间游标带上界", async ({ page }) => {
  await fixture(page);
  const stamp = new Date().toISOString();
  const rows = Array.from({ length: 31 }, (_, ix) => ({
    id: "30000000-0000-4000-8000-" + String(100 - ix).padStart(12, "0"),
    content: "记录" + ix,
    mood: "平静",
    relationship_id: space,
    revision: 1,
    created_at: stamp,
  }));
  let reads = 0;
  await page.route("**/rest/v1/private_notes?*", async (route) => {
    const req = route.request();
    if (req.method() === "GET") {
      reads++;
      const args = new URL(req.url()).searchParams;
      const start =
        1 + rows.findIndex((row) => args.get("or")?.includes(row.id));
      if (start) expect(args.get("created_at")).toBe("lte." + stamp);
      return route.fulfill({ headers, json: rows.slice(start, start + 16) });
    }
    if (req.method() === "PATCH") {
      rows[0].content = "修改后的记录";
      rows[0].revision++;
      return route.fulfill({ headers, json: [rows[0]] });
    }
    return route.fallback();
  });
  await page.goto("/spaces/" + space + "/emotions");
  const next = page.getByRole("button", { name: "加载更早的记录" });
  await next.click();
  await expect(page.getByText("记录15", { exact: true })).toBeVisible();
  await next.click();
  await expect(page.getByText("记录30", { exact: true })).toBeVisible();
  expect(reads).toBe(3);
  await page.getByText("记录0", { exact: true }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "编辑" }).click();
  await page.getByLabel("此刻的想法").fill("修改后的记录");
  await page.getByRole("button", { name: "保存修改" }).click();
  await expect(page.getByText("修改后的记录", { exact: true })).toBeVisible();
  await expect(page.getByText("记录30", { exact: true })).toBeVisible();
  expect(reads).toBe(3);
});

test("远端删除备忘后保留草稿并可另存，编辑器不加载列表", async ({ page }) => {
  await fixture(page);
  await page.clock.install();
  let deleted = false,
    listReads = 0;
  const stamp = new Date().toISOString();
  const row = {
    id,
    content: "原文",
    kind: "memo",
    due_at: null,
    repeat_rule: null,
    completed_at: null,
    ai_opt_in: false,
    created_at: stamp,
    updated_at: stamp,
  };
  const writes: { id: string; content: string }[] = [];
  await page.route("**/rest/v1/personal_items**", async (route) => {
    const req = route.request();
    if (req.method() === "GET") {
      if (!new URL(req.url()).searchParams.has("id")) listReads++;
      return route.fulfill({ headers, json: deleted ? [] : [row] });
    }
    if (req.method() === "POST") {
      writes.push(req.postDataJSON());
      return route.fulfill({ headers, json: [] });
    }
    return route.fallback();
  });
  await page.goto("/memo/edit/" + id);
  const input = page.getByLabel("个人记录内容");
  await expect(input).toHaveValue("原文");
  await input.fill("本地草稿");
  deleted = true;
  await page.clock.fastForward(125000);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByText(/这条记录已在别处删除/)).toBeVisible();
  await expect(input).toHaveValue("本地草稿");
  expect(listReads).toBe(0);
  await page.getByRole("button", { name: "另存为新记录" }).click();
  await page.getByRole("button", { name: "保存", exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].id).not.toBe(id);
  expect(writes[0].content).toBe("本地草稿");
});
