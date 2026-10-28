import { test, expect } from "@playwright/test";

test("偏好保存后开启分析才入画像；分析开关弹窗确认并即时生效", async ({
  page,
}) => {
  await page.goto("/settings");
  await page.getByRole("link", { name: /个人记忆 用户偏好与个人画像/ }).click();
  await page.getByRole("link", { name: /用户偏好 填写或修改/ }).click();
  const toggle = page.getByRole("switch", { name: "允许分析你的个人偏好" });
  await expect(toggle).not.toBeChecked();
  await page
    .getByRole("button", { name: "先陪着我，不急着给建议", exact: true })
    .click();
  await page.getByRole("button", { name: "保存偏好", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("已保存");
  // 未开启分析：画像不显示确认偏好。
  await page.goto("/settings/memory/portrait");
  await expect(
    page.getByRole("heading", { name: "还没有已确认偏好" }),
  ).toBeVisible();
  await expect(
    page.getByText("自动分析尚未开放。", { exact: false }),
  ).toBeVisible();
  // 开关即时生效：点击 → 弹窗确认 → 开启 → 刷新后仍保持。
  await page.goto("/settings/memory/preferences");
  await toggle.click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(toggle).toBeChecked();
  await page.reload();
  await expect(toggle).toBeChecked();
  await page.goto("/settings/memory/portrait");
  const card = page.locator(".portrait-card");
  await expect(card).toHaveCount(1);
  await expect(card).toContainText("先陪着我");
  await card.getByRole("button", { name: "不再记忆", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(card).toHaveCount(0);
  await page.getByRole("button", { name: "重新允许记忆" }).click();
  await expect(card).toHaveCount(1);
  await card.getByRole("button", { name: "归档", exact: true }).click();
  await expect(card).toHaveCount(0);
  // 同答案重复保存不会自动恢复。
  await page.goto("/settings/memory/preferences");
  await page.getByRole("button", { name: "保存偏好", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("已保存");
  await page.goto("/settings/memory/portrait");
  await expect(card).toHaveCount(0);
  // 修改答案形成新版本，重新参与分析。
  await page.goto("/settings/memory/preferences");
  await page
    .getByLabel("情绪低落时，你希望怎样被关心？", { exact: true })
    .fill("先散步，再慢慢聊");
  await page.getByRole("button", { name: "保存偏好", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("已保存");
  await page.goto("/settings/memory/portrait");
  await expect(card).toHaveCount(1);
  await expect(card).toContainText("先散步");
  await page.goto("/settings/memory/preferences");
  await page.reload();
  await expect(
    page.getByLabel("情绪低落时，你希望怎样被关心？", { exact: true }),
  ).toHaveValue("先散步，再慢慢聊");
  await page.getByRole("button", { name: "清空答案" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "确认", exact: true })
    .click();
  await expect(
    page.getByLabel("情绪低落时，你希望怎样被关心？", { exact: true }),
  ).toHaveValue("");
});

test("首次进入弹出小问卷，可跳过且刷新后不再打扰", async ({ page }) => {
  await page.addInitScript(() => {
    if (!localStorage.getItem("between-demo-personal-memory-v1"))
      localStorage.setItem(
        "between-demo-personal-memory-v1",
        JSON.stringify({
          version: 0,
          onboarding_status: "pending",
          analysis_enabled: false,
          paused: false,
          entries: [],
          memories: [],
        }),
      );
  });
  await page.goto("/spaces");
  const dialog = page.getByRole("dialog", { name: "先认识一下你，好吗？" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "以后再说" }).click();
  await expect(dialog).not.toBeVisible();
  await page.reload();
  await expect(dialog).not.toBeVisible();
  await page.goto("/settings/memory/preferences");
  await expect(
    page.getByRole("heading", { name: "用户偏好", exact: true }),
  ).toBeVisible();
});

test("首次问卷填写后保存，不重现、不覆盖页面跳转", async ({ page }) => {
  await page.addInitScript(() => {
    if (!localStorage.getItem("between-demo-personal-memory-v1"))
      localStorage.setItem(
        "between-demo-personal-memory-v1",
        JSON.stringify({
          version: 0,
          onboarding_status: "pending",
          analysis_enabled: false,
          paused: false,
          entries: [],
          memories: [],
        }),
      );
  });
  await page.goto("/spaces/garden");
  const dialog = page.getByRole("dialog", { name: "先认识一下你，好吗？" });
  await dialog
    .getByRole("button", { name: "先陪着我，不急着给建议", exact: true })
    .click();
  await dialog.getByRole("button", { name: "保存并开始" }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page).toHaveURL(/\/spaces\/garden$/);
  await page.goto("/settings/memory/preferences");
  await expect(
    page.getByLabel("情绪低落时，你希望怎样被关心？", { exact: true }),
  ).toHaveValue("先陪着我，不急着给建议");
});

for (const width of [375, 390])
  test(`个人记忆 ${width}px 无横向溢出且明暗主题可用`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 844 });
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme });
      for (const path of [
        "/settings/memory",
        "/settings/memory/preferences",
        "/settings/memory/portrait",
      ]) {
        await page.goto(path);
        await expect(page.locator(".memory-page")).toBeVisible();
        await expect
          .poll(() =>
            page.evaluate(
              () => document.documentElement.scrollWidth <= window.innerWidth,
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
