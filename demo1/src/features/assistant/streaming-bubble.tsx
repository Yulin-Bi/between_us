import { useEffect, useLayoutEffect, useMemo, useRef } from "react";

type Spring = { x: number; v: number; t: number; k: number; c: number };

type RawToken =
  | { kind: "word"; text: string; pauseMs: number }
  | { kind: "space"; text: string }
  | { kind: "newline"; text: string };

const PAD_X = 15;
const PAD_Y = 12;
const BORDER_TOTAL = 1; // 0.5px top + 0.5px bottom (or left + right)
const CLOSING_PUNCT = /^[，。、？！：；,.!?;:）」』”’》】…—]+/;
const OPENING_PUNCT = /^[（「『“‘《【]$/;

function clamp(v: number, min: number, max: number) {
  return Math.max(min, Math.min(max, v));
}

function stepSpring(s: Spring, dt: number) {
  const a = -s.k * (s.x - s.t) - s.c * s.v;
  s.v += a * dt;
  s.x += s.v * dt;
}

function isSettled(s: Spring, eps = 0.004) {
  return Math.abs(s.x - s.t) < eps && Math.abs(s.v) < eps;
}

/**
 * 将中英混排正文切分为自然排版颗粒：
 * - 中文单字（附带紧跟的后置标点，避免标点孤立换行，且换行位置与静态文本完全一致）
 * - 前置引号/书名号附着到下一个字
 * - 连续英文/数字保持整词
 * - 保留换行与空格
 */
function tokenizeReply(text: string): RawToken[] {
  const tokens: RawToken[] = [];
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === "\n") {
      let j = i;
      while (j < text.length && text[j] === "\n") j++;
      tokens.push({ kind: "newline", text: text.slice(i, j) });
      i = j;
      continue;
    }
    if (ch === " " || ch === "\t") {
      let j = i;
      while (j < text.length && (text[j] === " " || text[j] === "\t")) j++;
      tokens.push({ kind: "space", text: text.slice(i, j) });
      i = j;
      continue;
    }

    let chunk = "";
    // 前置开括号/引号与后续首个字合并，避免行尾悬空
    if (OPENING_PUNCT.test(ch) && i + 1 < text.length && text[i + 1] !== "\n") {
      chunk += ch;
      i += 1;
    }

    const cur = text[i];
    if (/[A-Za-z0-9_'-]/.test(cur)) {
      let j = i;
      while (j < text.length && /[A-Za-z0-9_'-]/.test(text[j])) j++;
      chunk += text.slice(i, j);
      i = j;
    } else {
      chunk += cur;
      i += 1;
    }

    // 把紧随其后的闭标点吸附进来
    const tail = text.slice(i).match(CLOSING_PUNCT);
    if (tail) {
      chunk += tail[0];
      i += tail[0].length;
    }

    const last = chunk[chunk.length - 1] ?? "";
    const pauseMs = /[。？！：]/.test(last)
      ? 110
      : /[，、；]/.test(last)
        ? 58
        : 36;
    tokens.push({ kind: "word", text: chunk, pauseMs });
  }
  return tokens;
}

function computeMaxMetrics(host: HTMLElement | null) {
  const hostW = host?.clientWidth || 350;
  const maxBubbleW = Math.floor(hostW * 0.88);
  const maxInnerW = Math.max(120, maxBubbleW - PAD_X * 2 - BORDER_TOTAL);
  return { maxBubbleW, maxInnerW };
}

export function StreamingBubble({
  reply,
  containerRef,
  onProgressText,
  onFrameGrow,
  onComplete,
}: {
  reply: string;
  containerRef: React.RefObject<HTMLElement | null>;
  onProgressText: (revealed: string) => void;
  onFrameGrow: () => void;
  onComplete: () => void;
}) {
  const tokens = useMemo(() => tokenizeReply(reply), [reply]);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLParagraphElement>(null);
  const wordElsRef = useRef<Array<HTMLSpanElement | null>>([]);

  const callbacksRef = useRef({ onProgressText, onFrameGrow, onComplete });
  callbacksRef.current = { onProgressText, onFrameGrow, onComplete };

  useLayoutEffect(() => {
    const textEl = textRef.current;
    if (!textEl) return;
    const { maxInnerW } = computeMaxMetrics(containerRef.current);
    textEl.style.width = `${maxInnerW}px`;
  }, [containerRef]);

  useEffect(() => {
    const bubbleEl = bubbleRef.current;
    const textEl = textRef.current;
    if (!bubbleEl || !textEl) return;

    const reduce =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const { maxBubbleW, maxInnerW } = computeMaxMetrics(containerRef.current);
    textEl.style.width = `${maxInnerW}px`;

    // 映射可动画词元索引（word token 对应 span）
    const wordEntries: Array<{
      tokenIdx: number;
      el: HTMLSpanElement;
      s: Spring;
      on: boolean;
      done: boolean;
      pauseMs: number;
    }> = [];

    let spanCursor = 0;
    tokens.forEach((tok, idx) => {
      if (tok.kind === "word") {
        const el = wordElsRef.current[spanCursor++];
        if (el) {
          el.style.opacity = "0";
          el.style.visibility = "hidden";
          el.style.transform = "translateY(6px)";
          el.style.filter = reduce ? "none" : "blur(4px)";
          wordEntries.push({
            tokenIdx: idx,
            el,
            s: { x: 0, v: 0, t: 0, k: 340, c: 26 },
            on: false,
            done: false,
            pauseMs: tok.pauseMs,
          });
        }
      }
    });

    if (wordEntries.length === 0) {
      callbacksRef.current.onComplete();
      return;
    }

    const firstEl = wordEntries[0].el;
    const initW = clamp(
      firstEl.offsetLeft + firstEl.offsetWidth + PAD_X * 2 + BORDER_TOTAL + 16,
      72,
      maxBubbleW,
    );
    const initH = Math.ceil(
      firstEl.offsetTop + firstEl.offsetHeight + PAD_Y * 2 + BORDER_TOTAL,
    );

    const enterS: Spring = { x: reduce ? 1 : 0, v: 0, t: 1, k: 300, c: 22 };
    const W: Spring = { x: initW, v: 0, t: initW, k: 260, c: 26 };
    const Hh: Spring = { x: initH, v: 0, t: initH, k: 260, c: 26 };

    let maxRight = firstEl.offsetLeft + firstEl.offsetWidth;
    let maxBottom = firstEl.offsetTop + firstEl.offsetHeight;
    let wrapped = false;
    let cancelled = false;
    let rafId = 0;
    let lastNow = performance.now();
    const timers: number[] = [];

    const paint = () => {
      const e = clamp(enterS.x, 0, 1.05);
      bubbleEl.style.opacity = clamp(e, 0, 1).toFixed(3);
      bubbleEl.style.transform = reduce
        ? "none"
        : `translateY(${((1 - enterS.x) * 12).toFixed(2)}px)`;
      bubbleEl.style.width = `${Math.max(64, W.x).toFixed(2)}px`;
      bubbleEl.style.height = `${Math.max(40, Hh.x).toFixed(2)}px`;

      for (const w of wordEntries) {
        if (!w.on || w.done) continue;
        if (reduce) {
          w.el.style.opacity = "1";
          w.el.style.transform = "none";
          w.el.style.filter = "none";
          w.done = true;
          continue;
        }
        const v = clamp(w.s.x, 0, 1.15);
        w.el.style.opacity = clamp(v, 0, 1).toFixed(3);
        w.el.style.transform = `translateY(${((1 - w.s.x) * 6).toFixed(2)}px)`;
        if (v < 0.98) {
          w.el.style.filter = `blur(${((1 - clamp(v, 0, 1)) * 4).toFixed(2)}px)`;
        } else {
          w.el.style.filter = "none";
        }
        if (isSettled(w.s, 0.005)) {
          w.s.x = 1;
          w.s.v = 0;
          w.el.style.opacity = "1";
          w.el.style.transform = "none";
          w.el.style.filter = "none";
          w.done = true;
        }
      }
    };

    const startLoop = () => {
      if (rafId || cancelled) return;
      lastNow = performance.now();
      const loop = (now: number) => {
        if (cancelled) return;
        const dt = Math.min((now - lastNow) / 1000, 1 / 30);
        lastNow = now;
        const sub = 4;
        for (let k = 0; k < sub; k++) {
          const sdt = dt / sub;
          stepSpring(enterS, sdt);
          stepSpring(W, sdt);
          stepSpring(Hh, sdt);
          for (const w of wordEntries) {
            if (w.on && !w.done) stepSpring(w.s, sdt);
          }
        }
        paint();
        callbacksRef.current.onFrameGrow();

        const anyActive =
          !isSettled(enterS) ||
          !isSettled(W, 0.05) ||
          !isSettled(Hh, 0.05) ||
          wordEntries.some((w) => w.on && !w.done);

        if (anyActive) {
          rafId = requestAnimationFrame(loop);
        } else {
          enterS.x = enterS.t;
          W.x = W.t;
          Hh.x = Hh.t;
          paint();
          callbacksRef.current.onFrameGrow();
          rafId = 0;
        }
      };
      rafId = requestAnimationFrame(loop);
    };

    const revealIndex = (wordIdx: number) => {
      const entry = wordEntries[wordIdx];
      if (!entry || entry.on) return;
      entry.on = true;
      entry.el.style.visibility = "visible";
      entry.s.t = 1;
      if (reduce) {
        entry.s.x = 1;
      }

      const right = entry.el.offsetLeft + entry.el.offsetWidth;
      const bottom = entry.el.offsetTop + entry.el.offsetHeight;
      if (entry.el.offsetTop > firstEl.offsetTop + 4) {
        wrapped = true;
      }
      if (right > maxRight) maxRight = right;
      if (bottom > maxBottom) maxBottom = bottom;

      const nextW = wrapped
        ? maxBubbleW
        : clamp(Math.ceil(maxRight + PAD_X * 2 + BORDER_TOTAL + 1), 72, maxBubbleW);
      const nextH = Math.ceil(maxBottom + PAD_Y * 2 + BORDER_TOTAL);

      W.t = nextW;
      Hh.t = nextH;
      if (reduce) {
        W.x = nextW;
        Hh.x = nextH;
      }

      // 同步截至当前词元的真实文本（供用户中途点击停止时精准保留）
      const partialText = tokens
        .slice(0, entry.tokenIdx + 1)
        .map((t) => t.text)
        .join("");
      callbacksRef.current.onProgressText(partialText);
      startLoop();
    };

    paint();
    startLoop();

    // 逐词节奏释放：模拟流畅自然的流式生成（首字立即呈现，段落换行稍作停顿）
    let cursor = 0;
    const scheduleNext = (delayMs: number) => {
      const h = window.setTimeout(() => {
        if (cancelled) return;
        const current = wordEntries[cursor];
        revealIndex(cursor);
        cursor += 1;

        if (cursor >= wordEntries.length) {
          const finishTimer = window.setTimeout(() => {
            if (!cancelled) callbacksRef.current.onComplete();
          }, reduce ? 40 : 300);
          timers.push(finishTimer);
          return;
        }

        // 若当前词与下一词之间隔着空行换行，增加自然呼吸停顿
        const nextEntry = wordEntries[cursor];
        let extraBreakMs = 0;
        for (let t = current.tokenIdx + 1; t < nextEntry.tokenIdx; t++) {
          if (tokens[t].kind === "newline") {
            extraBreakMs += tokens[t].text.length >= 2 ? 120 : 65;
          }
        }
        scheduleNext(current.pauseMs + extraBreakMs);
      }, delayMs);
      timers.push(h);
    };

    scheduleNext(20);

    return () => {
      cancelled = true;
      timers.forEach((id) => window.clearTimeout(id));
      if (rafId) cancelAnimationFrame(rafId);
    };
  }, [tokens, containerRef]);

  let spanIdx = 0;
  return (
    <article className="chat-message chat-assistant is-live is-streaming">
      <div ref={bubbleRef} className="chat-bubble d1-stream-bubble">
        <p ref={textRef} className="d1-stream-text">
          {tokens.map((tok, idx) => {
            if (tok.kind === "word") {
              const myIdx = spanIdx++;
              return (
                <span
                  key={idx}
                  ref={(el) => {
                    wordElsRef.current[myIdx] = el;
                  }}
                  className="d1-stream-wd"
                >
                  {tok.text}
                </span>
              );
            }
            return tok.text;
          })}
        </p>
      </div>
    </article>
  );
}
