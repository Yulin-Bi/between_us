/** 输入焦点样式实测：登录页（公开），断言输入框柔和强调、按钮保留描边。 */
import { chromium } from "@playwright/test";

const BASE = process.env.BASE ?? "http://127.0.0.1:4173";

const run = async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await page.goto(`${BASE}/welcome`, { waitUntil: "networkidle" });
  await page.waitForSelector("input");

  const email = page.locator("input").first();
  await email.click();
  await page.waitForTimeout(300); // 等待 border/box-shadow 过渡完成
  const inputStyle = await page.evaluate(() => {
    const el = document.activeElement;
    const s = getComputedStyle(el);
    return {
      tag: el?.tagName,
      type: el?.getAttribute("type"),
      outlineStyle: s.outlineStyle,
      outlineWidth: s.outlineWidth,
      borderColor: s.borderColor,
      boxShadow: s.boxShadow,
    };
  });
  console.log("input focus:", JSON.stringify(inputStyle, null, 2));
  const ok =
    inputStyle.outlineStyle === "none" &&
    inputStyle.boxShadow !== "none" &&
    inputStyle.boxShadow !== "";
  console.log(ok ? "PASS  输入框：柔和光环（无深绿粗框）" : "FAIL  输入框焦点样式");
  await page.screenshot({ path: ".tmp-build/shots/focus-input.png" });

  // 按钮：用键盘 Tab 触发 :focus-visible（程序化 focus 不匹配），应保留描边
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("Tab");
    const tag = await page.evaluate(() => document.activeElement?.tagName);
    if (tag === "BUTTON") break;
  }
  const buttonStyle = await page.evaluate(() => {
    const el = document.activeElement;
    const s = getComputedStyle(el);
    return { tag: el?.tagName, outlineStyle: s.outlineStyle, outlineWidth: s.outlineWidth };
  });
  console.log("button focus:", JSON.stringify(buttonStyle));
  const okButton =
    buttonStyle.tag === "BUTTON" &&
    buttonStyle.outlineStyle !== "none" &&
    buttonStyle.outlineWidth !== "0px";
  console.log(okButton ? "PASS  按钮：焦点描边保留" : "FAIL  按钮焦点描边");
  await page.screenshot({ path: ".tmp-build/shots/focus-button.png" });

  await browser.close();
  if (!ok || !okButton) process.exit(1);
};

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
