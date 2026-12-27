import { expect, test, type Page } from "@playwright/test";
import {
  fixture,
  owner,
  peer,
  solo,
  space,
  stamp,
} from "../e2e-shared/memory-fixture";

const headers = { "access-control-allow-origin": "*" };
const card = {
  id: "30000000-0000-4000-8000-000000000001",
  sender_id: peer,
  recipient_id: owner,
  relationship_id: space,
  revision: 1,
  public_content: "空档里的邀请",
  created_at: stamp,
  kind: "invitation",
  status: "sent",
};

// A successful socket join is distinct from the PostgreSQL filter being ready.
// Do not emit a row event for the gap write.
async function sockets(page: Page) {
  const ready = new Map<string, () => void>();
  await page.routeWebSocket("ws://127.0.0.1:54321/**", (ws) => {
    ws.onMessage((message) => {
      const frame = JSON.parse(message.toString());
      const tuple = Array.isArray(frame);
      const [join, ref, topic, type, payload] = tuple
        ? frame
        : [frame.join_ref, frame.ref, frame.topic, frame.event, frame.payload];
      if (type !== "phx_join") return;
      const filters = payload.config.postgres_changes.map(
        (f: object, i: number) => ({ ...f, id: i + 1 }),
      );
      if (filters[0].table === "membership_signals")
        expect(filters[0].filter).toBe("user_id=eq." + owner);
      const send = (ref: string | null, event: string, payload: unknown) =>
        ws.send(
          JSON.stringify(
            tuple
              ? [join, ref, topic, event, payload]
              : { join_ref: join, ref, topic, event, payload },
          ),
        );
      send(ref, "phx_reply", {
        status: "ok",
        response: { postgres_changes: filters },
      });
      ready.set(filters[0].table, () =>
        send(null, "system", {
          extension: "postgres_changes",
          status: "ok",
          message: "Subscribed",
        }),
      );
    });
  });
  return ready;
}

test("心意卡冷启动合并读取，补回订阅空档，成员撤权后隐藏历史", async ({
  page,
}) => {
  await fixture(page);
  const ready = await sockets(page);
  const calls: string[] = [];
  let revoked = false,
    inserted = false;
  await page.route("http://127.0.0.1:54321/**", async (route) => {
    const req = route.request();
    if (req.method() === "OPTIONS") return route.fallback();
    const path = new URL(req.url()).pathname.split("/").pop()!;
    calls.push(path);
    if (
      ["relationships", "space_member_profiles", "wish_card_page"].includes(
        path,
      )
    )
      expect(req.headers()["x-expected-user-id"]).toBe(owner);
    const present = inserted && !revoked;
    const data: Record<string, unknown> = {
      relationships: [
        { id: solo, name: "陪伴", type: "friend", is_companion: true },
        ...(revoked ? [] : [{ id: space, name: "朋友", type: "friend" }]),
      ],
      user: {
        id: owner,
        role: "authenticated",
        user_metadata: {},
        app_metadata: {},
      },
      space_member_profiles: revoked
        ? []
        : [{ user_id: peer, display_name: "同伴", avatar: 1 }],
      wish_card_page: {
        items: present ? [card] : [],
        waiting: present ? 1 : 0,
      },
    };
    await new Promise((resolve) => setTimeout(resolve, 170));
    return path in data
      ? route.fulfill({ headers, json: data[path] })
      : route.fallback();
  });
  await page.goto("/spaces/" + space + "/cards");
  await expect.poll(() => ready.size, { timeout: 15_000 }).toBe(2);
  await new Promise((resolve) => setTimeout(resolve, 250));
  inserted = true;
  for (const signal of ready.values()) signal();
  await expect(page.getByText(card.public_content)).toBeVisible();
  await expect(page.getByText("1 张邀请等你回应")).toBeVisible();
  await expect(page.getByText("同伴 · 小邀请")).toBeVisible();
  await expect
    .poll(() => calls.filter((x) => x === "space_member_profiles").length)
    .toBe(2);
  expect(calls.filter((x) => x === "wish_card_page")).toHaveLength(2);
  expect(calls.filter((x) => x === "relationships")).toHaveLength(2);
  expect(calls.length, calls.join(", ")).toBeLessThanOrEqual(8);
  revoked = true;
  ready.get("membership_signals")!();
  await expect(page.getByRole("alert")).toContainText(
    "空间不存在或暂时无法访问",
  );
  await expect(page.getByText(card.public_content)).toHaveCount(0);
});

test("超时兜底完成后，迟到的订阅就绪仍覆盖新增邀请", async ({ page }) => {
  await fixture(page);
  const ready = await sockets(page);
  let calls = 0;
  await page.route("**/rest/v1/rpc/wish_card_page", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const late = ++calls > 2;
    return route.fulfill({
      headers,
      json: { items: late ? [card] : [], waiting: late ? 1 : 0 },
    });
  });
  await page.goto("/spaces/" + space + "/cards");
  await expect.poll(() => calls).toBe(2);
  await expect(page.getByText(card.public_content)).toHaveCount(0);
  ready.get("relationship_wish_cards")!();
  await expect(page.getByText(card.public_content)).toBeVisible();
  expect(calls).toBe(3);
});

test("空间首页只在就绪后已有成功预览覆盖时省掉版本检查", async ({ page }) => {
  const { calls } = await fixture(page);
  const ready = await sockets(page);
  await page.goto("/spaces/" + space);
  await expect.poll(() => ready.size).toBe(2);
  await expect(
    page.getByRole("heading", { name: "一起慢慢走的日子" }),
  ).toBeVisible();
  for (const signal of ready.values()) signal();
  await expect
    .poll(() => calls.filter((x) => x === "POST space_home").length)
    .toBe(2);
  await new Promise((resolve) => setTimeout(resolve, 500));
  expect(calls).not.toContain("POST agenda_clock");
  // One new independent CDC acknowledgment after the preview must cause a check.
  ready.get("negotiations")!();
  await expect
    .poll(() => calls.filter((x) => x === "POST agenda_clock").length)
    .toBe(1);
});
