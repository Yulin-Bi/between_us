import { useEffect, useRef } from "react";
import { LongPressCard, type ContextMenuTarget } from "./record-context-menu";
import { Icon } from "./ui/icons";
import { hapticLight } from "../lib/native-ux";

export type TodoDayItem = {
  id: string;
  content: string;
  completed_at: string | null;
  repeat_rule?: "daily" | "weekly" | null;
};

type SpringState = { x: number; v: number; t: number; k: number; c: number };

type RowSprings = {
  on: boolean;
  f: SpringState; // box fill
  p: SpringState; // box pop scale
  c: SpringState; // checkmark stroke draw
  k: SpringState; // strikethrough sweep
  timers: number[];
};

const makeSpring = (x: number, k: number, c: number, reduce: boolean): SpringState => ({
  x,
  v: 0,
  t: x,
  k,
  c: reduce ? 2 * Math.sqrt(k) : c,
});

const stepSpring = (s: SpringState, dt: number) => {
  const a = -s.k * (s.x - s.t) - s.c * s.v;
  s.v += a * dt;
  s.x += s.v * dt;
};

const isSettled = (s: SpringState) =>
  Math.abs(s.x - s.t) < 0.0008 && Math.abs(s.v) < 0.0008;

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

const ROW_DIGIT_H = 18;
const CHECK_LEN = 18;

/**
 * 同日待办弹簧分组卡片：
 * - 同一天的待办（未完成 + 已完成）收进同一张纸本卡片内，不同日期分开成卡；
 * - 复刻 Motion Studies Checkbox List 完整四重弹簧动效：
 *   方框回弹填充 -> +80ms 对勾路径绘制 -> +160ms 文字从左到右划线 -> 顶栏数字滚轮计数；
 * - 每一行仍支持右滑/左滑呼出「编辑 / 删除」，保持正文 100% 全宽完整呈现。
 */
export function TodoDayCard({
  label,
  items,
  activeMenuId = null,
  onOpenMenu,
  onToggle,
  disabled,
}: {
  label: string;
  items: TodoDayItem[];
  activeMenuId?: string | null;
  onOpenMenu?: (
    item: TodoDayItem,
    rect: ContextMenuTarget["rect"],
    dayLabel: string,
  ) => void;
  onToggle: (id: string, nextDone: boolean) => void;
  disabled?: boolean;
}) {
  const doneCount = items.filter((it) => !!it.completed_at).length;

  const colRef = useRef<HTMLSpanElement | null>(null);
  const cbRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const pathRefs = useRef<Map<string, SVGPathElement>>(new Map());
  const textRefs = useRef<Map<string, HTMLSpanElement>>(new Map());

  const reduceRef = useRef(
    typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const cntSpring = useRef<SpringState>(
    makeSpring(doneCount, 260, 22, reduceRef.current),
  );
  const rowSprings = useRef<Map<string, RowSprings>>(new Map());
  const rafRef = useRef<number | null>(null);
  const lastTimeRef = useRef<number>(0);

  const renderSprings = () => {
    const col = colRef.current;
    if (col) {
      const y = (-ROW_DIGIT_H * cntSpring.current.x).toFixed(2);
      for (let i = 0; i < col.children.length; i++) {
        (col.children[i] as HTMLElement).style.transform = `translateY(${y}px)`;
      }
    }
    rowSprings.current.forEach((r, id) => {
      const cb = cbRefs.current.get(id);
      const path = pathRefs.current.get(id);
      const text = textRefs.current.get(id);
      const f = clamp(r.f.x, 0, 1);
      if (cb) {
        cb.style.background =
          f > 0.01
            ? `color-mix(in srgb, var(--d1-check-fill, var(--accent)) ${(f * 100).toFixed(1)}%, var(--d1-cb-idle))`
            : "";
        cb.style.transform = `scale(${r.p.x.toFixed(4)})`;
      }
      if (path) {
        path.style.strokeDashoffset = (
          CHECK_LEN *
          (1 - clamp(r.c.x, 0, 1))
        ).toFixed(2);
      }
      if (text) {
        const pct = (clamp(r.k.x, 0, 1) * 100).toFixed(2);
        text.style.backgroundSize = `${pct}% 1.5px`;
      }
    });
  };

  const startLoop = () => {
    if (rafRef.current !== null) return;
    lastTimeRef.current = performance.now();
    const tick = (now: number) => {
      const dt = Math.min((now - lastTimeRef.current) / 1000, 1 / 30);
      lastTimeRef.current = now;
      const sub = 4;
      const stepDt = dt / sub;
      for (let i = 0; i < sub; i++) {
        stepSpring(cntSpring.current, stepDt);
        rowSprings.current.forEach((r) => {
          stepSpring(r.f, stepDt);
          stepSpring(r.p, stepDt);
          stepSpring(r.c, stepDt);
          stepSpring(r.k, stepDt);
        });
      }
      renderSprings();

      let active = !isSettled(cntSpring.current);
      if (!active) {
        rowSprings.current.forEach((r) => {
          if (
            !isSettled(r.f) ||
            !isSettled(r.p) ||
            !isSettled(r.c) ||
            !isSettled(r.k) ||
            r.timers.length > 0
          ) {
            active = true;
          }
        });
      }
      if (active) {
        rafRef.current = requestAnimationFrame(tick);
      } else {
        // Snap cleanly to exact target values when idle
        cntSpring.current.x = cntSpring.current.t;
        cntSpring.current.v = 0;
        rowSprings.current.forEach((r) => {
          r.f.x = r.f.t;
          r.f.v = 0;
          r.p.x = r.p.t;
          r.p.v = 0;
          r.c.x = r.c.t;
          r.c.v = 0;
          r.k.x = r.k.t;
          r.k.v = 0;
        });
        renderSprings();
        rafRef.current = null;
      }
    };
    rafRef.current = requestAnimationFrame(tick);
  };

  // Sync springs whenever items or completion state change
  useEffect(() => {
    const reduce = reduceRef.current;
    const activeIds = new Set(items.map((it) => it.id));
    let needsAnim = false;

    // Prune deleted items
    rowSprings.current.forEach((r, id) => {
      if (!activeIds.has(id)) {
        r.timers.forEach((t) => window.clearTimeout(t));
        rowSprings.current.delete(id);
      }
    });

    for (const item of items) {
      const done = !!item.completed_at;
      const existing = rowSprings.current.get(item.id);
      if (!existing) {
        rowSprings.current.set(item.id, {
          on: done,
          f: makeSpring(done ? 1 : 0, 300, 24, reduce),
          p: makeSpring(1, 520, 13, reduce),
          c: makeSpring(done ? 1 : 0, 160, 20, reduce),
          k: makeSpring(done ? 1 : 0, 140, 22, reduce),
          timers: [],
        });
      } else if (existing.on !== done) {
        existing.on = done;
        existing.timers.forEach((t) => window.clearTimeout(t));
        existing.timers = [];
        existing.f.t = done ? 1 : 0;
        if (!reduce) {
          existing.p.x = done ? 0.72 : 0.86;
          existing.p.v = 5;
        }
        if (done) {
          if (reduce) {
            existing.c.t = 1;
            existing.k.t = 1;
          } else {
            const t1 = window.setTimeout(() => {
              existing.timers = existing.timers.filter((x) => x !== t1);
              if (existing.on) {
                existing.c.t = 1;
                startLoop();
              }
            }, 80);
            const t2 = window.setTimeout(() => {
              existing.timers = existing.timers.filter((x) => x !== t2);
              if (existing.on) {
                existing.k.t = 1;
                startLoop();
              }
            }, 160);
            existing.timers.push(t1, t2);
          }
        } else {
          existing.c.t = 0;
          existing.k.t = 0;
        }
        needsAnim = true;
      }
    }

    if (cntSpring.current.t !== doneCount) {
      cntSpring.current.t = doneCount;
      needsAnim = true;
    }

    renderSprings();
    if (needsAnim) startLoop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, doneCount]);

  useEffect(() => {
    const springsMap = rowSprings.current;
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      springsMap.forEach((r) =>
        r.timers.forEach((t) => window.clearTimeout(t)),
      );
    };
  }, []);

  const digits = Array.from({ length: items.length + 1 }, (_, i) => i);

  return (
    <section className="d1-todo-day-card" aria-label={`${label}的待办`}>
      <header className="d1-todo-day-head">
        <h3>{label}</h3>
        <span className="d1-todo-day-cnt" aria-live="polite">
          <span className="d1-todo-day-col" ref={colRef} aria-hidden="true">
            {digits.map((d) => (
              <span key={d}>{d}</span>
            ))}
          </span>
          <span className="sr-only">{doneCount}</span>
          <span>/ {items.length} 已完成</span>
        </span>
      </header>

      <ul className="d1-todo-day-list">
        {items.map((item) => {
          const done = !!item.completed_at;
          const isLifted = activeMenuId === item.id;
          const handleTriggerToggle = () => {
            if (disabled) return;
            hapticLight();
            onToggle(item.id, !done);
          };

          const rowBody = (
            <div
              className="d1-todo-day-row"
              onClick={onOpenMenu ? undefined : handleTriggerToggle}
            >
              <button
                type="button"
                role="checkbox"
                aria-checked={done}
                aria-label={`${done ? "恢复" : "完成"}待办：${item.content}`}
                disabled={disabled}
                className="d1-cb"
                ref={(el) => {
                  if (el) cbRefs.current.set(item.id, el);
                  else cbRefs.current.delete(item.id);
                }}
                onClick={(e) => {
                  if (!onOpenMenu) e.stopPropagation();
                  handleTriggerToggle();
                }}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path
                    ref={(el) => {
                      if (el) {
                        el.style.strokeDasharray = String(CHECK_LEN);
                        pathRefs.current.set(item.id, el);
                      } else {
                        pathRefs.current.delete(item.id);
                      }
                    }}
                    d="M6 12.5l4 4L18 8"
                  />
                </svg>
              </button>
              <div className="d1-todo-day-text-box">
                <span
                  className="d1-todo-day-text"
                  ref={(el) => {
                    if (el) textRefs.current.set(item.id, el);
                    else textRefs.current.delete(item.id);
                  }}
                >
                  {item.content}
                </span>
                {item.repeat_rule && (
                  <span
                    className="d1-todo-repeat-badge"
                    aria-label={
                      item.repeat_rule === "daily" ? "每天重复" : "每周重复"
                    }
                  >
                    <Icon name="repeat" size={11} />
                    <span>{item.repeat_rule === "daily" ? "每天" : "每周"}</span>
                  </span>
                )}
              </div>
            </div>
          );

          return (
            <li
              key={item.id}
              className={`d1-todo-day-item${done ? " is-done" : ""}${isLifted ? " is-lifted" : ""}`}
            >
              {onOpenMenu ? (
                <LongPressCard
                  disabled={disabled}
                  onTap={handleTriggerToggle}
                  onLongPress={(rect) => onOpenMenu(item, rect, label)}
                >
                  {rowBody}
                </LongPressCard>
              ) : (
                rowBody
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
