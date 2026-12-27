import { test, expect } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import {
  fixture,
  owner,
  peer,
  space,
  source,
  stamp,
  pattern,
} from "../e2e-shared/memory-fixture";

const topicId = "50000000-0000-4000-8000-000000000001";
// 生活日历的「今天」格与说明信的日期取真实时钟，固定到基准采集日，
// 避免基准随运行日期漂移；重新采集基准时同步更新此时间。
const clockPinned = new Set(["calendar", "feedback"]);
const baselineDate = "2026-11-03T12:00:00+08:00";
const scenarios = [
  ["welcome", "/welcome"],
  ["register", "/register"],
  ["reset", "/reset"],
  ["spaces", "/spaces"],
  ["space", `/spaces/${space}`],
  ["space-settings", `/spaces/${space}/manage`],
  ["invite", `/spaces/${space}/invite`],
  ["journal", `/spaces/${space}/emotions`],
  ["cards", `/spaces/${space}/cards`],
  ["compose-note", `/spaces/${space}/cards/new/message`],
  ["compose-invite", `/spaces/${space}/cards/new/invitation`],
  ["agreements", `/spaces/${space}/tasks`],
  ["assistant", `/spaces/${space}/assistant`],
  ["decisions", `/spaces/${space}/negotiations`],
  ["compose-decision", `/spaces/${space}/negotiations/new`],
  ["decision", `/negotiations/${topicId}`],
  ["memo", "/memo"],
  ["memo-new", "/memo/new"],
  ["settings", "/settings"],
  ["profile", "/settings/profile"],
  ["privacy", "/settings/privacy"],
  ["ai", "/settings/ai"],
  ["guide", "/guide"],
  ["feedback", "/settings/feedback"],
  ["calendar", "/settings/calendar"],
  ["review", "/settings/reviews/memo"],
  ["memory", "/settings/memory"],
  ["preferences", "/settings/memory/preferences"],
  ["portrait", "/settings/memory/portrait"],
  ["memory-detail", `/settings/memory/portrait/${pattern.id}`],
  ["shared-memory", `/settings/memory/spaces/${space}`],
  ["advice", "/memo?filter=advice"],
] as const;

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => console.error(error.message));
  const app = await fixture(page);
  app.adviceItems.push({
    id: "advice-style",
    relationship_id: space,
    title: "给彼此留一点轻松的时间",
    advice:
      "今晚一起散步，听听彼此今天的小事。\n\n不急着解决问题，先从陪伴开始。",
    accepted: true,
    is_read: true,
    created_at: stamp,
  });
  await page.addInitScript((uid) => {
    localStorage.setItem(`zhijian-welcome-suggestion-${uid}`, "hidden");
  }, owner);
  await page.route("http://127.0.0.1:54321/**", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      name = url.pathname.split("/").pop();
    if (req.method() === "OPTIONS") return route.fallback();
    const topic = {
      id: topicId,
      relationship_id: space,
      created_by: owner,
      topic: "周末怎样留一点相处的时间？",
      status: "COLLECTING",
      current_version: 1,
      created_at: stamp,
      expires_at: "2099-01-01T00:00:00Z",
    };
    const user = {
      id: owner,
      email: "style@example.test",
      created_at: stamp,
      user_metadata: { zhijian_profile: { nickname: "测试者", avatar: 0 } },
    };
    let data: unknown;
    if (name === "user") data = user;
    else if (name === "review_runtime") data = { ready: true };
    else if (name === "deletion_requests") data = null;
    else if (name === "list_negotiation_topics")
      data = { items: [topic], attention: topic, pendingCount: 1, clock: "1" };
    else if (name === "get_negotiation_detail")
      data = {
        n: { ...topic, retry_required: false, attempt_count: 0, shareable: true },
        c: null,
        proposals: [], contributionVersions: [], votes: [],
      };
    else if (name === "agenda_clock") data = "1";
    else if (name === "list_relationship_agreements")
      data = { items: [], counts: { ongoing: 0, done: 0, negotiation: 0 }, clock: "1" };
    else if (name === "drift_get_state")
      data = {
        activeBottle: null, unreadEchoCount: 0, latestEcho: null,
        lastPickDate: null, todayKey: stamp.slice(0, 10), cooldownUntil: null,
      };
    else if (name === "plaza_get_activity_summary") data = {};
    else if (name === "chat_threads_page") data = [];
    else if (name === "ai_permissions")
      data = ["memo", "emotion"].map((scope) => ({
        scope,
        enabled: true,
        auto_enabled: true,
        cadence_days: scope === "memo" ? 7 : 5,
        version: 1,
        next_run_at: "2026-11-10T12:00:00Z",
      }));
    else if (name === "relationship_wish_cards" && req.method() !== "HEAD")
      data = [
        {
          id: source,
          relationship_id: space,
          sender_id: peer,
          recipient_id: owner,
          kind: "message",
          revision: 1,
          public_content: "谢谢你认真听我说话，这段陪伴对我很重要。",
          status: "sent",
          created_at: stamp,
        },
      ];
    else return route.fallback();
    await route.fulfill({
      json: data,
      headers: {
        "access-control-allow-origin": "*",
        "access-control-expose-headers": "content-range",
        "content-range": "*/0",
      },
    });
  });
});

for (const [name, path] of scenarios)
  test(name, async ({ page }) => {
    if (clockPinned.has(name))
      await page.clock.install({ time: baselineDate });
    await page.goto(path);
    await expect(page.locator("h1").first()).toBeVisible();
    await expect(page.getByText("组件渲染出错", { exact: true })).toHaveCount(
      0,
    );
    if (name === "advice") {
      await page.locator(".advice-feedback > summary").click();
      await page.getByRole("button", { name: "没帮助", exact: true }).click();
    }
    // Wait for queries that decide visible card/empty states before decoding their illustrations.
    await expect(
      page.locator("[aria-busy=true], .loading-indicator:visible, .memory-loading:visible"),
    ).toHaveCount(0);
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all(
        [...document.images]
          .filter((image) => image.checkVisibility())
          .map((image) => {
            image.loading = "eager";
            return image.decode().catch(() => undefined);
          }),
      );
    });
    // 反馈信的文楷字体是按需加载的：等信纸真正挂载后再取样式，
    // 否则会偶发拍到字体加载前的回退字体版本。
    if (name === "feedback") {
      await expect(page.locator(".review-postcard")).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
    }
    const styles = await page.locator(".app-main").evaluate((root) =>
      [...root.querySelectorAll("*")].map((element) => {
        const style = getComputedStyle(element);
        const properties = [
          "display",
          "position",
          "color",
          "backgroundColor",
          "fontFamily",
          "fontSize",
          "fontWeight",
          "lineHeight",
          "borderTopWidth",
          "borderTopColor",
          "borderRadius",
          "paddingTop",
          "paddingRight",
          "paddingBottom",
          "paddingLeft",
          "marginTop",
          "marginBottom",
          "gap",
          "width",
          "height",
          "boxShadow",
          "overflow",
          "opacity",
          "textAlign",
          "whiteSpace",
        ];
        return {
          tag: element.tagName,
          class: element.getAttribute("class"),
          values: properties.map((key) =>
            style.getPropertyValue(
              key.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase()),
            ),
          ),
        };
      }),
    );
    if (process.env.STYLE_CASCADE_REPORT) {
      const expected = JSON.parse(
        readFileSync(
          `tests/e2e-styles/snapshots/${test.info().project.name}/${name}.json`,
          "utf8",
        ),
      );
      const indices = styles.flatMap((item, index) =>
        JSON.stringify(item) === JSON.stringify(expected[index]) ? [] : [index],
      );
      const report = await page
        .locator(".app-main")
        .evaluate((root, indices) => {
          const rules: CSSStyleRule[] = [];
          const collect = (items: CSSRuleList) => {
            for (const rule of items) {
              if (
                rule instanceof CSSMediaRule &&
                !matchMedia(rule.conditionText).matches
              )
                continue;
              if (rule instanceof CSSStyleRule) rules.push(rule);
              else if ("cssRules" in rule)
                collect((rule as CSSGroupingRule).cssRules);
            }
          };
          for (const sheet of document.styleSheets) collect(sheet.cssRules);
          const elements = [...root.querySelectorAll("*")];
          return indices.map((index) => {
            const element = elements[index];
            return {
              index,
              path: [
                element,
                element.parentElement,
                element.parentElement?.parentElement,
              ]
                .filter(Boolean)
                .map((e) => e!.tagName + "." + e!.className),
              rules: rules
                .filter((rule) => {
                  try {
                    return element.matches(rule.selectorText);
                  } catch {
                    return false;
                  }
                })
                .map((rule) => rule.cssText),
            };
          });
        }, indices);
      writeFileSync(
        test.info().outputPath("cascade.json"),
        JSON.stringify(report, null, 2),
      );
    }
    expect
      .soft(JSON.stringify(styles, null, 2))
      .toMatchSnapshot(`${name}.json`);
    await expect(page).toHaveScreenshot(`${name}.png`, { fullPage: true });
  });
