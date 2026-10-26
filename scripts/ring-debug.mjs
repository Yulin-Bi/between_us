/** 焦点环裁切探测：找到裁切 textarea 3px 光环的祖先元素及被切边。 */
import { chromium } from "@playwright/test";

const BASE = process.env.BASE ?? "http://127.0.0.1:4173";
const PAGE_URL = `${BASE}/spaces/0cf004d0-1ca5-4c3a-a549-1a4ad1846236/assistant`;
const USER_ID = "56245574-df02-4eed-8807-5a90599f6c33";

const run = async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  await context.addInitScript(
    ([k, v]) => localStorage.setItem(k, v),
    [
      "sb-qhrhbklpuwbzllmbqpsk-auth-token",
      JSON.stringify({
        access_token: "preview-token",
        token_type: "bearer",
        expires_in: 3600,
        expires_at: Math.floor(Date.now() / 1000) + 3600,
        refresh_token: "preview-refresh",
        user: { id: USER_ID, email: "preview@example.com", aud: "authenticated" },
      }),
    ],
  );
  const page = await context.newPage();
  await page.route("**/auth/v1/**", (r) => r.fulfill({ json: {} }));
  await page.route("**/rest/v1/**", (r) => r.fulfill({ json: [] }));
  await page.route("**/rest/v1/rpc/chat_threads_overview", (r) => r.fulfill({ json: [] }));
  await page.goto(PAGE_URL, { waitUntil: "networkidle" });
  await page.getByRole("textbox").click();
  await page.waitForTimeout(300);
  const report = await page.evaluate(() => {
    const el = document.querySelector(".chat-composer textarea");
    if (!el) return "no textarea";
    const r = el.getBoundingClientRect();
    const ring = { left: r.left - 3, top: r.top - 3, right: r.right + 3, bottom: r.bottom + 3 };
    const clippers = [];
    let node = el.parentElement;
    while (node && node !== document.documentElement) {
      const s = getComputedStyle(node);
      const oflow = `${s.overflow} ${s.overflowX} ${s.overflowY}`;
      if (/hidden|auto|scroll|clip/.test(oflow)) {
        const b = node.getBoundingClientRect();
        const clips = {
          left: ring.left < b.left - 0.5,
          right: ring.right > b.right + 0.5,
          top: ring.top < b.top - 0.5,
          bottom: ring.bottom > b.bottom + 0.5,
        };
        if (clips.left || clips.right || clips.top || clips.bottom) {
          clippers.push({
            tag: node.tagName,
            cls: String(node.className).slice(0, 60),
            overflow: oflow,
            box: { l: b.left, t: b.top, r: b.right, b: b.bottom },
            clips,
          });
        }
      }
      node = node.parentElement;
    }
    return {
      textarea: { l: r.left, t: r.top, r: r.right, b: r.bottom },
      ring,
      clippers,
    };
  });
  console.log(JSON.stringify(report, null, 2));
  const clipped = typeof report === "object" && report.clippers.length > 0;
  console.log(clipped ? "FAIL  焦点环仍被裁切" : "PASS  焦点环四边完整");
  await page.screenshot({ path: ".tmp-build/shots/ring-debug.png" });
  await browser.close();
  if (clipped) process.exit(1);
};

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
