import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";

const host = "http://admin.fixture.invalid";
const html = readFileSync(new URL("../../agent-server/app/admin_ui.html", import.meta.url), "utf8");
const now = "2026-12-11 21:32:00 CST";
const overview = {
  environment: "香港生产",
  allowContentPreview: false,
  system: {
    serverTimeCst: now, uptimeSeconds: 24_000,
    memory: { usedMb: 1024, totalMb: 4096, usedPercent: 25 },
    disk: { usedGb: 24, totalGb: 70, usedPercent: 34.3 },
    backups: {
      count: 1, available: true,
      latest: { filename: "zhijian-pg-fixture-new.dump", createdAtCst: now, ageHours: 2, sizeKb: 1024, stale: false },
      files: [],
      lastRestore: { archive: "zhijian-pg-fixture-restored.dump", checkedAtCst: "2026-12-09 03:02:00 CST" },
    },
  },
  providers: { llm: { model: "deepseek-flash", balance: { status: "available", balances: [{ currency: "CNY", total: "42.68" }] } } },
  modelCalls: { calls: 12, failed: 0, failureRate: 0, windowMinutes: 60 },
  scheduler: { enabled: true, heartbeatMinutes: 60, lastSuccessCst: now },
  database: {
    connected: true,
    activity: { messagesTotal: 305 },
    queues: { waiting: { reviews: { count: 2, oldestCst: now }, adviceSources: { count: 0 }, memoryEvents: { count: 1, oldestCst: now } } },
    trend7d: [{ label: "12-11", fullDate: "2026-12-11", messages: 12 }],
  },
};

async function openDashboard(page: Page) {
  const control = { snapshotFailed: false, databaseDown: false, probesDown: false, jobsView: "" };
  const writes: boolean[] = [];
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem("zhijian_admin_secret", "fixture-only"));
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== host) return route.abort();
    if (url.pathname === "/admin") return route.fulfill({ contentType: "text/html", body: html });
    if (url.pathname === "/ready") {
      return route.fulfill({
        status: control.probesDown ? 503 : 200,
        json: { status: control.probesDown ? "not_ready" : "ready", checks: { supabase_auth: "ok", postgrest: "ok", pgvector: control.probesDown ? "timeout" : "ok" } },
      });
    }
    if (url.pathname === "/v1/admin/overview") {
      if (control.snapshotFailed) return route.fulfill({ status: 503, json: { code: "fixture-down" } });
      return route.fulfill({ json: control.databaseDown ? { ...overview, database: { connected: false } } : overview });
    }
    if (url.pathname === "/v1/admin/jobs") {
      control.jobsView = url.searchParams.get("view") ?? "";
      return route.fulfill({ json: { connected: true, reviewJobs: [], adviceJobs: [], memoryBatches: [], deletionRequests: [] } });
    }
    if (url.pathname === "/v1/admin/workers/run") {
      const request = route.request().postDataJSON();
      writes.push(request.dryRun);
      return route.fulfill({ json: { results: { memory: { deletions_due: 2, deletions_done: 2 } } } });
    }
    return route.fulfill({ json: { connected: true, total: 0, items: [], collections: [] } });
  });
  await page.goto(`${host}/admin`);
  await expect(page.getByRole("heading", { name: "运行总览", exact: true })).toBeVisible();
  await expect(page.locator("#status-label")).toHaveText("服务就绪");
  return { control, writes, pageErrors };
}

test("distinguishes stale data, failing probes and unavailable database statistics", async ({ page }) => {
  const { control, pageErrors } = await openDashboard(page);
  await expect(page.locator("#badge-jobs")).toHaveText("3");
  const timestamp = await page.locator("#updated-at").innerText();
  control.snapshotFailed = true;
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(page.locator("#refresh-feedback")).toContainText("显示上次成功读取");
  await expect(page.locator("#updated-at")).toHaveText(timestamp);
  await expect(page.locator("#status-label")).toHaveText("运行需关注");

  control.snapshotFailed = false;
  control.databaseDown = true;
  control.probesDown = true;
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(page.getByText("pgvector 未就绪", { exact: true })).toBeVisible();
  await expect(page.getByText("pgvector · 超时", { exact: true })).toBeVisible();
  const tasks = page.locator("#overview-metrics article").filter({ hasText: "后台任务" });
  await expect(tasks.locator(".metric-value")).toHaveText("—");
  expect(pageErrors).toEqual([]);
});

test("shows the attention queue and keeps preview separate from execution", async ({ page }) => {
  const { control, writes, pageErrors } = await openDashboard(page);
  await page.getByRole("button", { name: /任务与巡检/ }).click();
  await expect.poll(() => control.jobsView).toBe("attention");
  await page.getByRole("button", { name: "最近任务" }).click();
  await expect.poll(() => control.jobsView).toBe("recent");
  await page.getByRole("button", { name: "预览影响" }).click();
  await expect(page.getByText("预览完成 · 未执行任务")).toBeVisible();
  await expect(page.getByText("已到期注销 2", { exact: true })).toBeVisible();
  expect(writes).toEqual([true]);

  await page.getByRole("button", { name: "执行任务", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText("处理已到期的账号注销");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  expect(writes).toEqual([true]);
  await page.getByRole("button", { name: "执行任务", exact: true }).click();
  await page.getByRole("button", { name: "确认执行" }).click();
  await expect(page.getByText("已清理账号 2", { exact: true })).toBeVisible();
  expect(writes).toEqual([true, false]);
  expect(pageErrors).toEqual([]);
});

test("separates backup generation from the last restore drill and fits narrow screens", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const { pageErrors } = await openDashboard(page);
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(await overflow()).toBe(0);
  await page.getByRole("button", { name: "基础设施", exact: true }).click();
  await expect(page.getByText("zhijian-pg-fixture-restored.dump", { exact: true })).toBeVisible();
  await expect(page.getByText("2026-12-09 03:02", { exact: true })).toBeVisible();
  expect(await overflow()).toBe(0);
  await page.getByRole("button", { name: "业务趋势", exact: true }).click();
  await page.getByRole("button", { name: "查看趋势", exact: true }).click();
  await expect(page.getByRole("heading", { name: "业务趋势", exact: true })).toBeVisible();
  expect(await overflow()).toBe(0);
  expect(pageErrors).toEqual([]);
});
