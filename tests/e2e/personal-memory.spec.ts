import { test, expect, type Page } from "@playwright/test";
const key = "between-demo-personal-memory-v1";
const base = {
  version: 0,
  onboarding_status: "existing",
  analysis_enabled: false,
  paused: false,
  entries: [],
  memories: [],
};
async function stored(page: Page) {
  return page.evaluate((k) => JSON.parse(localStorage.getItem(k)!), key);
}

test("单题卡片滑动保存，分析开关只在分析与回顾即时生效", async ({ page }) => {
  await page.goto("/settings/memory");
  await expect(page.locator(".memory-cover")).toHaveCount(0);
  await page.getByRole("link", { name: /用户偏好/ }).click();
  await expect(page.getByRole("switch")).toHaveCount(0);
  await expect(page.getByText("没有标准答案", { exact: false })).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveCount(1);
  await page
    .getByRole("button", { name: "先陪着我，不急着给建议", exact: true })
    .click();
  await page.getByRole("button", { name: "下一题", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "发生分歧时，什么节奏更舒服？" }),
  ).toBeVisible();
  expect((await stored(page)).entries[0].value).toBe("先陪着我，不急着给建议");
  await page.getByRole("textbox").fill("先散步，再慢慢聊");
  const box = (await page.locator(".preference-slide").boundingBox())!;
  await page.mouse.move(box.x + box.width - 25, box.y + 22);
  await page.mouse.down();
  await page.mouse.move(box.x + 25, box.y + 22, { steps: 8 });
  await page.mouse.up();
  await expect(
    page.getByRole("heading", { name: "你喜欢怎样的建议语气？" }),
  ).toBeVisible();
  expect(
    (await stored(page)).entries.find(
      (e: { field: string }) => e.field === "conflict",
    ).value,
  ).toBe("先散步，再慢慢聊");
  await page.reload();
  await expect(page.getByRole("textbox")).toHaveValue("先陪着我，不急着给建议");
  const before = await stored(page);
  await page.goto("/settings/ai");
  const toggle = page.getByRole("switch", { name: "允许分析你的个人偏好" });
  await expect(toggle).toBeChecked();
  await toggle.click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(toggle).not.toBeChecked();
  const after = await stored(page);
  expect(after.version).toBe(before.version);
  expect(after.entries).toEqual(before.entries);
  await page.reload();
  await expect(toggle).not.toBeChecked();
  await toggle.click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "先不", exact: true })
    .click();
  await expect(toggle).not.toBeChecked();
  await page.goto("/settings/memory/portrait");
  await expect(
    page.getByRole("heading", { name: "尚未形成画像" }),
  ).toBeVisible();
  await expect(page.locator(".portrait-card")).toHaveCount(0);
  await expect(
    page.getByText("先陪着我，不急着给建议", { exact: false }),
  ).toHaveCount(0);
  await page.goto("/settings/ai");
  await toggle.click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(toggle).toBeChecked();
  expect((await stored(page)).entries).toEqual(before.entries);
});

test("触屏左右滑动保存当前答案并切换题目", async ({ page, context }) => {
  await page.goto("/settings/memory/preferences");
  await page.getByRole("textbox").fill("触屏第一题");
  const client = await context.newCDPSession(page);
  const swipe = async (left: boolean) => {
    const box = (await page.locator(".preference-slide").boundingBox())!;
    const start = left ? box.x + box.width - 24 : box.x + 24;
    const end = left ? box.x + 24 : box.x + box.width - 24;
    const y = box.y + 24;
    await client.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: start, y }] });
    for (let i = 1; i <= 8; i++) await client.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: start + (end - start) * i / 8, y }] });
    await client.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  };
  await swipe(true);
  await expect(page.getByRole("heading", { name: "发生分歧时，什么节奏更舒服？" })).toBeVisible();
  await page.getByRole("textbox").fill("触屏第二题");
  await swipe(false);
  await expect(page.getByRole("textbox")).toHaveValue("触屏第一题");
  expect((await stored(page)).entries.find((e: { field: string }) => e.field === "conflict").value).toBe("触屏第二题");
});

test("首次问卷逐题保存但不中途关闭，完成后不重复弹出", async ({ page }) => {
  await page.addInitScript(
    ({ key, base }) => {
      if (!localStorage.getItem(key))
        localStorage.setItem(
          key,
          JSON.stringify({ ...base, onboarding_status: "pending" }),
        );
    },
    { key, base },
  );
  await page.goto("/spaces/garden");
  const dialog = page.getByRole("dialog", { name: "认识一下你", exact: true });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("textbox").fill("需要陪伴时先听我说");
  await dialog.getByRole("button", { name: "下一题", exact: true }).click();
  await expect(dialog).toBeVisible();
  expect((await stored(page)).onboarding_status).toBe("pending");
  await page.reload();
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("textbox")).toHaveValue("需要陪伴时先听我说");
  await dialog.getByRole("button", { name: "第 5 题", exact: true }).click();
  await dialog.getByRole("textbox").fill("规律作息");
  await dialog.getByRole("button", { name: "完成", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page).toHaveURL(/\/spaces\/garden$/);
  await page.reload();
  await expect(dialog).not.toBeVisible();
  expect((await stored(page)).onboarding_status).toBe("completed");
});

test("跳过问卷保留当前已填内容，偏好不会隐式开启分析", async ({ page }) => {
  await page.addInitScript(
    ({ key, base }) => {
      if (!localStorage.getItem(key))
        localStorage.setItem(
          key,
          JSON.stringify({ ...base, onboarding_status: "pending" }),
        );
    },
    { key, base },
  );
  await page.goto("/spaces");
  const dialog = page.getByRole("dialog", { name: "认识一下你", exact: true });
  await dialog.getByRole("textbox").fill("先给我一点时间");
  await dialog.getByRole("button", { name: "以后再说", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  const data = await stored(page);
  expect(data.analysis_enabled).toBe(false);
  expect(data.entries[0].value).toBe("先给我一点时间");
  await page.reload();
  await expect(dialog).not.toBeVisible();
});

test("后台保存失败不阻塞切题，草稿保留并能重试", async ({ page }) => {
  await page.goto("/settings/memory/preferences");
  await page.getByRole("textbox").fill("重试后保存的偏好");
  await page.evaluate(() => {
    const set = Storage.prototype.setItem;
    let fail = true;
    Storage.prototype.setItem = function (k, v) {
      if (k === "between-demo-personal-memory-v1" && fail) { fail = false; throw Error("模拟保存失败"); }
      return set.call(this, k, v);
    };
  });
  await page.getByRole("button", { name: "下一题", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("模拟保存失败");
  await expect(page.getByRole("heading", { name: "发生分歧时，什么节奏更舒服？" })).toBeVisible();
  await page.getByRole("button", { name: "重试保存", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("button", { name: "上一题", exact: true }).click();
  await expect(page.getByRole("textbox")).toHaveValue("重试后保存的偏好");
  expect((await stored(page)).entries[0].value).toBe("重试后保存的偏好");
});

test("联网刷新不能让旧草稿覆盖另一个设备的答案", async ({ page, context }) => {
  test.setTimeout(60000);
  await page.addInitScript(
    ({ key, base }) => {
      if (!localStorage.getItem(key))
        localStorage.setItem(
          key,
          JSON.stringify({
            ...base,
            version: 1,
            entries: [
              {
                id: "a",
                field: "care",
                value: "原来的关心偏好",
                version: 1,
                suppressed: false,
              },
              {
                id: "b",
                field: "focus",
                value: "原来的目标",
                version: 1,
                suppressed: false,
              },
            ],
          }),
        );
    },
    { key, base },
  );
  await page.goto("/settings/memory/preferences");
  await page.getByRole("textbox").fill("本页尚未保存的草稿");
  await page.waitForTimeout(16000);
  await context.setOffline(true);
  await page.evaluate((key) => {
    const d = JSON.parse(localStorage.getItem(key)!);
    d.version++;
    d.entries[1].value = "另一设备的新目标";
    d.entries[1].suppressed = true;
    localStorage.setItem(key, JSON.stringify(d));
  }, key);
  await context.setOffline(false);
  await expect(
    page.getByRole("heading", { name: "已设为不再记忆" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "下一题", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("偏好已更新");
  await page.getByRole("button", { name: "上一题", exact: true }).click();
  await expect(page.getByRole("textbox")).toHaveValue("本页尚未保存的草稿");
  expect((await stored(page)).entries[1].value).toBe("另一设备的新目标");
});

test("画像仅显示分析来源，确认后仍保留在画像中", async ({ page }) => {
  await page.addInitScript(
    ({ key, base }) => {
      if (localStorage.getItem(key)) return;
      const common = {
        type: "pattern",
        version: 1,
        relationship_id: null,
        confirmation_state: "candidate",
        lifecycle_state: "active",
        updated_at: new Date().toISOString(),
        source_refs: [{ table: "personal_items", id: "source", version: 1 }],
      };
      localStorage.setItem(
        key,
        JSON.stringify({
          ...base,
          analysis_enabled: true,
          memories: [
            {
              ...common,
              id: "manual",
              source_kind: "user_confirmed",
              content: "不应重复展示的手填偏好",
            },
            {
              ...common,
              id: "inferred1",
              source_kind: "inferred",
              content: "用于测试的分析结果一",
            },
            {
              ...common,
              id: "inferred2",
              source_kind: "inferred",
              content: "用于测试的分析结果二",
            },
          ],
        }),
      );
    },
    { key, base },
  );
  await page.goto("/settings/memory/portrait");
  const cards = page.locator(".portrait-card");
  await expect(cards).toHaveCount(2);
  await expect(page.getByText("不应重复展示的手填偏好")).toHaveCount(0);
  await cards.first().click();
  await page.getByRole("button", { name: "符合我的情况" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(page.locator(".memory-detail-conclusion")).toContainText("已确认");
  await page.getByRole("button", { name: /^归档/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(cards).toHaveCount(1);
  await page.getByRole("button", { name: "已归档", exact: true }).click();
  await expect(cards).toHaveCount(1);
  await expect(cards.first()).toContainText("用于测试的分析结果一");
  await page.getByRole("button", { name: "当前画像", exact: true }).click();
  await cards.first().click();
  await page.getByRole("button", { name: /^不再记忆/ }).click();
  await page.getByRole("dialog").getByRole("button", { name: "确认", exact: true }).click();
  await expect(cards).toHaveCount(0);
});

for (const width of [375, 390])
  test(`个人记忆 ${width}px 明暗主题与卡片布局`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 844 });
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      for (const path of [
        "/settings/memory",
        "/settings/memory/preferences",
        "/settings/memory/portrait",
        "/settings/ai",
      ]) {
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expect
          .poll(() =>
            page.evaluate(
              () => document.documentElement.scrollWidth <= innerWidth,
            ),
          )
          .toBe(true);
        await page.screenshot({
          path: info.outputPath(
            `${path.split("/").pop()}-${width}-${colorScheme}.png`,
          ),
          fullPage: true,
        });
      }
    }
  });
