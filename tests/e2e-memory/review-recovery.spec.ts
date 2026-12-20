import { expect, test, type Page } from "@playwright/test";
import { fixture, owner } from "../e2e-shared/memory-fixture";

const letter = {
  id: "60000000-0000-4000-8000-000000000001",
  scope: "memo",
  title: "晚饭后的散步",
  summary: "这周你记下了晚饭后的散步。",
  advice: "下周也可以出去走一走。",
  source_count: 2,
  period_start: "2026-12-01T00:00:00Z",
  period_end: "2026-12-15T00:00:00Z",
  created_at: "2026-12-15T12:00:00Z",
};

async function reviewFixture(page: Page) {
  await fixture(page);
  const state = {
    permissionFailure: false,
    status: "running",
    permissions: 0,
    lists: 0,
    jobs: 0,
  };
  await page.route("http://127.0.0.1:54321/rest/v1/**", async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fallback();
    const url = new URL(req.url());
    const headers = { "access-control-allow-origin": "*" };
    switch (url.pathname.split("/").pop()) {
      case "ai_permissions":
        state.permissions++;
        if (state.permissionFailure)
          return route.fulfill({ status: 400, headers, json: { message: "权限暂不可读" } });
        return route.fulfill({
          headers,
          json: [{
            scope: "memo",
            enabled: true,
            auto_enabled: true,
            cadence_days: 14,
            version: 1,
            next_run_at: "2026-12-29T12:00:00Z",
          }],
        });
      case "personal_reviews":
        expect(url.searchParams.get("scope")).toBe("eq.memo");
        state.lists++;
        return route.fulfill({ headers, json: state.status === "done" ? [letter] : [] });
      case "review_jobs":
        expect(req.headers()["x-expected-user-id"]).toBe(owner);
        expect(url.searchParams.get("scope")).toBe("eq.memo");
        state.jobs++;
        return route.fulfill({
          headers,
          json: [{ status: state.status, period_end: letter.period_end }],
        });
      default:
        return route.fallback();
    }
  });
  return state;
}

test("回顾完成后只补读一次来信并停止轮询", async ({ page }) => {
  await page.clock.install();
  const state = await reviewFixture(page);
  await page.goto("/settings/reviews/memo");
  await expect(page.getByText(/你的回顾正在准备中/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "下一封来信，正在路上" })).toBeVisible();
  const initialLists = state.lists;
  state.status = "done";
  await page.clock.fastForward(31_000);
  await expect(page.getByRole("heading", { name: letter.title })).toBeVisible();
  await expect(page.getByText(/你的回顾正在准备中/)).toHaveCount(0);
  const finishedJobs = state.jobs;
  await page.clock.fastForward(62_000);
  expect(state.jobs).toBe(finishedJobs);
  expect(state.lists).toBe(initialLists + 1);
});

test("回顾权限暂不可读时不误报关闭，重试后原地显示来信", async ({ page }) => {
  const state = await reviewFixture(page);
  state.permissionFailure = true;
  state.status = "done";
  await page.goto("/settings/reviews/memo");
  const retry = page.getByRole("button", { name: "重试读取权限" });
  await expect(retry).toBeVisible();
  await expect(page.getByText(/自动回顾尚未开启|下一封来信，正在路上/)).toHaveCount(0);
  await expect(page.getByText(letter.title)).toHaveCount(0);
  const before = state.permissions;
  const lists = state.lists;
  state.permissionFailure = false;
  await retry.click();
  await expect(page.getByRole("heading", { name: letter.title })).toBeVisible();
  await expect(retry).toHaveCount(0);
  expect(state.permissions).toBe(before + 1);
  expect(state.lists).toBe(lists);
});
