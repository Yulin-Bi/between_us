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
  chatTimings: {
    windowMinutes: 60, failed: 1, cancelled: 2,
    stream: {
      completed: 5,
      firstModelText: { samples: 5, p50Ms: 220, p95Ms: 365 },
      firstAnswer: { samples: 5, p50Ms: 235, p95Ms: 380 },
      save: { samples: 5, p50Ms: 8, p95Ms: 25 },
    },
    buffered: {
      completed: 3,
      firstModelText: { samples: 0, p50Ms: null, p95Ms: null },
      firstAnswer: { samples: 3, p50Ms: 780, p95Ms: 950 },
      save: { samples: 3, p50Ms: 9, p95Ms: 26 },
    },
  },
  scheduler: {
    enabled: true, heartbeatMinutes: 60, lastSuccessCst: now,
    memoryWake: { listening: true, notifications: 731, earlyPolls: 14, disconnects: 0 },
  },
  database: {
    connected: true,
    activity: { messagesTotal: 305 },
    queues: {
      waiting: {
        vectors: { count: 3, oldestCst: now },
        reviews: { count: 2, oldestCst: now },
        adviceSources: { count: 0, oldestCst: null, readyBatches: 0, waitingThresholdCount: 2, waitingThresholdOldestCst: "2026-12-08 16:00 CST" },
        memoryEvents: { count: 1, oldestCst: now },
      },
      portraitChanges: { count: 7, byStatus: { queued: 4, retry_due: 2, backoff: 1 }, oldestCst: "2026-12-08 16:00 CST" },
      workerState: { trackedUsers: 3, latestConsolidationCst: now },
    },
    trend7d: [{ label: "12-11", fullDate: "2026-12-11", messages: 12 }],
  },
};

async function openDashboard(page: Page) {
  const control = { busy: false, snapshotFailed: false, databaseDown: false, probesDown: false, jobsView: "", queueMode: "visible", timings: "available", adviceBacklog: false };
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
      if (control.busy) return route.fulfill({ json: {
        ...overview,
        agentTraffic: { active: 10, completed: 90, peakPerSecond: 8, limited: 2, interrupted: 1, serverErrors: 3, samples: 90, p95Ms: 903 },
        embeddingCalls: { requestsLast60s: 31, rateLimitedLast60s: 2, requests: 732, rateLimited: 9, retries: 18, cooldownBlocked: 7 },
        requestTimings: { auth: { samples: 5, p95Ms: 52 }, aiQueue: { samples: 2, p95Ms: 321 } },
        foregroundAI: { active: 8, limit: 8, waiting: 2, queue_limit: 16, peak_active: 8, peak_waiting: 6, rejected: 3, timed_out: 1 },
        database: { ...overview.database, db: { totalConnections: 66, activeConnections: 8, connectionLimit: 80, reservedConnections: 3, lockWaits: 1 } },
      } });
      if (control.timings === "missing") return route.fulfill({ json: { ...overview, chatTimings: undefined } });
      if (control.timings === "empty") return route.fulfill({ json: {
        ...overview, chatTimings: { ...overview.chatTimings, stream: { completed: 0 }, buffered: { completed: 0 } },
      } });
      if (control.adviceBacklog) {
        return route.fulfill({ json: {
          ...overview,
          database: {
            ...overview.database,
            queues: {
              ...overview.database.queues,
              waiting: {
                ...overview.database.queues.waiting,
                adviceSources: {
                  count: 3,
                  oldestCst: "2026-12-11 19:00 CST",
                  readyBatches: 1,
                  waitingThresholdCount: 2,
                  waitingThresholdOldestCst: "2026-12-08 16:00 CST",
                },
              },
            },
          },
        } });
      }
      if (control.queueMode === "limited") {
        const queues = { waiting: {}, portraitChanges: null, adviceJobs: null, workerState: null };
        return route.fulfill({ json: { ...overview, database: { ...overview.database, queues } } });
      }
      return route.fulfill({ json: control.databaseDown ? { ...overview, database: { connected: false } } : overview });
    }
    if (url.pathname === "/v1/admin/jobs") {
      control.jobsView = url.searchParams.get("view") ?? "";
      const jobs = { connected: true, reviewJobs: [], adviceJobs: [], deletionRequests: [] };
      if (control.queueMode === "legacy") return route.fulfill({ json: jobs });
      if (control.queueMode === "limited") return route.fulfill({ json: { ...jobs, adviceJobsAvailable: false, memoryJobs: null } });
      const memoryJobs = [
        { kind: "portrait", status: "retry_due", count: 2 },
        { kind: "shared", status: "expired", count: 1 },
        ...(control.jobsView === "recent" ? [
          { kind: "portrait", status: "queued", count: 4 },
          { kind: "portrait", status: "backoff", count: 1 },
          { kind: "purge", status: "done", count: 12 },
        ] : []),
      ].map((row) => ({ ...row, oldestCst: "2026-12-08 16:00 CST", newestCst: now, ownerId: "private-id" }));
      return route.fulfill({ json: { ...jobs, memoryJobs } });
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
  await expect(page.locator("#badge-jobs")).toHaveText("6");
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

test("separates portrait changes from due events and groups memory queue states on narrow screens", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const { pageErrors } = await openDashboard(page);
  await expect(page.locator("#badge-jobs")).toHaveText("6");
  await expect(page.getByText("画像变更积压")).toHaveCount(0);
  await page.getByRole("button", { name: /任务与巡检/ }).click();
  await expect(page.locator("#worker-summary-kv")).toContainText("7 条 · 等待重试 1 条");
  await expect(page.locator("#worker-summary-kv .kv").filter({ hasText: "最近画像整理" })).toContainText("2026-12-11 21:32");
  const queue = page.getByRole("region", { name: "记忆队列" });
  await expect(queue.getByRole("row", { name: /画像变更.*可重试/ }).locator(".num")).toHaveText("2");
  await expect(queue.getByRole("row", { name: /共同记忆提取.*执行超时/ })).toBeVisible();
  await expect(queue).not.toContainText("待筛选");
  await page.getByRole("button", { name: "最近任务" }).click();
  await expect(queue.getByRole("row", { name: /画像变更.*待筛选/ })).toBeVisible();
  await expect(queue.getByRole("row", { name: /记忆清理.*已完成/ }).locator(".num")).toHaveText("12");
  await expect(queue).not.toContainText("private-id");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
  expect(pageErrors).toEqual([]);
});

test("distinguishes a missing queue report and restricted access from empty queues", async ({ page }) => {
  const { control, pageErrors } = await openDashboard(page);
  control.queueMode = "legacy";
  await page.getByRole("button", { name: /任务与巡检/ }).click();
  await expect(page.locator("#memory-jobs-tbody")).toContainText("当前服务未提供记忆队列统计");
  control.queueMode = "limited";
  await page.getByRole("button", { name: "最近任务" }).click();
  await expect(page.locator("#memory-jobs-tbody")).toContainText("当前连接无法完整读取记忆队列");
  await expect(page.locator("#advice-jobs-tbody")).toContainText("当前连接无法完整读取建议任务");
  await page.getByRole("button", { name: "运行总览", exact: true }).click();
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(page.getByText("部分队列统计不可用", { exact: true })).toBeVisible();
  await expect(page.locator("#badge-jobs")).toBeEmpty();
  expect(pageErrors).toEqual([]);
});

test("reports streamed and committed timings separately and never invents missing model latency", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const { control, pageErrors } = await openDashboard(page);
  await page.getByRole("button", { name: "基础设施", exact: true }).click();
  const panel = page.locator("#chat-timing-detail");
  await expect(panel).toContainText("流式 5 · 缓冲 3 · 失败 1 · 中断 2");
  const model = panel.getByRole("row", { name: /收到模型首段/ });
  await expect(model.locator("td")).toHaveText(["收到模型首段", "220 / 365", "5", "—", "0"]);
  const answer = panel.getByRole("row", { name: /发出正文首段/ });
  await expect(answer.locator("td")).toHaveText(["发出正文首段", "235 / 380", "5", "780 / 950", "3"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
  control.timings = "empty";
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(panel).toContainText("暂无完成的回复");
  control.timings = "missing";
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(panel).toContainText("当前服务未提供耗时统计");
  expect(pageErrors).toEqual([]);
});

test("shows capacity warnings and preserves unknown traffic measurements", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const { control, pageErrors } = await openDashboard(page);
  await expect(page.locator("#infra-kv")).toContainText("暂无样本");
  await expect(page.getByText("数据库连接接近上限", { exact: true })).toHaveCount(0);
  control.busy = true;
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(page.getByText("数据库连接接近上限", { exact: true })).toBeVisible();
  await expect(page.getByText("前台 AI 请求排队中", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "基础设施", exact: true }).click();
  await expect(page.locator("#infra-kv")).toContainText("66 / 80");
  await expect(page.locator("#infra-kv")).toContainText("903 ms（90 次）");
  await expect(page.locator("#provider-kv")).toContainText("2 / 16");
  await expect(page.locator("#provider-kv")).toContainText("52 ms（5 次）");
  await expect(page.locator("#provider-kv")).toContainText("321 ms（2 次）");
  await expect(page.locator("#provider-kv")).toContainText("31 / 2");
  await expect(page.locator("#provider-kv")).toContainText("732 / 9");
  await expect(page.locator("#provider-kv")).toContainText("18 / 7");
  await expect(page.locator("#worker-summary-kv")).toContainText("待处理到期向量变更");
  await expect(page.locator("#worker-summary-kv")).toContainText("监听中 · 定时轮询兜底");
  await expect(page.locator("#worker-summary-kv")).toContainText("731 / 14");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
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

test("separates advice sources waiting on gates from true overdue backlog alerts", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const { control, pageErrors } = await openDashboard(page);
  // Default fixture has 2 items waiting on trigger gates for >3 days, 0 ready backlog:
  // must stay healthy ("服务就绪") with zero backlog alerts and badge = 6 (excluding gate-waiting items).
  await expect(page.locator("#status-label")).toHaveText("服务就绪");
  await expect(page.getByText("建议来源积压", { exact: true })).toHaveCount(0);
  await expect(page.locator("#badge-jobs")).toHaveText("6");
  await page.getByRole("button", { name: /任务与巡检/ }).click();
  await expect(page.locator("#worker-summary-kv .kv").filter({ hasText: "待处理建议来源（已到发送时间）" })).toContainText("0 项");
  await expect(page.locator("#worker-summary-kv .kv").filter({ hasText: "建议来源（等待条件或下个窗口）" })).toContainText("2 条 · 最早写入 3 天 5 小时前");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);

  // Once a batch satisfies trigger gates and misses its send window past 2*cadence, alert fires.
  control.adviceBacklog = true;
  await page.getByRole("button", { name: "运行总览", exact: true }).click();
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(page.locator("#status-label")).toHaveText("运行需关注");
  await expect(page.locator("#badge-jobs")).toHaveText("9");
  await expect(page.getByText("建议来源积压", { exact: true })).toBeVisible();
  await expect(page.locator("#issue-list")).toContainText("1 批（3 项）已到发送时间，尚未处理，最早已等待 2 小时 32 分。");
  await page.getByRole("button", { name: /任务与巡检/ }).click();
  await expect(page.locator("#worker-summary-kv .kv").filter({ hasText: "待处理建议来源（已到发送时间）" })).toContainText("1 批（3 项） · 最早等待 2 小时 32 分");
  await expect(page.locator("#worker-summary-kv .kv").filter({ hasText: "建议来源（等待条件或下个窗口）" })).toContainText("2 条 · 最早写入 3 天 5 小时前");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
  expect(pageErrors).toEqual([]);
});
