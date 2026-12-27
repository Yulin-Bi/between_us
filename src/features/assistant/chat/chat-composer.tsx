import {
  useCallback,
  useEffect,
  useRef,
  type KeyboardEvent,
} from "react";

export type PromptStatusKind = "idle" | "think" | "done" | "stopped";

type Spring = { x: number; v: number; t: number; k: number; c: number };

const FIELD_MIN_H = 22;
const FIELD_MAX_H = 96;
const STATUS_MAX_H = 30;

function clamp(v: number, min: number, max: number) {
  return Math.max(min, Math.min(max, v));
}

function stepSpring(s: Spring, dt: number) {
  const a = -s.k * (s.x - s.t) - s.c * s.v;
  s.v += a * dt;
  s.x += s.v * dt;
}

function isSettled(s: Spring) {
  return Math.abs(s.x - s.t) < 0.002 && Math.abs(s.v) < 0.002;
}

/**
 * 吸底输入条（Motion Studies Prompt Box 风格，与 demo1 完全一致）：
 * - 顶部弹簧展开状态栏：实时展示 Agent 思考与查记忆/查记录进度（流光文字 + 脉动圆点）；
 * - 文本框弹簧自适应高度（22px–96px）；
 * - 发送键 ↔ 停止键弹簧形变切换。
 */
export function ChatComposer({
  value,
  onChange,
  onSend,
  onStop,
  busy,
  disabled = false,
  ariaLabel = "给私人助手的话",
  placeholder,
  maxLength = 2000,
  statusKind = "idle",
  statusLabel = "",
  statusOpen = false,
  onSpringFrame,
}: {
  value: string;
  onChange: (next: string) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  busy: boolean;
  disabled?: boolean;
  ariaLabel?: string;
  placeholder?: string;
  maxLength?: number;
  statusKind?: PromptStatusKind;
  statusLabel?: string;
  statusOpen?: boolean;
  onSpringFrame?: () => void;
}) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const statusElRef = useRef<HTMLDivElement>(null);
  const arrowElRef = useRef<HTMLSpanElement>(null);
  const stopElRef = useRef<HTMLSpanElement>(null);
  const onSpringFrameRef = useRef(onSpringFrame);
  useEffect(() => {
    onSpringFrameRef.current = onSpringFrame;
  }, [onSpringFrame]);

  const springsRef = useRef<{ H: Spring; SH: Spring; M: Spring }>({
    H: { x: FIELD_MIN_H, v: 0, t: FIELD_MIN_H, k: 420, c: 34 },
    SH: { x: 0, v: 0, t: 0, k: 380, c: 30 },
    M: { x: 0, v: 0, t: 0, k: 520, c: 30 },
  });
  const rafRef = useRef(0);
  const lastFrameRef = useRef(0);

  const paintSprings = useCallback(() => {
    const { H, SH, M } = springsRef.current;
    const field = textareaRef.current;
    if (field) {
      field.style.height = `${Math.max(FIELD_MIN_H, H.x).toFixed(2)}px`;
    }
    const statusEl = statusElRef.current;
    if (statusEl) {
      const o = clamp(SH.x, 0, 1);
      statusEl.style.height = `${(Math.max(0, SH.x) * STATUS_MAX_H).toFixed(2)}px`;
      statusEl.style.opacity = o.toFixed(3);
    }
    const m = clamp(M.x, 0, 1.2);
    const arrow = arrowElRef.current;
    if (arrow) {
      arrow.style.transform = `scale(${Math.max(0, 1 - m).toFixed(4)}) rotate(${(m * 90).toFixed(2)}deg)`;
      arrow.style.opacity = clamp(1 - m * 1.15, 0, 1).toFixed(3);
    }
    const stop = stopElRef.current;
    if (stop) {
      stop.style.transform = `scale(${Math.max(0, m).toFixed(4)})`;
      stop.style.opacity = clamp(m * 1.15, 0, 1).toFixed(3);
    }
    onSpringFrameRef.current?.();
  }, []);

  const wakeSprings = useCallback(() => {
    const reduce =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) {
      const { H, SH, M } = springsRef.current;
      H.x = H.t;
      H.v = 0;
      SH.x = SH.t;
      SH.v = 0;
      M.x = M.t;
      M.v = 0;
      paintSprings();
      return;
    }
    if (rafRef.current) return;
    lastFrameRef.current = performance.now();
    const tick = (now: number) => {
      const dt = Math.min((now - lastFrameRef.current) / 1000, 1 / 30);
      lastFrameRef.current = now;
      const { H, SH, M } = springsRef.current;
      const sub = 4;
      for (let i = 0; i < sub; i++) {
        stepSpring(H, dt / sub);
        stepSpring(SH, dt / sub);
        stepSpring(M, dt / sub);
      }
      if (isSettled(H) && isSettled(SH) && isSettled(M)) {
        H.x = H.t;
        H.v = 0;
        SH.x = SH.t;
        SH.v = 0;
        M.x = M.t;
        M.v = 0;
        paintSprings();
        rafRef.current = 0;
        return;
      }
      paintSprings();
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  }, [paintSprings]);

  const measureFieldHeight = useCallback(() => {
    const field = textareaRef.current;
    if (!field) return;
    const { H } = springsRef.current;
    field.style.height = "auto";
    const scrollH = field.scrollHeight;
    const target = clamp(scrollH, FIELD_MIN_H, FIELD_MAX_H);
    field.style.overflowY = scrollH > FIELD_MAX_H ? "auto" : "hidden";
    field.style.height = `${Math.max(FIELD_MIN_H, H.x).toFixed(2)}px`;
    H.t = target;
    wakeSprings();
  }, [wakeSprings]);

  useEffect(() => {
    paintSprings();
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [paintSprings]);

  useEffect(() => {
    measureFieldHeight();
  }, [value, measureFieldHeight]);

  useEffect(() => {
    springsRef.current.SH.t = statusOpen ? 1 : 0;
    springsRef.current.M.t = busy ? 1 : 0;
    wakeSprings();
  }, [statusOpen, busy, wakeSprings]);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (disabled || busy) return;
    if (
      e.key === "Enter" &&
      !e.shiftKey &&
      !e.nativeEvent.isComposing &&
      window.matchMedia("(hover: hover)").matches
    ) {
      e.preventDefault();
      onSend(value);
    }
  };

  const ready = busy || (!disabled && value.trim().length > 0);

  return (
    <form
      className="d1-prompt-box"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy) onStop();
        else if (!disabled) onSend(value);
      }}
    >
      <div
        ref={statusElRef}
        className={`d1-pb-status${
          statusKind !== "idle" ? ` is-${statusKind}` : ""
        }`}
        role="status"
        aria-live="polite"
      >
        <span className="d1-pb-mark" aria-hidden="true" />
        <span className="d1-pb-label">{statusLabel}</span>
      </div>
      <div className="d1-pb-row">
        <textarea
          ref={textareaRef}
          className="d1-pb-field"
          rows={1}
          aria-label={ariaLabel}
          placeholder={
            placeholder ?? (disabled ? "正在恢复私人会话……" : "想聊点什么……")
          }
          enterKeyHint="send"
          maxLength={maxLength}
          disabled={disabled}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
        />
        <button
          type="button"
          className={`d1-pb-send${ready ? " is-ready" : ""}${
            busy ? " is-busy" : ""
          }`}
          aria-label={busy ? "停止生成" : "发送"}
          disabled={!ready}
          onClick={() => {
            if (busy) onStop();
            else if (!disabled) onSend(value);
          }}
        >
          <span ref={arrowElRef} className="d1-pb-arrow" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M12 19V5M6 11l6-6 6 6" />
            </svg>
          </span>
          <span ref={stopElRef} className="d1-pb-stop" aria-hidden="true" />
        </button>
      </div>
    </form>
  );
}
