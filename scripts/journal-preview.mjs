/** 情绪海编辑卡 + 邀请地点输入的视觉验证（模拟登录与后端）。 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";

const BASE = process.env.BASE ?? "http://127.0.0.1:4173";
const RID = "0cf004d0-1ca5-4c3a-a549-1a4ad1846236";
const USER_ID = "56245574-df02-4eed-8807-5a90599f6c33";
const OUT = ".tmp-build/shots";
mkdirSync(OUT, { recursive: true });

const session = {
  access_token: "preview-token",
  token_type: "bearer",
  expires_in: 3600,
  expires_at: Math.floor(Date.now() / 1000) + 3600,
  refresh_token: "preview-refresh",
  user: { id: USER_ID, email: "preview@example.com", aud: "authenticated" },
};

async function mock(page) {
  await page.route("**/auth/v1/**", (r) => r.fulfill({ json: {} }));
  await page.route("**/rest/v1/**", (r) => r.fulfill({ json: [] }));
  await page.route("**/rest/v1/relationships**", (r) =>
    r.fulfill({ json: [{ id: RID, name: "测试空间", type: "friend" }] }),
  );
  await page.route("**/rest/v1/relationship_members**", (r) =>
    r.fulfill({
      json: [
        { relationship_id: RID, user_id: USER_ID },
        { relationship_id: RID, user_id: "504ea5b1-4282-4b6f-83e4-7d4cb00a4aa6" },
      ],
    }),
  );
  await page.route("**/rest/v1/ai_permissions**", (r) =>
    r.fulfill({
      json: [
        {
          owner_id: USER_ID,
          scope: "emotion",
          enabled: true,
          auto_enabled: false,
          version: 1,
          cadence_days: 7,
          next_run_at: null,
        },
      ],
    }),
  );
  await page.route("**/rest/v1/profiles**", (r) =>
    r.fulfill({
      json: [
        { id: USER_ID, display_name: "林间的小猫", avatar: 2 },
        { id: "504ea5b1-4282-4b6f-83e4-7d4cb00a4aa6", display_name: "另一个人", avatar: 5 },
      ],
    }),
  );
  await page.route("**/rest/v1/relationship_advice_settings**", (r) =>
    r.fulfill({ json: [] }),
  );
  await page.route("**/rest/v1/review_runtime**", (r) => r.fulfill({ json: [] }));
  await page.route("**/rest/v1/personal_reviews**", (r) => r.fulfill({ json: [] }));
}

const run = async () => {
  const browser = await chromium.launch();
  const failures = [];
  const check = (ok, label) => {
    console.log(`${ok ? "PASS" : "FAIL"}  ${label}`);
    if (!ok) failures.push(label);
  };

  // 1) 情绪海：写一段心情的白卡
  {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    await context.addInitScript(
      ([k, v]) => localStorage.setItem(k, v),
      ["sb-qhrhbklpuwbzllmbqpsk-auth-token", JSON.stringify(session)],
    );
    const page = await context.newPage();
    await mock(page);
    await page.goto(`${BASE}/spaces/${RID}/emotions`, { waitUntil: "networkidle" });
    await page.waitForSelector(".journal-editor", { timeout: 15000 });
    const card = await page.evaluate(() => {
      const el = document.querySelector(".journal-editor");
      const s = getComputedStyle(el);
      const input = document.querySelector(".journal-editor .editor-input");
      const si = input ? getComputedStyle(input) : null;
      return {
        bg: s.backgroundColor,
        borderWidth: s.borderWidth,
        borderRadius: s.borderRadius,
        inputBorder: si?.borderTopWidth,
      };
    });
    console.log("journal card:", JSON.stringify(card));
    check(card.bg === "rgb(255, 255, 255)", "编辑卡白底");
    check(card.borderWidth === "1px", "编辑卡完整边框");
    check(!!card.inputBorder && card.inputBorder === "1px", "内层输入框边框");
    await page.screenshot({ path: `${OUT}/journal-editor.png` });
    await context.close();
  }

  // 2) 邀请 composer：时间/地点输入白底
  {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    await context.addInitScript(
      ([k, v]) => localStorage.setItem(k, v),
      ["sb-qhrhbklpuwbzllmbqpsk-auth-token", JSON.stringify(session)],
    );
    const page = await context.newPage();
    await mock(page);
    await page.goto(`${BASE}/spaces/${RID}/cards/new`, { waitUntil: "networkidle" });
    await page.getByRole("link", { name: /发个小邀请/ }).click();
    await page.waitForSelector(".compose-meta-grid input", { timeout: 15000 });
    const bg = await page.evaluate(
      () => getComputedStyle(document.querySelector(".compose-meta-grid input")).backgroundColor,
    );
    console.log("meta input bg:", bg);
    check(bg === "rgb(255, 255, 255)", "时间/地点输入白底");
    await page.screenshot({ path: `${OUT}/card-composer.png` });
    await context.close();
  }

  // 3) 空间设置页：行内保存、成员胶囊、建议文案、退出卡片
  {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    await context.addInitScript(
      ([k, v]) => localStorage.setItem(k, v),
      ["sb-qhrhbklpuwbzllmbqpsk-auth-token", JSON.stringify(session)],
    );
    const page = await context.newPage();
    await mock(page);
    await page.goto(`${BASE}/spaces/${RID}/manage`, { waitUntil: "networkidle" });
    await page.waitForSelector(".space-name-row", { timeout: 15000 });

    const saveInline = await page.evaluate(() => {
      const row = document.querySelector(".space-name-row");
      const input = row?.querySelector("input");
      const button = row?.querySelector("button");
      if (!row || !input || !button) return false;
      const rs = getComputedStyle(row);
      const ib = input.getBoundingClientRect();
      const bb = button.getBoundingClientRect();
      // grid 两列：输入框与按钮同行，按钮在右侧
      return (
        rs.display === "grid" &&
        bb.y < ib.y + ib.height &&
        bb.x > ib.x + ib.width
      );
    });
    check(saveInline, "设置：保存按钮与输入框同行右侧（grid）");

    await page.waitForSelector(".space-member", { timeout: 8000 });
    const memberCount = await page.locator(".space-member").count();
    check(memberCount === 2, `设置：成员胶囊 2 个（实际 ${memberCount}）`);
    const membersHeading = await page
      .locator(".section-heading h2", { hasText: "空间成员" })
      .count();
    check(membersHeading === 1, "设置：成员标题为同级 section-heading");
    const headingSize = await page.evaluate(() => {
      const h2s = [...document.querySelectorAll(".section-heading h2")];
      const info = h2s.find((h) => h.textContent === "空间信息");
      const members = h2s.find((h) => h.textContent === "空间成员");
      if (!info || !members) return null;
      return {
        info: getComputedStyle(info).fontSize,
        members: getComputedStyle(members).fontSize,
      };
    });
    check(
      !!headingSize && headingSize.info === headingSize.members,
      `设置：成员标题字号与空间信息一致（${headingSize?.info ?? "?"}）`,
    );
    const memberImg = await page.locator(".space-member img").first().getAttribute("src");
    check(!!memberImg && memberImg.includes("avatar"), "设置：成员头像渲染");

    const adviceText = await page.locator(".permission-row small").first().innerText();
    check(adviceText.trim() === "仅对此空间生效", `设置：建议文案精简（"${adviceText.trim()}"）`);

    const leaveRow = await page.locator(".space-leave-row").count();
    check(leaveRow === 1, "设置：退出卡片为 FeatureRow 风格");
    const captionGone = await page.locator(".space-name-form .card-caption").count();
    check(captionGone === 0, "设置：长说明已删除");

    await page.screenshot({ path: `${OUT}/space-settings.png` });
    await context.close();
  }

  await browser.close();
  console.log(failures.length ? `\n${failures.length} 项失败` : "\n全部通过");
  process.exit(failures.length ? 1 : 0);
};

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
