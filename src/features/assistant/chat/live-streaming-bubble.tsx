import { useEffect, useLayoutEffect, useMemo, useRef } from "react";

type Spring = { x: number; v: number; t: number; k: number; c: number };

type RawToken =
  | { kind: "word"; text: string; pauseMs: number }
  | { kind: "space"; text: string }
  | { kind: "newline"; text: string };

type WordAnim = {
  s: Spring;
  on: boolean;
  done: boolean;
  pauseMs: number;
};

const PAD_X = 15;
const PAD_Y = 12;
const BORDER_TOTAL = 1;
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
 * 将实时到达的 SSE 文本按中英自然排版颗粒切分，并附带与 demo1 一致的标点停顿节奏：
 * - 句末标点（。？！：）：105ms 轻呼停顿
 * - 句中标点（，、；）：54ms 轻顿
 * - 常规字词：34ms 自然匀速吐字
 */
function tokenizeLiveText(text: string): RawToken[] {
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

    const tail = text.slice(i).match(CLOSING_PUNCT);
    if (tail) {
      chunk += tail[0];
      i += tail[0].length;
    }

    const last = chunk[chunk.length - 1] ?? "";
    const pauseMs = /[。？！：]/.test(last)
      ? 105
      : /[，、；]/.test(last)
        ? 54
        : 34;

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

/**
 * 真实 SSE 与缓冲校验模式统一的弹簧逐词吐字气泡（对齐 demo1 StreamingBubble）：
 * - 内部维护严格先进先出（FIFO）的逐词显影游标，每个字词按标点呼吸节奏依次上浮、柔焦清晰化；
 * - 无论后端是逐 token 流式下发还是 buffered 校验后一次性返回，都能呈现平滑稳定的 demo1 吐字感；
 * - 回复较长时动态微调节奏，确保既不"一下全吐"也不拖沓；全部播完并弹簧收敛后调用 onRevealDone。
 */
function cleanLiveMarkdown(text: string): string {
  // Strip balanced inline bold markers during live reveal so switching to the
  // persisted Markdown bubble never flashes raw `**` tokens.
  return text.replace(/\*\*([^*\n]+)\*\*/g, "$1");
}

export function LiveStreamingBubble({
  text,
  finalized = false,
  containerRef,
  onFrameGrow,
  onRevealDone,
}: {
  text: string;
  finalized?: boolean;
  containerRef: React.RefObject<HTMLElement | null>;
  onFrameGrow: () => void;
  onRevealDone?: () => void;
}) {
  const displayText = useMemo(() => cleanLiveMarkdown(text), [text]);
  const tokens = useMemo(() => tokenizeLiveText(displayText), [displayText]);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLParagraphElement>(null);
  const wordElsRef = useRef<Array<HTMLSpanElement | null>>([]);
  const wordAnimsRef = useRef<Map<number, WordAnim>>(new Map());
  const totalWordsRef = useRef(0);
  const revealedCountRef = useRef(0);
  const finalizedRef = useRef(finalized);
  const finishByRef = useRef(0);
  const revealDoneSentRef = useRef(false);
  const revealTimerRef = useRef<number | null>(null);
  const finishTimerRef = useRef<number | null>(null);
  const rafRef = useRef(0);
  const lastNowRef = useRef(0);
  const initializedSizeRef = useRef(false);
  const enterSRef = useRef<Spring>({ x: 0, v: 0, t: 1, k: 300, c: 22 });
  const wSRef = useRef<Spring>({ x: 76, v: 0, t: 76, k: 260, c: 26 });
  const hSRef = useRef<Spring>({ x: 46, v: 0, t: 46, k: 260, c: 26 });

  const callbacksRef = useRef({ onFrameGrow, onRevealDone });
  useEffect(() => {
    callbacksRef.current = { onFrameGrow, onRevealDone };
  }, [onFrameGrow, onRevealDone]);

  const reduceRef = useRef(
    typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  // Clean up timers & animation frame on unmount
  useEffect(() => {
    const anims = wordAnimsRef.current;
    return () => {
      if (revealTimerRef.current !== null) {
        window.clearTimeout(revealTimerRef.current);
        revealTimerRef.current = null;
      }
      if (finishTimerRef.current !== null) {
        window.clearTimeout(finishTimerRef.current);
        finishTimerRef.current = null;
      }
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
      anims.clear();
    };
  }, []);

  useLayoutEffect(() => {
    finalizedRef.current = finalized;
    // Once the server confirms persistence, bound only the remaining unrevealed tail
    // (short when true streaming already revealed most words; up to 780ms for buffered replies).
    if (finalized && !finishByRef.current) {
      const remainingWords = Math.max(0, totalWordsRef.current - revealedCountRef.current);
      const tailMs = remainingWords === 0 ? 0 : Math.min(780, Math.max(120, remainingWords * 36));
      finishByRef.current = performance.now() + tailMs;
    }
    if (!finalized) finishByRef.current = 0;
    const bubbleEl = bubbleRef.current;
    const textEl = textRef.current;
    if (!bubbleEl || !textEl) return;

    const reduce = reduceRef.current;
    const { maxBubbleW, maxInnerW } = computeMaxMetrics(containerRef.current);
    textEl.style.width = `${maxInnerW}px`;

    const wordMeta: number[] = [];
    for (const tok of tokens) {
      if (tok.kind === "word") wordMeta.push(tok.pauseMs);
    }
    const wordCount = wordMeta.length;
    totalWordsRef.current = wordCount;

    if (wordCount === 0) {
      if (finalized && !revealDoneSentRef.current) {
        revealDoneSentRef.current = true;
        callbacksRef.current.onRevealDone?.();
      }
      return;
    }

    const anims = wordAnimsRef.current;
    // Register any new words & update pauseMs if trailing punctuation merged into the last token
    for (let i = 0; i < wordCount; i++) {
      const existing = anims.get(i);
      if (!existing) {
        anims.set(i, {
          s: { x: reduce ? 1 : 0, v: 0, t: reduce ? 1 : 0, k: 340, c: 26 },
          on: false,
          done: false,
          pauseMs: wordMeta[i],
        });
        const el = wordElsRef.current[i];
        if (el) {
          el.style.opacity = reduce ? "1" : "0";
          el.style.visibility = reduce ? "visible" : "hidden";
          el.style.transform = reduce ? "none" : "translateY(6px)";
          el.style.filter = reduce ? "none" : "blur(4px)";
        }
      } else {
        existing.pauseMs = wordMeta[i];
      }
    }

    const measureTargets = () => {
      const firstEl = wordElsRef.current[0];
      if (!firstEl) return;
      let maxRight = firstEl.offsetLeft + firstEl.offsetWidth;
      let maxBottom = firstEl.offsetTop + firstEl.offsetHeight;
      let wrapped = false;
      const limit = Math.min(revealedCountRef.current, totalWordsRef.current);
      for (let i = 0; i < limit; i++) {
        const el = wordElsRef.current[i];
        if (!el) continue;
        const right = el.offsetLeft + el.offsetWidth;
        const bottom = el.offsetTop + el.offsetHeight;
        if (el.offsetTop > firstEl.offsetTop + 4) wrapped = true;
        if (right > maxRight) maxRight = right;
        if (bottom > maxBottom) maxBottom = bottom;
      }
      const nextW = wrapped
        ? maxBubbleW
        : clamp(
            Math.ceil(maxRight + PAD_X * 2 + BORDER_TOTAL + 2),
            72,
            maxBubbleW,
          );
      const nextH = Math.ceil(maxBottom + PAD_Y * 2 + BORDER_TOTAL);
      if (!initializedSizeRef.current || reduce) {
        initializedSizeRef.current = true;
        wSRef.current.x = nextW;
        wSRef.current.t = nextW;
        wSRef.current.v = 0;
        hSRef.current.x = nextH;
        hSRef.current.t = nextH;
        hSRef.current.v = 0;
        if (reduce) enterSRef.current.x = 1;
      } else {
        wSRef.current.t = nextW;
        hSRef.current.t = nextH;
      }
    };

    const maybeFinish = () => {
      if (
        !finalizedRef.current ||
        revealDoneSentRef.current ||
        revealedCountRef.current < totalWordsRef.current
      )
        return;
      if (finishTimerRef.current !== null) return;
      finishTimerRef.current = window.setTimeout(() => {
        finishTimerRef.current = null;
        if (
          finalizedRef.current &&
          !revealDoneSentRef.current &&
          revealedCountRef.current >= totalWordsRef.current
        ) {
          revealDoneSentRef.current = true;
          callbacksRef.current.onRevealDone?.();
        }
      }, reduce ? 0 : 120);
    };

    const paint = () => {
      const enterS = enterSRef.current;
      const W = wSRef.current;
      const Hh = hSRef.current;
      const e = clamp(enterS.x, 0, 1.05);
      bubbleEl.style.opacity = clamp(e, 0, 1).toFixed(3);
      bubbleEl.style.transform = reduce
        ? "none"
        : `translateY(${((1 - enterS.x) * 12).toFixed(2)}px)`;
      bubbleEl.style.width = `${Math.max(64, W.x).toFixed(2)}px`;
      bubbleEl.style.height = `${Math.max(40, Hh.x).toFixed(2)}px`;

      anims.forEach((w, idx) => {
        if (!w.on || w.done) return;
        const el = wordElsRef.current[idx];
        if (!el) return;
        if (reduce) {
          el.style.opacity = "1";
          el.style.visibility = "visible";
          el.style.transform = "none";
          el.style.filter = "none";
          w.done = true;
          return;
        }
        const v = clamp(w.s.x, 0, 1.15);
        el.style.opacity = clamp(v, 0, 1).toFixed(3);
        el.style.transform = `translateY(${((1 - w.s.x) * 6).toFixed(2)}px)`;
        el.style.filter =
          v < 0.98
            ? `blur(${((1 - clamp(v, 0, 1)) * 4).toFixed(2)}px)`
            : "none";
        if (isSettled(w.s, 0.005)) {
          w.s.x = 1;
          w.s.v = 0;
          el.style.opacity = "1";
          el.style.transform = "none";
          el.style.filter = "none";
          w.done = true;
        }
      });
    };

    const startLoop = () => {
      if (rafRef.current) return;
      lastNowRef.current = performance.now();
      const loop = (now: number) => {
        const dt = Math.min((now - lastNowRef.current) / 1000, 1 / 30);
        lastNowRef.current = now;
        const sub = 4;
        for (let k = 0; k < sub; k++) {
          const sdt = dt / sub;
          stepSpring(enterSRef.current, sdt);
          stepSpring(wSRef.current, sdt);
          stepSpring(hSRef.current, sdt);
          anims.forEach((w) => {
            if (w.on && !w.done) stepSpring(w.s, sdt);
          });
        }
        paint();
        callbacksRef.current.onFrameGrow();

        let anyActive =
          !isSettled(enterSRef.current) ||
          !isSettled(wSRef.current, 0.05) ||
          !isSettled(hSRef.current, 0.05);
        if (!anyActive) {
          anims.forEach((w) => {
            if (w.on && !w.done) anyActive = true;
          });
        }
        if (anyActive) {
          rafRef.current = requestAnimationFrame(loop);
        } else {
          enterSRef.current.x = enterSRef.current.t;
          wSRef.current.x = wSRef.current.t;
          hSRef.current.x = hSRef.current.t;
          paint();
          callbacksRef.current.onFrameGrow();
          rafRef.current = 0;
          maybeFinish();
        }
      };
      rafRef.current = requestAnimationFrame(loop);
    };

    if (reduce) {
      for (let i = 0; i < wordCount; i++) {
        const anim = anims.get(i);
        const el = wordElsRef.current[i];
        if (anim) {
          anim.on = true;
          anim.s.x = 1;
          anim.s.t = 1;
          anim.done = true;
        }
        if (el) {
          el.style.opacity = "1";
          el.style.visibility = "visible";
          el.style.transform = "none";
          el.style.filter = "none";
        }
      }
      revealedCountRef.current = wordCount;
      measureTargets();
      paint();
      callbacksRef.current.onFrameGrow();
      maybeFinish();
      return;
    }

    const pumpReveal = () => {
      if (revealTimerRef.current !== null) return;
      const idx = revealedCountRef.current;
      const total = totalWordsRef.current;
      if (idx >= total) {
        maybeFinish();
        return;
      }

      const anim = anims.get(idx);
      const frames = Math.max(1, Math.ceil((finishByRef.current - performance.now()) / 20));
      const batch = finalizedRef.current ? Math.ceil((total - idx) / frames) : 1;
      for (let i = idx; i < idx + batch; i++) {
        const word = anims.get(i);
        const el = wordElsRef.current[i];
        if (word) {
          word.on = true;
          word.s.t = 1;
        }
        if (el) el.style.visibility = "visible";
      }
      revealedCountRef.current = idx + batch;

      measureTargets();
      paint();
      startLoop();

      const remaining = totalWordsRef.current - revealedCountRef.current;
      if (remaining > 0) {
        // 常规短中篇使用与 demo1 一致的自然呼吸节奏（34 / 54 / 105ms）；
        // 长文本按积压字数平滑微调，既保留清晰的逐字柔焦感，又避免等待过久。
        const basePause = anim?.pauseMs ?? 34;
        const speedScale =
          remaining <= 28 ? 1 : Math.max(0.32, 28 / remaining);
        const delay = finalizedRef.current && remaining >= frames
          ? 20
          : Math.max(12, Math.round(basePause * speedScale));
        revealTimerRef.current = window.setTimeout(() => {
          revealTimerRef.current = null;
          pumpReveal();
        }, delay);
      } else {
        maybeFinish();
      }
    };

    if (revealedCountRef.current < wordCount) {
      pumpReveal();
    } else {
      measureTargets();
      paint();
      startLoop();
      maybeFinish();
    }
  }, [tokens, finalized, containerRef]);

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
