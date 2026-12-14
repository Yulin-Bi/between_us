import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui/icons";
import { Button } from "./ui/button";
import { splitInviteMeta } from "../features/cards/postcard";
import { hapticLight } from "../lib/native-ux";

export interface AgreementRowItem {
  id: string;
  title: string;
  origin: "decision" | "card" | "negotiation";
  created_at: string;
  mine: boolean | null;
  peer: boolean | null;
  done: boolean;
  card_id?: string | null;
}

export function isAgreementOngoing(a: AgreementRowItem): boolean {
  if (a.origin === "negotiation") return false;
  return !a.done;
}

type SpringState = { x: number; v: number; t: number; k: number; c: number };

type RowSprings = {
  checked: boolean;
  struck: boolean;
  f: SpringState; // box fill
  p: SpringState; // box pop scale
  c: SpringState; // checkmark stroke draw
  k: SpringState; // strikethrough sweep
  timers: number[];
};

const makeSpring = (
  x: number,
  k: number,
  c: number,
  reduce: boolean,
): SpringState => ({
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
const COMPLETE_HOLD_MS = 640; // 等待四重弹簧（填充 + 绘勾 + 划线）播放完整
const EXIT_COLLAPSE_MS = 260; // 平滑收起行高，再正式切入「已完成」

/**
 * 空间「我们的约定」弹簧待办卡片：
 * - 与个人备忘待办卡片保持完全一致的纸本样式与四重弹簧动效（无编辑、无删除）；
 * - 在「进行中」视图勾选完成时：先完整播完回弹填充 -> 路径绘勾 -> 从左到右划线，
 *   动效结束后再平滑收起该行并自动转入「已完成」。
 */
export function AgreementTodoCard<T extends AgreementRowItem>({
  heading,
  countLabel,
  items,
  totalCount,
  doneCount,
  showHeader = true,
  exitOnComplete = false,
  exitOnReopen = false,
  isCompanion = false,
  disabled = false,
  onCommitToggle,
  onVisualDoneChange,
}: {
  heading?: string;
  /** 覆盖右上角滚轮计数（如「协商共识」栏显示「共 1 项」） */
  countLabel?: string;
  items: T[];
  totalCount: number;
  doneCount: number;
  showHeader?: boolean;
  /** 在「进行中」列表：若勾选后整条约定变为已完成，播完动效后自动滑出进入「已完成」 */
  exitOnComplete?: boolean;
  /** 在「已完成」列表：若取消勾选变为未完成，播完回退动效后自动滑出回到「进行中」 */
  exitOnReopen?: boolean;
  /** 单人陪伴空间中，小邀请单人勾选即完成 */
  isCompanion?: boolean;
  disabled?: boolean;
  onCommitToggle: (item: T) => Promise<boolean>;
  /** 勾选瞬间（乐观态）即时回传已完成总数，供顶部进度条零延迟联动 */
  onVisualDoneChange?: (visualDoneCount: number) => void;
}) {
  const [pendingState, setPendingState] = useState<
    Record<string, { nextMine: boolean; nextDone: boolean; exiting: boolean }>
  >({});
  const [detailItem, setDetailItem] = useState<T | null>(null);
  const detailBackdropDownRef = useRef(false);

  useEffect(() => {
    if (!detailItem) return;
    detailBackdropDownRef.current = false;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDetailItem(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detailItem]);

  const colRef = useRef<HTMLSpanElement | null>(null);
  const cbRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const pathRefs = useRef<Map<string, SVGPathElement>>(new Map());
  const textRefs = useRef<Map<string, HTMLSpanElement>>(new Map());

  const reduceRef = useRef(
    typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  const deltaDone = Object.entries(pendingState).reduce((acc, [id, st]) => {
    const row = items.find((r) => r.id === id);
    if (!row) return acc;
    const wasDone = !isAgreementOngoing(row);
    if (st.nextDone && !wasDone) return acc + 1;
    if (!st.nextDone && wasDone) return acc - 1;
    return acc;
  }, 0);
  const visualDoneCount = clamp(doneCount + deltaDone, 0, totalCount);

  useEffect(() => {
    onVisualDoneChange?.(visualDoneCount);
  }, [visualDoneCount, onVisualDoneChange]);

  const cntSpring = useRef<SpringState>(
    makeSpring(visualDoneCount, 260, 22, reduceRef.current),
  );
  const rowSprings = useRef<Map<string, RowSprings>>(new Map());
  const animationTimers = useRef<Map<string, number[]>>(new Map());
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

  useEffect(() => {
    const reduce = reduceRef.current;
    const activeIds = new Set(items.map((it) => it.id));
    let needsAnim = false;

    rowSprings.current.forEach((r, id) => {
      if (!activeIds.has(id)) {
        r.timers.forEach((t) => window.clearTimeout(t));
        rowSprings.current.delete(id);
      }
    });

    for (const item of items) {
      const pending = pendingState[item.id];
      const checked = pending ? pending.nextMine : !!item.mine;
      const struck =
        item.origin === "negotiation"
          ? false
          : pending
            ? pending.nextDone
            : !isAgreementOngoing(item);
      const existing = rowSprings.current.get(item.id);
      if (!existing) {
        rowSprings.current.set(item.id, {
          checked,
          struck,
          f: makeSpring(checked ? 1 : 0, 300, 24, reduce),
          p: makeSpring(1, 520, 13, reduce),
          c: makeSpring(checked ? 1 : 0, 160, 20, reduce),
          k: makeSpring(struck ? 1 : 0, 140, 22, reduce),
          timers: [],
        });
      } else if (existing.checked !== checked || existing.struck !== struck) {
        const checkedChanged = existing.checked !== checked;
        existing.checked = checked;
        existing.struck = struck;
        existing.timers.forEach((t) => window.clearTimeout(t));
        existing.timers = [];
        existing.f.t = checked ? 1 : 0;
        if (checkedChanged && !reduce) {
          existing.p.x = checked ? 0.72 : 0.86;
          existing.p.v = 5;
        }
        if (checked) {
          if (reduce) {
            existing.c.t = 1;
            existing.k.t = struck ? 1 : 0;
          } else {
            const t1 = window.setTimeout(() => {
              existing.timers = existing.timers.filter((x) => x !== t1);
              if (existing.checked) {
                existing.c.t = 1;
                startLoop();
              }
            }, 80);
            existing.timers.push(t1);
            if (struck) {
              const t2 = window.setTimeout(() => {
                existing.timers = existing.timers.filter((x) => x !== t2);
                if (existing.struck) {
                  existing.k.t = 1;
                  startLoop();
                }
              }, 160);
              existing.timers.push(t2);
            } else {
              existing.k.t = 0;
            }
          }
        } else {
          existing.c.t = 0;
          existing.k.t = struck ? 1 : 0;
        }
        needsAnim = true;
      }
    }

    if (cntSpring.current.t !== visualDoneCount) {
      cntSpring.current.t = visualDoneCount;
      needsAnim = true;
    }

    renderSprings();
    if (needsAnim) startLoop();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, pendingState, visualDoneCount]);

  useEffect(() => {
    const springsMap = rowSprings.current;
    const animationsMap = animationTimers.current;
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      springsMap.forEach((r) =>
        r.timers.forEach((t) => window.clearTimeout(t)),
      );
      animationsMap.forEach((list) =>
        list.forEach((t) => window.clearTimeout(t)),
      );
      animationsMap.clear();
    };
  }, []);

  const handleToggleItem = (item: T) => {
    if (disabled || item.origin === "negotiation" || item.mine === null) return;
    const current = pendingState[item.id]?.nextMine ?? item.mine;
    const nextMine = !current;
    const nextDone =
      item.origin === "card" && !isCompanion
        ? nextMine && !!item.peer
        : nextMine;
    const willExit =
      (exitOnComplete && nextDone) || (exitOnReopen && !nextDone);
    const timers: number[] = [];
    animationTimers.current
      .get(item.id)
      ?.forEach((t) => window.clearTimeout(t));
    animationTimers.current.set(item.id, timers);
    setPendingState((prev) => ({
      ...prev,
      [item.id]: { nextMine, nextDone, exiting: false },
    }));

    const clearVisual = () => {
      if (animationTimers.current.get(item.id) !== timers) return;
      timers.forEach((t) => window.clearTimeout(t));
      animationTimers.current.delete(item.id);
      setPendingState((prev) => {
        const copy = { ...prev };
        delete copy[item.id];
        return copy;
      });
    };
    // Start the write now. Only the local drawing may be cancelled on unmount.
    let settled = false;
    let animated = !willExit;
    void onCommitToggle({ ...item, mine: current }).then((ok) => {
      settled = true;
      if (!ok || animated) clearVisual();
    }, clearVisual);
    if (!willExit) return;
    const holdMs = reduceRef.current ? 120 : nextDone ? COMPLETE_HOLD_MS : 360;
    const collapseMs = reduceRef.current ? 80 : EXIT_COLLAPSE_MS;
    timers.push(
      window.setTimeout(() => {
        setPendingState((prev) =>
          prev[item.id]
            ? { ...prev, [item.id]: { ...prev[item.id], exiting: true } }
            : prev,
        );
      }, holdMs),
    );
    timers.push(
      window.setTimeout(() => {
        animated = true;
        if (settled) clearVisual();
      }, holdMs + collapseMs),
    );
  };

  const digits = Array.from(
    { length: Math.max(totalCount, 0) + 1 },
    (_, i) => i,
  );

  return (
    <section className="d1-todo-day-card d1-agreement-todo-card">
      {showHeader && (
        <header className="d1-todo-day-head">
          <h3>{heading ?? "共同约定"}</h3>
          {countLabel ? (
            <span className="d1-todo-day-cnt">{countLabel}</span>
          ) : (
            <span className="d1-todo-day-cnt" aria-live="polite">
              <span className="d1-todo-day-col" ref={colRef} aria-hidden="true">
                {digits.map((d) => (
                  <span key={d}>{d}</span>
                ))}
              </span>
              <span className="sr-only">{visualDoneCount}</span>
              <span>/ {totalCount} 已完成</span>
            </span>
          )}
        </header>
      )}

      <ul className="d1-todo-day-list">
        {items.map((agreement) => {
          const pending = pendingState[agreement.id];
          const checked = pending ? pending.nextMine : !!agreement.mine;
          const done =
            agreement.origin === "negotiation"
              ? false
              : pending
                ? pending.nextDone
                : !isAgreementOngoing(agreement);
          const isConsensus = agreement.origin === "negotiation";
          const exiting = !!pending?.exiting;
          const isReadonly = isConsensus || agreement.mine === null;
          const displayTitle =
            agreement.origin === "card"
              ? splitInviteMeta(agreement.title).text
              : agreement.title;

          const subtitle = isConsensus
            ? "协商共识 · 双方已确认"
            : agreement.origin === "card"
              ? isCompanion
                ? done
                  ? "小邀请 · 已完成"
                  : "小邀请 · 进行中"
                : done
                  ? "小邀请 · 双方已完成"
                  : checked
                    ? "小邀请 · 你已完成，等待对方"
                    : agreement.peer
                      ? "小邀请 · 对方已完成"
                      : "小邀请 · 待双方完成"
              : done
                ? "协商行动 · 已完成"
                : "协商行动 · 进行中";

          const isLong =
            displayTitle.length > 26 || displayTitle.includes("\n");

          return (
            <li
              key={`${agreement.origin}:${agreement.id}`}
              className={`d1-todo-day-item d1-agreement-todo-item${done ? " is-done" : ""}${isConsensus ? " is-consensus" : ""}${exiting ? " is-exiting" : ""}`}
            >
              <div
                className={`d1-todo-day-row d1-agreement-todo-row${isReadonly ? " is-readonly" : ""}`}
                onClick={() => setDetailItem(agreement)}
              >
                {isReadonly ? (
                  <span
                    className="d1-agreement-pin"
                    aria-hidden="true"
                    title="双方共同确认的协商约定"
                  >
                    <Icon name="discuss" size={13} />
                  </span>
                ) : (
                  <button
                    type="button"
                    role="checkbox"
                    aria-checked={checked}
                    aria-label={`${checked ? "取消完成" : "完成"}约定：${displayTitle}`}
                    disabled={disabled}
                    className="d1-cb"
                    ref={(el) => {
                      if (el) cbRefs.current.set(agreement.id, el);
                      else cbRefs.current.delete(agreement.id);
                    }}
                    onClick={(e) => {
                      e.stopPropagation();
                      hapticLight();
                      handleToggleItem(agreement);
                    }}
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path
                        ref={(el) => {
                          if (el) {
                            el.style.strokeDasharray = String(CHECK_LEN);
                            pathRefs.current.set(agreement.id, el);
                          } else {
                            pathRefs.current.delete(agreement.id);
                          }
                        }}
                        d="M6 12.5l4 4L18 8"
                      />
                    </svg>
                  </button>
                )}

                <div className="d1-todo-day-text-box">
                  <div className="d1-agreement-text-clamp">
                    <span
                      className="d1-todo-day-text"
                      ref={(el) => {
                        if (el) textRefs.current.set(agreement.id, el);
                        else textRefs.current.delete(agreement.id);
                      }}
                    >
                      {displayTitle}
                    </span>
                  </div>
                  <div className="d1-agreement-sub-row">
                    <small className="d1-agreement-sub">{subtitle}</small>
                    {isLong && (
                      <span
                        className="d1-agreement-more-cue"
                        aria-hidden="true"
                      >
                        查看全文 <Icon name="next" size={11} />
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </li>
          );
        })}
      </ul>

      {detailItem &&
        typeof document !== "undefined" &&
        (() => {
          const liveItem =
            items.find(
              (x) => x.id === detailItem.id && x.origin === detailItem.origin,
            ) ?? detailItem;
          const pending = pendingState[liveItem.id];
          const checked = pending ? pending.nextMine : !!liveItem.mine;
          const done =
            liveItem.origin === "negotiation"
              ? false
              : pending
                ? pending.nextDone
                : !isAgreementOngoing(liveItem);
          const isConsensus = liveItem.origin === "negotiation";
          const isReadonly = isConsensus || liveItem.mine === null;
          const fullText =
            liveItem.origin === "card"
              ? splitInviteMeta(liveItem.title).text
              : liveItem.title;
          const originLabel =
            liveItem.origin === "negotiation"
              ? "协商共识"
              : liveItem.origin === "card"
                ? "小邀请"
                : "协商行动";
          const statusLabel = isConsensus
            ? "双方已确认"
            : done
              ? isCompanion || liveItem.origin !== "card"
                ? "已完成"
                : "双方已完成"
              : liveItem.origin === "card" && !isCompanion
                ? checked
                  ? "你已完成 · 等待对方"
                  : liveItem.peer
                    ? "对方已完成"
                    : "待双方完成"
                : "进行中";
          const createdDate = liveItem.created_at
            ? new Date(liveItem.created_at).toLocaleDateString("zh-CN")
            : "";

          return createPortal(
            <div
              className="calendar-modal-backdrop"
              role="presentation"
              onPointerDown={(e) => {
                detailBackdropDownRef.current = e.target === e.currentTarget;
              }}
              onClick={(e) => {
                if (
                  e.target === e.currentTarget &&
                  detailBackdropDownRef.current
                ) {
                  detailBackdropDownRef.current = false;
                  setDetailItem(null);
                }
              }}
            >
              <div
                className="calendar-modal d1-agreement-detail-modal"
                role="dialog"
                aria-modal="true"
                aria-label="约定详情"
              >
                <header className="calendar-modal-head">
                  <h3>约定详情</h3>
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭约定详情"
                    onClick={() => setDetailItem(null)}
                  >
                    ×
                  </button>
                </header>

                <div className="d1-agreement-detail-pills">
                  <span className="d1-agreement-detail-pill">
                    {originLabel}
                  </span>
                  <span
                    className={`d1-agreement-detail-pill${done || isConsensus ? " is-done" : ""}`}
                  >
                    {statusLabel}
                  </span>
                </div>

                <p className="d1-agreement-detail-body">{fullText}</p>

                {createdDate && (
                  <div className="d1-agreement-detail-meta">
                    <span>生成于 {createdDate}</span>
                  </div>
                )}

                <div className="d1-agreement-detail-actions">
                  {!isReadonly && (
                    <Button
                      disabled={disabled}
                      onClick={() => {
                        setDetailItem(null);
                        handleToggleItem(liveItem);
                      }}
                    >
                      {checked ? "取消完成" : "标记已完成"}
                    </Button>
                  )}
                  <Button variant="outline" onClick={() => setDetailItem(null)}>
                    关闭
                  </Button>
                </div>
              </div>
            </div>,
            document.body,
          );
        })()}
    </section>
  );
}
