/**
 * 私人助手页面布局实测：模拟登录态与后端（REST/SSE 全部拦截），
 * 在 375/390/430 视口下断言关键布局约束并输出截图。
 *
 * 用法：npx vite preview --port 4173 & node scripts/chat-preview.mjs
 * 或对生产站：BASE=https://zhijian-between.pages.dev node scripts/chat-preview.mjs
 */
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";

const BASE = process.env.BASE ?? "http://127.0.0.1:4173";
const PAGE_URL = `${BASE}/spaces/0cf004d0-1ca5-4c3a-a549-1a4ad1846236/assistant`;
const USER_ID = "56245574-df02-4eed-8807-5a90599f6c33";
const THREAD_ID = "11111111-1111-4111-8111-111111111111";
const OUT = ".tmp-build/shots";
mkdirSync(OUT, { recursive: true });

const history = [
  { id: "aaaaaaa1-0000-4000-8000-000000000001", role: "user", content: "最近总是睡不好，白天也没精神。", created_at: "2026-10-25T02:00:00.000Z" },
  {
    id: "aaaaaaa1-0000-4000-8000-000000000002",
    role: "assistant",
    content:
      "听起来这段时间确实辛苦。睡眠受影响的常见原因有几类：\n- 睡前脑子停不下来\n- 白天咖啡因摄入偏晚\n- 作息不规律\n可以先从一件小事开始，比如把手机放远一点。你最近睡前一般在做什么？",
    created_at: "2026-10-25T02:00:20.000Z",
  },
  { id: "aaaaaaa1-0000-4000-8000-000000000003", role: "user", content: "睡前会刷很久手机。", created_at: "2026-10-25T02:01:00.000Z" },
  {
    id: "aaaaaaa1-0000-4000-8000-000000000004",
    role: "assistant",
    content:
      "刷手机时大脑一直被内容拉着走，很难自然犯困。试试给自己设一个「放下手机」的小仪式，比如放在充电处、翻两页纸质书。不需要一次做到，先试两天看看。",
    created_at: "2026-10-25T02:01:20.000Z",
  },
  { id: "aaaaaaa1-0000-4000-8000-000000000007", role: "user", content: "试了两天，好像有一点用，但还是会到一两点才睡。", created_at: "2026-10-26T01:00:00.000Z" },
  {
    id: "aaaaaaa1-0000-4000-8000-000000000008",
    role: "assistant",
    content:
      "两天就能有一点变化，已经很好了。晚睡的习惯往往和白天的节奏有关：白天如果一直紧绷，夜里会更舍不得结束这一天。可以试试把「想为自己做的事」挪一些到白天，哪怕只有十五分钟。",
    created_at: "2026-10-26T01:00:30.000Z",
  },
  { id: "aaaaaaa1-0000-4000-8000-000000000009", role: "user", content: "有道理，我白天确实完全没有自己的时间。", created_at: "2026-10-26T01:02:00.000Z" },
  {
    id: "aaaaaaa1-0000-4000-8000-00000000000a",
    role: "assistant",
    content:
      "那就从明天开始，给自己留一段「不被打扰的十五分钟」吧。做什么都可以：散步、发呆、听一首歌。睡前如果又刷手机了也别责怪自己，改变本来就是来回的。",
    created_at: "2026-10-26T01:02:30.000Z",
  },
];

const sse =
  'data: {"type":"delta","text":"我在呢。"}\n\n' +
  'data: {"type":"delta","text":"今天想从哪件事说起？"}\n\n' +
  `data: {"type":"done","threadId":"${THREAD_ID}"}\n\n`;

function session() {
  return {
    access_token: "preview-token",
    token_type: "bearer",
    expires_in: 3600,
    expires_at: Math.floor(Date.now() / 1000) + 3600,
    refresh_token: "preview-refresh",
    user: { id: USER_ID, email: "preview@example.com", aud: "authenticated" },
  };
}

async function run() {
  const browser = await chromium.launch();
  const failures = [];
  const check = (ok, label) => {
    console.log(`${ok ? "PASS" : "FAIL"}  ${label}`);
    if (!ok) failures.push(label);
  };

  for (const width of [375, 390, 430]) {
    const context = await browser.newContext({ viewport: { width, height: 844 } });
    await context.addInitScript(
      ([key, value]) => localStorage.setItem(key, value),
      ["sb-qhrhbklpuwbzllmbqpsk-auth-token", JSON.stringify(session())],
    );
    const page = await context.newPage();
    let sent = false;
    // 注意：Playwright 路由后注册者优先——兜底规则必须最先注册。
    await page.route("**/auth/v1/**", (route) => route.fulfill({ json: {} }));
    await page.route("**/rest/v1/**", (route) => route.fulfill({ json: [] }));
    await page.route("**/rest/v1/rpc/chat_threads_overview", (route) =>
      route.fulfill({
        json: [
          {
            thread_id: THREAD_ID,
            created_at: "2026-10-26T04:00:00.000Z",
            message_count: 8,
            title: "最近总是睡不好",
            last_message: "晚安，明天见",
          },
        ],
      }),
    );
    await page.route("**/rest/v1/agent_threads**", (route) =>
      route.fulfill({ json: [{ id: THREAD_ID }] }),
    );
    await page.route("**/rest/v1/agent_messages**", (route) =>
      route.fulfill({
        json: sent ? [...history, { id: "aaaaaaa1-0000-4000-8000-000000000005", role: "user", content: "帮我整理最近的情绪", created_at: "2026-10-26T05:00:00.000Z" }, { id: "aaaaaaa1-0000-4000-8000-000000000006", role: "assistant", content: "我在呢。今天想从哪件事说起？", created_at: "2026-10-26T05:00:20.000Z" }] : history,
      }),
    );
    await page.route("**/functions/v1/personal-agent", async (route) => {
      sent = true;
      // 模拟首字延迟：期间页面应显示等待动画（.chat-typing）
      await page.waitForTimeout(900);
      await route.fulfill({
        status: 200,
        headers: { "Content-Type": "text/event-stream; charset=utf-8" },
        body: sse,
      });
    });

    await page.goto(PAGE_URL, { waitUntil: "networkidle", timeout: 20000 }).catch(() =>
      page.goto(PAGE_URL, { waitUntil: "domcontentloaded", timeout: 20000 }),
    );
    await page.waitForSelector(".chat-history .chat-message");
    await page.screenshot({ path: `${OUT}/chat-${width}-history.png`, fullPage: false });

    // 1) 消息渲染：4 条历史、无头像、无时间戳
    check(await page.locator(".chat-history .chat-message").count() === 8, `[${width}] 历史消息 8 条`);
    check(await page.locator(".chat-avatar").count() === 0, `[${width}] 无头像`);
    check(await page.locator(".chat-bubble time").count() === 0, `[${width}] 无时间戳`);
    check((await page.locator(".chat-markdown .chat-list li").count()) === 3, `[${width}] Markdown 列表渲染`);

    // 2) 全屏模式：底部导航隐藏；输入条贴近视口底部
    check(await page.locator(".app-dock").isHidden(), `[${width}] 底部导航已隐藏`);
    const composer = await page.locator(".chat-composer").boundingBox();
    check(!!composer, `[${width}] 输入条可见`);
    if (composer) {
      const gap = 844 - (composer.y + composer.height);
      check(gap >= 0 && gap <= 40, `[${width}] 输入条贴底（距底 ${gap.toFixed(1)}px）`);
    }

    // 2b) 输入条为标准输入框配方：聚焦后 textarea 自己获得全局柔和焦点环
    await page.getByRole("textbox").click();
    await page.waitForTimeout(300);
    const innerRing = await page.evaluate(() => {
      const el = document.querySelector(".chat-composer textarea");
      return el ? getComputedStyle(el).boxShadow : "missing";
    });
    check(
      innerRing !== "none" && innerRing !== "" && innerRing !== "missing",
      `[${width}] 输入框标准焦点环（${innerRing.slice(0, 40)}…）`,
    );
    await page.mouse.click(10, 200);
    await page.waitForTimeout(250);

    // 3) 气泡不横向溢出
    const overflow = await page.evaluate(() => {
      const el = document.querySelector(".chat-history");
      return el ? el.scrollWidth - el.clientWidth : 999;
    });
    check(overflow <= 0, `[${width}] 无横向溢出（${overflow}px）`);

    // 4) 发送 → 乐观消息 → 等待动画 → 完成 → 刷新入库（SSE 一次投递，光标转瞬即逝不做时序断言）
    await page.getByRole("textbox").fill("帮我整理最近的情绪");
    await page.getByRole("button", { name: "发送" }).click();
    await page.waitForSelector(".chat-message.is-pending");
    await page.waitForSelector(".chat-typing", { timeout: 5000 });
    check(true, `[${width}] 乐观消息 + 等待动画`);
    await page.waitForSelector(".chat-message.is-pending", { state: "detached", timeout: 8000 });
    await page.waitForFunction(
      () => document.querySelectorAll(".chat-history .chat-message").length >= 10,
      null,
      { timeout: 8000 },
    );
    await page.screenshot({ path: `${OUT}/chat-${width}-after-send.png`, fullPage: false });
    check(true, `[${width}] 发送→流式→落库刷新 全链路`);

    // 5) 上滑暂停跟随 + 回到最新按钮
    await page.evaluate(() => {
      const list = document.querySelector(".chat-history");
      if (list) list.scrollTop = 0;
    });
    await page.waitForSelector(".chat-jump", { timeout: 3000 });
    await page.screenshot({ path: `${OUT}/chat-${width}-scrolled.png`, fullPage: false });
    check(true, `[${width}] 上滑显示「回到最新」`);
    await context.close();
  }

  await browser.close();
  console.log(failures.length ? `\n${failures.length} 项失败` : "\n全部通过");
  process.exit(failures.length ? 1 : 0);
}

run().catch((error) => {
  console.error(error);
  process.exit(1);
});
