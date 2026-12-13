import { useEffect, useLayoutEffect, useMemo, useRef } from "react";

type Spring = { x: number; v: number; t: number; k: number; c: number };

type RawToken =
  | { kind: "word"; text: string }
  | { kind: "space"; text: string }
  | { kind: "newline"; text: string };

type WordAnim = {
  s: Spring;
  on: boolean;
  done: boolean;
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
 * 将实时到达的 SSE 文本按中英自然颗粒切分：
 * - 中文单字吸附后置标点、前置引号吸附后字，连续英文/数字保持整词，
 *   让流式气泡与最终静态排版换行一致、无标点孤立。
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

    tokens.push({ kind: "word", text: chunk });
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
 * 真实 SSE 实时驱动的弹簧生长流式气泡（复刻 demo1 StreamingBubble）：
 * - 随 SSE chunk 增量到达，新词元逐个以柔焦上浮弹簧显影；
 * - 气泡宽高以弹簧跟随文字逐行平滑延展，不闪烁、不跳变。
 */
export function LiveStreamingBubble({
  text,
  containerRef,
  onFrameGrow,
}: {
  text: string;
  containerRef: React.RefObject<HTMLElement | null>;
  onFrameGrow: () => void;
}) {
  const tokens = useMemo(() => tokenizeLiveText(text), [text]);
  const bubbleRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLParagraphElement>(null);
  const wordElsRef = useRef<Array<HTMLSpanElement | null>>([]);
  const wordAnimsRef = useRef<Map<number, WordAnim>>(new Map());
  const timersRef = useRef<number[]>([]);
  const rafRef = useRef(0);
  const lastNowRef = useRef(0);
  const initializedSizeRef = useRef(false);
  const enterSRef = useRef<Spring>({ x: 0, v: 0, t: 1, k: 300, c: 22 });
  const wSRef = useRef<Spring>({ x: 76, v: 0, t: 76, k: 260, c: 26 });
  const hSRef = useRef<Spring>({ x: 46, v: 0, t: 46, k: 260, c: 26 });
  const onFrameGrowRef = useRef(onFrameGrow);
  useEffect(() => {
    onFrameGrowRef.current = onFrameGrow;
  }, [onFrameGrow]);

  const reduceRef = useRef(
    typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  // Reset per-bubble animation map on unmount
  useEffect(() => {
    const timers = timersRef.current;
    const anims = wordAnimsRef.current;
    return () => {
      timers.forEach((t) => window.clearTimeout(t));
      timers.length = 0;
      anims.clear();
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
    };
  }, []);

  useLayoutEffect(() => {
    const bubbleEl = bubbleRef.current;
    const textEl = textRef.current;
    if (!bubbleEl || !textEl) return;

    const reduce = reduceRef.current;
    const { maxBubbleW, maxInnerW } = computeMaxMetrics(containerRef.current);
    textEl.style.width = `${maxInnerW}px`;

    const wordCount = tokens.reduce(
      (n, t) => (t.kind === "word" ? n + 1 : n),
      0,
    );
    if (wordCount === 0) return;

    const anims = wordAnimsRef.current;

    const measureTargets = () => {
      const firstEl = wordElsRef.current[0];
      if (!firstEl) return;
      let maxRight = firstEl.offsetLeft + firstEl.offsetWidth;
      let maxBottom = firstEl.offsetTop + firstEl.offsetHeight;
      let wrapped = false;
      for (let i = 0; i < wordCount; i++) {
        const anim = anims.get(i);
        const el = wordElsRef.current[i];
        if (!el || !anim?.on) continue;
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
        onFrameGrowRef.current();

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
          onFrameGrowRef.current();
          rafRef.current = 0;
        }
      };
      rafRef.current = requestAnimationFrame(loop);
    };

    // Detect newly arrived word indices in this SSE update
    const newlyArrived: number[] = [];
    for (let i = 0; i < wordCount; i++) {
      if (!anims.has(i)) {
        anims.set(i, {
          s: { x: reduce ? 1 : 0, v: 0, t: reduce ? 1 : 0, k: 340, c: 26 },
          on: false,
          done: false,
        });
        const el = wordElsRef.current[i];
        if (el) {
          el.style.opacity = reduce ? "1" : "0";
          el.style.visibility = reduce ? "visible" : "hidden";
          el.style.transform = reduce ? "none" : "translateY(6px)";
          el.style.filter = reduce ? "none" : "blur(4px)";
        }
        newlyArrived.push(i);
      }
    }

    if (newlyArrived.length > 0) {
      const stepDelay =
        newlyArrived.length > 1
          ? Math.min(22, Math.floor(130 / newlyArrived.length))
          : 0;
      newlyArrived.forEach((wordIdx, batchOffset) => {
        const reveal = () => {
          const anim = anims.get(wordIdx);
          const el = wordElsRef.current[wordIdx];
          if (!anim || anim.on) return;
          anim.on = true;
          anim.s.t = 1;
          if (reduce) anim.s.x = 1;
          if (el) el.style.visibility = "visible";
          measureTargets();
          paint();
          startLoop();
        };
        if (batchOffset === 0 || reduce) {
          reveal();
        } else {
          const timer = window.setTimeout(() => {
            timersRef.current = timersRef.current.filter((t) => t !== timer);
            reveal();
          }, batchOffset * stepDelay);
          timersRef.current.push(timer);
        }
      });
    } else {
      measureTargets();
      paint();
      startLoop();
    }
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
