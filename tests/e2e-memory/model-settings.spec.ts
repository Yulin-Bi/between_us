import { expect, test } from "@playwright/test";
import { fixture, owner } from "../e2e-shared/memory-fixture";

for (const theme of ["light", "dark"] as const) {
  test(`模型设置在小屏幕和键盘收缩时仍能输入、看到错误并返回（${theme}）`, async ({ page }, info) => {
    const width = info.project.use.viewport?.width === 375 ? 320 : 375;
    await page.setViewportSize({ width, height: width === 320 ? 568 : 667 });
    await page.emulateMedia({ colorScheme: theme });
    await fixture(page);
    await page.route("**/auth/v1/user", (route) =>
      route.fulfill({ json: { id: owner, user_metadata: {}, app_metadata: {} } }),
    );
    await page.goto("/settings");
    const trigger = page.getByRole("button", { name: /私人助手模型/ });
    await trigger.click();
    const sheet = page.getByRole("dialog", { name: "私人助手模型" });
    const close = sheet.getByRole("button", { name: "关闭模型设置" });
    await page.keyboard.press("Tab");
    await expect(close).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(sheet.getByRole("button", { name: "使用知间模型" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(close).toBeFocused();

    await sheet.getByText("使用个人 DeepSeek Key", { exact: true }).click();
    const key = sheet.getByLabel("DeepSeek Flash · API Key");
    await key.fill("invalid");
    await page.setViewportSize({ width, height: 300 });
    await expect(key).toBeFocused();
    await expect(key).toBeInViewport({ ratio: 0.98 });
    const submit = sheet.getByRole("button", { name: "测试连接并使用" });
    await submit.click();
    const alert = sheet.getByRole("alert");
    await expect(alert).toContainText("请填写完整的 DeepSeek API Key");
    await expect(alert).toBeInViewport({ ratio: 0.98 });
    await expect(submit).toBeInViewport({ ratio: 0.98 });
    await expect(key).toHaveValue("");
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });
}
