import { test, expect } from "@playwright/test";
import { fixture, solo, space, stamp } from "../e2e-shared/memory-fixture";

test("两张空间卡片共用一次请求，显示各自的提醒", async ({ page }) => {
  await fixture(page);
  const requests: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "OPTIONS") return;
    const name = new URL(req.url()).pathname.split("/").pop() ?? "";
    if (
      [
        "relationships",
        "space_directory",
        "space_card_list",
        "space_home",
        "space_cards",
        "get_space_summary",
        "negotiations",
        "relationship_members",
      ].includes(name)
    )
      requests.push(name);
  });
  await page.goto("/spaces");
  const footer = page.locator(".d1-space-foot");
  await expect(footer).toHaveCount(2);
  await expect(footer.first()).toContainText("1 张心意卡等你回应");
  await expect(footer.last()).toContainText("等待对方加入");
  expect(requests).toEqual(["space_directory"]);
  await footer.last().click();
  await expect(page).toHaveURL(new RegExp(solo + "/invite$"));
});

test("空间首页只读取预览，版本变化时补位，切换空间不会残留约定", async ({
  page,
}) => {
  const { calls } = await fixture(page);
  // Keep Postgres silent so the one-shot HTTP fallback is deterministic.
  // Complete it before testing the independent online revision check.
  await page.routeWebSocket("ws://127.0.0.1:54321/**", () => {});
  const headers = { "access-control-allow-origin": "*" };
  let revision = 1;
  const items = [1, 2, 3, 4].map((i) => ({
    id: "50000000-0000-4000-8000-00000000000" + i,
    title: "约定" + i,
    origin: "card",
    created_at: stamp,
    mine: false,
    peer: true,
    done: false,
    card_id: "60000000-0000-4000-8000-00000000000" + i,
  }));
  await page.route("**/rest/v1/rpc/space_home", (route) => {
    const req = route.request();
    if (req.method() !== "POST" || req.postDataJSON().p_relationship !== space)
      return route.fallback();
    calls.push("POST space_home");
    return route.fulfill({
      headers,
      json: {
        members: 2,
        peerAvatar: 1,
        alerts: 0,
        received: 1,
        open: null,
        emotionCount: 2,
        clock: String(revision),
        items: items.slice(revision - 1, revision + 2),
      },
    });
  });
  await page.route("**/rest/v1/rpc/agenda_clock", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    return route.fulfill({ headers, json: String(revision) });
  });
  await page.goto("/spaces/" + space);
  await expect(page.getByRole("checkbox")).toHaveCount(3);
  await expect(
    page.getByRole("checkbox", { name: "完成约定：约定1" }),
  ).toBeEnabled();
  await expect.poll(() => calls.filter(x => x === "POST space_home").length).toBe(2);
  expect(
    calls.filter((x) =>
      /^POST (space_home|space_directory|space_card_list|space_cards|get_space_summary|list_relationship_agreements)$/.test(
        x,
      ),
    ),
  ).toEqual(["POST space_home", "POST space_home"]);
  revision++;
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(
    page.getByRole("checkbox", { name: "完成约定：约定4" }),
  ).toBeVisible();
  await expect(page.getByText("约定1", { exact: true })).toHaveCount(0);
  expect(calls.filter((x) => x === "POST space_home")).toHaveLength(3);
  await page.locator(".d1-space-top .back").click();
  await page.getByRole("link", { name: "进入等你加入的小空间" }).click();
  await expect(page.getByText("还没有邀请对方", { exact: true })).toBeVisible();
  await expect(page.getByRole("checkbox")).toHaveCount(0);
  expect(calls).not.toContain("POST list_relationship_agreements");
});
