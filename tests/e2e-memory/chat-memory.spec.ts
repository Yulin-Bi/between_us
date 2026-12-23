import { test, expect } from "@playwright/test";
import { fixture, personal, source, space } from "../e2e-shared/memory-fixture";

test("开启前说明范围，取消不写入，关闭会说明清除范围", async ({ page }) => {
  const app = await fixture(page);
  await page.goto("/settings/memory/portrait");
  const toggle = page.getByRole("switch", { name: "聊天长期记忆" });
  const dialog = page.getByRole("dialog");
  await expect(toggle).toBeEnabled();
  await expect(toggle).not.toBeChecked();
  await toggle.click();
  await expect(dialog).toContainText("同一空间");
  await expect(dialog).toContainText("不参与协商");
  await dialog.getByRole("button", { name: "先不" }).click();
  await expect(toggle).not.toBeChecked();
  expect(app.calls).not.toContain("POST set_chat_memory_access");
  await toggle.click();
  await dialog.getByRole("button", { name: "确认" }).click();
  await expect(toggle).toBeChecked();
  await page.reload();
  await expect(toggle).toBeChecked();
  await toggle.click();
  await expect(dialog).toContainText("含已归档");
  await expect(dialog).toContainText("原聊天记录");
  await dialog.getByRole("button", { name: "确认" }).click();
  await expect(toggle).not.toBeChecked();
  await expect(page.getByText(personal.memories[0].content)).toBeVisible();
  expect(app.calls.filter((call) => call === "POST set_chat_memory_access")).toHaveLength(2);
});

test("能分辨不同空间的私人记忆，查看原话并直接忘记", async ({ page }) => {
  const data = structuredClone(personal);
  const quote = "我每周三去图书馆做志愿者";
  Object.assign(data.memories[0], {
    context_tag: "chat",
    type: "episode",
    content: quote,
    chat_space: "慢慢走的日子",
    relationship_id: space,
    confirmation_state: "confirmed",
    source_refs: [{ table: "agent_messages", id: source, version: 1 }],
    factual_basis: [{ source_id: source, quote }],
  });
  const app = await fixture(page, data);
  await page.goto("/settings/memory/portrait");
  const row = page.getByRole("region", { name: "聊天记忆" }).getByRole("link");
  await expect(row).toContainText("私人对话 · 慢慢走的日子");
  await expect(row).toContainText("已记住");
  await row.click();
  await expect(page.getByRole("region", { name: "记忆来源" })).toContainText(quote);
  await expect(page.getByRole("button", { name: "符合我的情况" })).toHaveCount(0);
  await page.getByRole("button", { name: "不再记忆" }).click();
  await expect(page.getByRole("dialog")).toContainText("原聊天记录仍保留");
  await page.getByRole("dialog").getByRole("button", { name: "确认" }).click();
  await expect(page).toHaveURL(/\/settings\/memory\/portrait$/);
  await expect(page.getByText(quote)).toHaveCount(0);
  expect(app.calls.filter((call) => call === "POST manage_memory")).toHaveLength(1);
});
