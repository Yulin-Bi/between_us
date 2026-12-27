import { useEffect, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { FeatureRow } from "../../components/prototype";
import { useApp } from "../../app/provider";
import { usePersonalItems } from "./service";
import { useAdvice } from "../insights/advice";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import { AdviceFeedback } from "../insights/feedback";
import { CalendarSheet } from "../../components/calendar-picker";
import {
  LongPressCard,
  RecordContextMenu,
  type ContextMenuTarget,
} from "../../components/record-context-menu";
import { TodoDayCard, type TodoDayItem } from "../../components/todo-day-card";
import { usePlaza } from "../plaza/service";
import { dayKey } from "../reviews/dates";
import {
  beijingDateKey,
  friendlyDateLabel,
  groupByDate,
} from "../../lib/date-groups";

type StackNotice = {
  id: string;
  kind: "due" | "advice" | "welcome" | "echo";
  tone: "oat" | "rose" | "sage";
  source: string;
  title: string;
  body: string;
  primaryLabel: string;
  secondaryLabel: string;
  todoId?: string;
  adviceId?: string;
};

// 虚拟窗口渲染上限：无论通知堆积多少条，DOM 节点数量恒定 O(1)，避免卡顿
const STACK_RENDER_BEHIND = 1; // 上一张（支持退场动画与右滑拉回）
const STACK_RENDER_AHEAD = 3; // 后 3 张（2 张可见堆叠 + 1 张隐藏缓冲）→ 堆叠区最多 5 张
const MODAL_RENDER_RADIUS = 1; // 弹窗仅渲染 [当前-1, 当前, 当前+1] → 最多 3 张
const MAX_VISIBLE_DOTS = 5; // 页码圆点上限 5 个

export function PersonalHub() {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const { user } = useApp();
  const { unreadEchoBottles, markEchoesRead } = usePlaza();
  const welcomeKey = `zhijian-welcome-suggestion-${user ?? "demo"}`;
  const [welcomeVisible, setWelcomeVisible] = useState(() => {
    try {
      return localStorage.getItem(welcomeKey) !== "hidden";
    } catch {
      return true;
    }
  });
  const hideWelcome = () => {
    try {
      localStorage.setItem(welcomeKey, "hidden");
    } catch {
      /* ignore */
    }
    setWelcomeVisible(false);
  };

  const [dismissedIds, setDismissedIds] = useState<Set<string>>(new Set());
  const [acceptedAdviceIds, setAcceptedAdviceIds] = useState<Set<string>>(
    new Set(),
  );
  const [activeIndex, setActiveIndex] = useState(0);
  const [detailOpen, setDetailOpen] = useState(false);

  // Separate drag state for the physical card stack vs. the detail modal carousel
  const [stackDragX, setStackDragX] = useState(0);
  const [stackDragging, setStackDragging] = useState(false);
  const [stackWidth, setStackWidth] = useState(356);
  const stackDeckRef = useRef<HTMLDivElement | null>(null);
  const stackDragStart = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);
  const stackDidSwipe = useRef(false);
  const stackLastSwipeAt = useRef(0);
  const noticeBackdropDownRef = useRef(false);

  const [modalDragX, setModalDragX] = useState(0);
  const [modalDragging, setModalDragging] = useState(false);
  const modalDragStart = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);
  const modalDidSwipe = useRef(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const [params, setParams] = useSearchParams();
  const selected = params.get("filter");
  const filter =
    selected === "memo" || selected === "advice" ? selected : "todo";
  const query = usePersonalItems(filter === "advice" ? "todo" : filter);
  const allTodos = usePersonalItems("todo");
  const advice = useAdvice();
  const spaces = useSpaces();
  const spaceName = (rid: string) =>
    (spaces.spaces ?? []).find((s) => s.id === rid)?.name ?? "关系空间";

  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const [calOpen, setCalOpen] = useState(false);
  const today = dayKey(new Date());
  const [calMonth, setCalMonth] = useState(() => today.slice(0, 7));
  const [contextMenu, setContextMenu] = useState<ContextMenuTarget | null>(
    null,
  );

  const formatShortDate = (raw: string) => {
    const key = raw.slice(0, 10);
    if (key === today) return "今天";
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key);
    if (!m) return key;
    const sameYear = m[1] === today.slice(0, 4);
    return sameYear
      ? `${Number(m[2])}月${Number(m[3])}日`
      : `${m[1]}年${Number(m[2])}月${Number(m[3])}日`;
  };

  const handleDeleteRecord = async (id: string, title: string) => {
    if (!(await confirm("删除后无法恢复。", title))) return;
    setBusy(true);
    try {
      await query.remove(id);
    } catch {
      setError("删除失败，请重试");
    } finally {
      setBusy(false);
    }
  };

  // 聚合多来源 Mango 通知：待办截止提醒 + 关系空间新建议 + 欢迎卡
  const stackNotices: StackNotice[] = [];
  const upcomingTodo = allTodos.items.find(
    (it) => !it.completed_at && it.due_at && !dismissedIds.has("due-" + it.id),
  );
  if (upcomingTodo) {
    stackNotices.push({
      id: "due-" + upcomingTodo.id,
      kind: "due",
      tone: "oat",
      source: "个人待办 · 即将截止",
      title: upcomingTodo.content,
      body: `计划于 ${upcomingTodo.due_at} 完成，趁记得顺手勾掉，或者改到更合适的一天。`,
      primaryLabel: "立即完成",
      secondaryLabel: "调整日期",
      todoId: upcomingTodo.id,
    });
  }
  if (unreadEchoBottles.length > 0 && !dismissedIds.has("echo:sea")) {
    const latestEcho = unreadEchoBottles[0];
    stackNotices.push({
      id: "echo:sea",
      kind: "echo",
      tone: "sage",
      source: "来自回声海 · 匿名回音",
      title: "你扔进海里的漂流瓶，收到了一句回音",
      body:
        latestEcho.echoReply?.body ??
        "有一位路过的旅人捡起了你的漂流瓶并留下了温柔回应。",
      primaryLabel: "去看看回音",
      secondaryLabel: "知道了",
    });
  }
  for (const a of (advice.data ?? []).filter(
    (x) => !x.accepted && !acceptedAdviceIds.has(x.id) && !dismissedIds.has(x.id),
  )) {
    stackNotices.push({
      id: a.id,
      kind: "advice",
      tone: "rose",
      source: `来自 ${spaceName(a.relationship_id)}`,
      title: a.title || "一个小建议",
      body: a.advice,
      primaryLabel: "收入建议",
      secondaryLabel: "暂不需要",
      adviceId: a.id,
    });
  }
  if (welcomeVisible && !dismissedIds.has("welcome")) {
    stackNotices.push({
      id: "welcome",
      kind: "welcome",
      tone: "sage",
      source: "来自 Mango",
      title: "欢迎来到知间",
      body: "希望你在这里收获温暖和成长，可以把这句话先放进待办里，慢慢记下属于自己的日常。",
      primaryLabel: "加入待办",
      secondaryLabel: "暂不需要",
    });
  }

  const totalNotices = stackNotices.length;
  const safeIndex =
    totalNotices > 0 ? Math.min(activeIndex, totalNotices - 1) : 0;

  useEffect(() => {
    if (totalNotices === 0 && detailOpen) setDetailOpen(false);
  }, [totalNotices, detailOpen]);

  useEffect(() => {
    if (!detailOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDetailOpen(false);
      else if (e.key === "ArrowRight" && totalNotices > 1) {
        setActiveIndex((prev) => Math.min(prev + 1, totalNotices - 1));
      } else if (e.key === "ArrowLeft" && totalNotices > 1) {
        setActiveIndex((prev) => Math.max(prev - 1, 0));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detailOpen, totalNotices]);

  const rubberband = (offset: number, dim: number, factor = 0.28) =>
    (offset * dim * factor) / (dim + factor * Math.abs(offset));

  const onStackPointerDown = (e: PointerEvent<HTMLElement>) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
    const measured = stackDeckRef.current?.clientWidth;
    if (measured && measured > 0) setStackWidth(measured);
    stackDragStart.current = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      captured: false,
      lastX: e.clientX,
      lastT: performance.now(),
      vx: 0,
    };
    stackDidSwipe.current = false;
  };

  const onStackPointerMove = (e: PointerEvent<HTMLElement>) => {
    const start = stackDragStart.current;
    if (!start || start.id !== e.pointerId) return;
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    if (!start.captured) {
      if (Math.abs(dx) <= 12 || Math.abs(dx) <= Math.abs(dy)) return;
      start.captured = true;
      stackDidSwipe.current = true;
      setStackDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    const now = performance.now();
    const dt = Math.max(1, now - start.lastT);
    const instVx = (e.clientX - start.lastX) / dt;
    start.vx = start.vx * 0.45 + instVx * 0.55;
    start.lastX = e.clientX;
    start.lastT = now;
    setStackDragX(dx);
  };

  const onStackPointerUp = (e: PointerEvent<HTMLElement>) => {
    const start = stackDragStart.current;
    if (!start || start.id !== e.pointerId) return;
    const dx = e.clientX - start.x;
    const projectedDx = dx + start.vx * 160;
    stackDragStart.current = null;
    setStackDragging(false);
    setStackDragX(0);
    if (stackDidSwipe.current) {
      stackLastSwipeAt.current = Date.now();
      if ((dx <= -52 || projectedDx <= -125) && safeIndex < totalNotices - 1) {
        setActiveIndex(safeIndex + 1);
      } else if ((dx >= 52 || projectedDx >= 125) && safeIndex > 0) {
        setActiveIndex(safeIndex - 1);
      }
    }
  };

  const onModalPointerDown = (e: PointerEvent<HTMLElement>) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
    modalDragStart.current = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      captured: false,
      lastX: e.clientX,
      lastT: performance.now(),
      vx: 0,
    };
    modalDidSwipe.current = false;
  };

  const onModalPointerMove = (e: PointerEvent<HTMLElement>) => {
    const start = modalDragStart.current;
    if (!start || start.id !== e.pointerId || totalNotices <= 1) return;
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    if (!start.captured) {
      if (Math.abs(dx) <= 12 || Math.abs(dx) <= Math.abs(dy)) return;
      start.captured = true;
      modalDidSwipe.current = true;
      setModalDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    const now = performance.now();
    const dt = Math.max(1, now - start.lastT);
    const instVx = (e.clientX - start.lastX) / dt;
    start.vx = start.vx * 0.45 + instVx * 0.55;
    start.lastX = e.clientX;
    start.lastT = now;
    let nextDx = dx;
    if (
      (safeIndex === 0 && dx > 0) ||
      (safeIndex === totalNotices - 1 && dx < 0)
    ) {
      nextDx = rubberband(dx, 320, 0.28);
    }
    setModalDragX(nextDx);
  };

  const onModalPointerUp = (e: PointerEvent<HTMLElement>) => {
    const start = modalDragStart.current;
    if (!start || start.id !== e.pointerId) return;
    const dx = e.clientX - start.x;
    const projectedDx = dx + start.vx * 160;
    modalDragStart.current = null;
    setModalDragging(false);
    setModalDragX(0);
    if (modalDidSwipe.current) {
      if ((dx <= -44 || projectedDx <= -115) && safeIndex < totalNotices - 1) {
        setActiveIndex(safeIndex + 1);
      } else if ((dx >= 44 || projectedDx >= 115) && safeIndex > 0) {
        setActiveIndex(safeIndex - 1);
      }
    }
  };

  const dismissNotice = (id: string) => {
    setDismissedIds((prev) => new Set(prev).add(id));
  };

  const handlePrimaryNotice = async (notice: StackNotice) => {
    setBusy(true);
    setError("");
    try {
      if (notice.kind === "due" && notice.todoId) {
        const target = allTodos.items.find((i) => i.id === notice.todoId);
        if (target) {
          await allTodos.save(
            { ...target, completed_at: new Date().toISOString() },
            target.id,
            true,
          );
        }
        dismissNotice(notice.id);
      } else if (notice.kind === "advice" && notice.adviceId) {
        setAcceptedAdviceIds((prev) => new Set(prev).add(notice.adviceId!));
        dismissNotice(notice.id);
      } else if (notice.kind === "echo") {
        markEchoesRead();
        setDetailOpen(false);
        navigate("/plaza/sea?tab=thrown");
      } else if (notice.kind === "welcome") {
        await query.save(
          {
            kind: "todo",
            content: "欢迎来到 Mango 的知间APP，希望你在这里收获温暖和成长。",
            due_at: null,
            completed_at: null,
          },
          crypto.randomUUID(),
          false,
        );
        hideWelcome();
      }
    } catch {
      setError("操作失败，请稍后重试。");
    } finally {
      setBusy(false);
    }
  };

  const handleSecondaryNotice = (notice: StackNotice) => {
    if (notice.kind === "due" && notice.todoId) {
      setDetailOpen(false);
      navigate("/memo/edit/" + notice.todoId);
      return;
    }
    if (notice.kind === "echo") {
      markEchoesRead();
      dismissNotice(notice.id);
      return;
    }
    if (notice.kind === "welcome") hideWelcome();
    else dismissNotice(notice.id);
  };

  const adviceList = (advice.data ?? []).filter(
    (a) => a.accepted || acceptedAdviceIds.has(a.id),
  );
  const visibleAdvice = selectedDate
    ? adviceList.filter((a) => beijingDateKey(a.created_at) === selectedDate)
    : adviceList;

  const dateFilteredItems = selectedDate
    ? query.items.filter((item) => {
        const key =
          item.kind === "todo" && item.due_at
            ? item.due_at.slice(0, 10)
            : beijingDateKey(item.created_at);
        return key === selectedDate;
      })
    : query.items;

  const todoDayGroups = (() => {
    if (filter !== "todo") return [];
    const map = new Map<string, typeof dateFilteredItems>();
    for (const item of dateFilteredItems) {
      const key = item.due_at ? item.due_at.slice(0, 10) : "__undated__";
      const list = map.get(key) ?? [];
      list.push(item);
      map.set(key, list);
    }
    const dayToMs = (dayStr: string) => {
      const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dayStr);
      return m ? Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : 0;
    };
    const todayMs = dayToMs(today);
    return [...map.entries()]
      .sort(([a], [b]) => {
        if (a === "__undated__") return 1;
        if (b === "__undated__") return -1;
        const distA = Math.abs(dayToMs(a) - todayMs);
        const distB = Math.abs(dayToMs(b) - todayMs);
        if (distA !== distB) return distA - distB;
        // 距离今天相同时，今天及未来日期优先于过去日期
        return b.localeCompare(a);
      })
      .map(([key, items]) => ({
        key,
        label: key === "__undated__" ? "随时可做" : formatShortDate(key),
        items,
      }));
  })();

  const handleToggleTodo = async (id: string, nextDone: boolean) => {
    const target = query.items.find((it) => it.id === id);
    if (!target) return;
    setContextMenu(null);
    setBusy(true);
    try {
      await query.save(
        {
          ...target,
          completed_at: nextDone ? new Date().toISOString() : null,
        },
        target.id,
        true,
      );
    } catch {
      setError("更新失败，请重试");
    } finally {
      setBusy(false);
    }
  };

  const openTodoContextMenu = (
    item: TodoDayItem,
    rect: ContextMenuTarget["rect"],
    dayLabel: string,
  ) => {
    const done = !!item.completed_at;
    setContextMenu({
      id: item.id,
      rect,
      preview: (
        <div className="d1-ctx-todo-preview">
          <span
            className={`d1-ctx-cb${done ? " is-done" : ""}`}
            aria-hidden="true"
          >
            {done && (
              <svg viewBox="0 0 24 24">
                <path d="M6 12.5l4 4L18 8" />
              </svg>
            )}
          </span>
          <div className="d1-ctx-todo-copy">
            <span className={done ? "is-done" : undefined}>{item.content}</span>
            <small>{dayLabel}</small>
          </div>
        </div>
      ),
      onEdit: () => navigate("/memo/edit/" + item.id),
      onDelete: () => void handleDeleteRecord(item.id, "删除这条待办？"),
    });
  };

  const openMemoContextMenu = (
    item: (typeof query.items)[number],
    rect: ContextMenuTarget["rect"],
  ) => {
    setContextMenu({
      id: item.id,
      rect,
      preview: (
        <article className="d1-memo-card is-preview">
          <p className="d1-memo-card-content">{item.content}</p>
          <footer className="d1-memo-card-foot">
            <time dateTime={item.created_at}>
              {new Date(item.created_at).toLocaleTimeString("zh-CN", {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </time>
          </footer>
        </article>
      ),
      onEdit: () => navigate("/memo/edit/" + item.id),
      onDelete: () => void handleDeleteRecord(item.id, "删除这条随记？"),
    });
  };

  const activeCalendarDays = new Set(
    filter === "advice"
      ? adviceList.map((a) => beijingDateKey(a.created_at))
      : query.items.map((item) =>
          item.kind === "todo" && item.due_at
            ? item.due_at.slice(0, 10)
            : beijingDateKey(item.created_at),
        ),
  );

  const openCalendar = () => {
    const firstActive = [...activeCalendarDays][0];
    setCalMonth((selectedDate ?? firstActive ?? today).slice(0, 7));
    setCalOpen(true);
  };

  const getDepthPose = (d: number) => {
    const cd = Math.max(0, Math.min(d, 3));
    const y =
      cd <= 1 ? cd * 9 : cd <= 2 ? 9 + (cd - 1) * 7 : 16 + (cd - 2) * 4;
    const scale = 1 - Math.min(cd, 2.5) * 0.048;
    const opacity = cd <= 2 ? 1 : Math.max(0, 3 - cd);
    const veil = Math.min(cd, 2) * 0.5;
    return { y, scale, opacity, veil };
  };

  const getStackCardPresentation = (idx: number) => {
    const rel = idx - safeIndex;
    const W = stackWidth || 356;
    const offLeft = -(W + 46);
    const transition = stackDragging
      ? "none"
      : "transform 340ms cubic-bezier(0.22, 1, 0.36, 1), opacity 220ms ease";

    // Regime A: Dragging left (advancing to next card underneath)
    if (stackDragX < 0) {
      const canNext = safeIndex < totalNotices - 1;
      if (!canNext) {
        if (rel === 0) {
          const rb = rubberband(stackDragX, W, 0.28);
          return {
            style: {
              transform: `translate3d(${rb}px, 0, 0) rotate(${(rb / W) * 2.4}deg)`,
              opacity: 1,
              zIndex: 30,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        return {
          style: {
            transform: `translate3d(${offLeft}px, 10px, 0) rotate(-5.5deg)`,
            opacity: 1,
            zIndex: 40 + rel,
            pointerEvents: "none" as const,
            transition,
          },
          veilFactor: 0,
          isFront: false,
        };
      }

      const p = Math.min(1, Math.max(0, -stackDragX / (W * 0.78)));
      if (rel === 0) {
        const ty = Math.abs(stackDragX) * 0.032;
        const rot = (stackDragX / W) * 5.2;
        return {
          style: {
            transform: `translate3d(${stackDragX}px, ${ty}px, 0) rotate(${rot}deg)`,
            opacity: 1,
            zIndex: 30,
            transition,
          },
          veilFactor: 0,
          isFront: true,
        };
      }
      if (rel > 0) {
        const pose = getDepthPose(rel - p);
        return {
          style: {
            transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
            opacity: pose.opacity,
            zIndex: 30 - rel,
            pointerEvents: "none" as const,
            transition,
          },
          veilFactor: pose.veil,
          isFront: false,
        };
      }
      return {
        style: {
          transform: `translate3d(${offLeft}px, 10px, 0) rotate(-5.5deg)`,
          opacity: 1,
          zIndex: 40 + rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: 0,
        isFront: false,
      };
    }

    // Regime B: Dragging right (pulling previous card back onto the deck)
    if (stackDragX > 0) {
      const canPrev = safeIndex > 0;
      if (!canPrev) {
        if (rel === 0) {
          const rb = rubberband(stackDragX, W, 0.28);
          return {
            style: {
              transform: `translate3d(${rb}px, 0, 0) rotate(${(rb / W) * 2.4}deg)`,
              opacity: 1,
              zIndex: 30,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        if (rel > 0) {
          const pose = getDepthPose(rel);
          return {
            style: {
              transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
              opacity: pose.opacity,
              zIndex: 30 - rel,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: pose.veil,
            isFront: false,
          };
        }
      } else {
        const p = Math.min(1, Math.max(0, stackDragX / (W * 0.78)));
        if (rel === -1) {
          const rawTx = offLeft + stackDragX * 1.1;
          const tx = rawTx <= 0 ? rawTx : rubberband(rawTx, W, 0.25);
          const rot = Math.min(0, (tx / W) * 5.2);
          const ty = Math.max(0, (1 - p) * 8);
          return {
            style: {
              transform: `translate3d(${tx}px, ${ty}px, 0) rotate(${rot}deg)`,
              opacity: 1,
              zIndex: 40,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: 0,
            isFront: true,
          };
        }
        if (rel >= 0) {
          const pose = getDepthPose(rel + p);
          return {
            style: {
              transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
              opacity: pose.opacity,
              zIndex: 30 - rel,
              pointerEvents: "none" as const,
              transition,
            },
            veilFactor: pose.veil,
            isFront: false,
          };
        }
      }
      return {
        style: {
          transform: `translate3d(${offLeft}px, 10px, 0) rotate(-5.5deg)`,
          opacity: 1,
          zIndex: 40 + rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: 0,
        isFront: false,
      };
    }

    // Regime C: Resting
    if (rel === 0) {
      return {
        style: {
          transform: "translate3d(0, 0, 0) scale(1)",
          opacity: 1,
          zIndex: 30,
          transition,
        },
        veilFactor: 0,
        isFront: true,
      };
    }
    if (rel > 0) {
      const pose = getDepthPose(rel);
      return {
        style: {
          transform: `translate3d(0, ${pose.y}px, 0) scale(${pose.scale})`,
          opacity: pose.opacity,
          zIndex: 30 - rel,
          pointerEvents: "none" as const,
          transition,
        },
        veilFactor: pose.veil,
        isFront: false,
      };
    }
    return {
      style: {
        transform: `translate3d(${offLeft}px, 10px, 0) rotate(-5.5deg)`,
        opacity: 1,
        zIndex: 40 + rel,
        pointerEvents: "none" as const,
        transition,
      },
      veilFactor: 0,
      isFront: false,
    };
  };

  const stackDeckHeight =
    totalNotices >= 3 ? 146 : totalNotices === 2 ? 139 : 130;

  // 按当前索引计算滑动窗口，保证通知堆叠与弹窗的 DOM 渲染上限恒定
  const stackWinStart = Math.max(0, safeIndex - STACK_RENDER_BEHIND);
  const stackWinEnd = Math.min(
    totalNotices - 1,
    safeIndex + STACK_RENDER_AHEAD,
  );
  const visibleStackItems =
    totalNotices > 0
      ? stackNotices
          .slice(stackWinStart, stackWinEnd + 1)
          .map((notice, offset) => ({ notice, idx: stackWinStart + offset }))
      : [];

  const modalWinStart = Math.max(0, safeIndex - MODAL_RENDER_RADIUS);
  const modalWinEnd = Math.min(
    totalNotices - 1,
    safeIndex + MODAL_RENDER_RADIUS,
  );
  const visibleModalItems =
    totalNotices > 0
      ? stackNotices
          .slice(modalWinStart, modalWinEnd + 1)
          .map((notice, offset) => ({ notice, idx: modalWinStart + offset }))
      : [];

  const dotStart =
    totalNotices <= MAX_VISIBLE_DOTS
      ? 0
      : Math.max(
          0,
          Math.min(
            safeIndex - Math.floor(MAX_VISIBLE_DOTS / 2),
            totalNotices - MAX_VISIBLE_DOTS,
          ),
        );
  const dotCount = Math.min(totalNotices, MAX_VISIBLE_DOTS);
  const visibleDots = Array.from({ length: dotCount }, (_, i) => {
    const idx = dotStart + i;
    const isEdge =
      totalNotices > MAX_VISIBLE_DOTS &&
      ((i === 0 && dotStart > 0) ||
        (i === dotCount - 1 && dotStart + dotCount < totalNotices));
    return { id: stackNotices[idx].id, idx, isEdge };
  });

  const currentNotice = stackNotices[safeIndex];

  const noticeModal =
    detailOpen && currentNotice && typeof document !== "undefined"
      ? createPortal(
          <div
            className="d1-notice-modal-backdrop"
            role="presentation"
            onPointerDown={(e) => {
              noticeBackdropDownRef.current = e.target === e.currentTarget;
            }}
            onClick={(e) => {
              if (e.target === e.currentTarget && noticeBackdropDownRef.current) {
                noticeBackdropDownRef.current = false;
                setDetailOpen(false);
              }
            }}
          >
            <div
              className="d1-notice-modal"
              role="dialog"
              aria-modal="true"
              aria-label="来自 Mango 的提醒详情"
            >
              <header className="d1-notice-modal-head">
                <strong style={{ fontSize: 14.5 }}>
                  来自 Mango
                  {totalNotices > 1 && (
                    <span
                      style={{
                        marginLeft: 6,
                        fontSize: 12,
                        fontWeight: 500,
                        color: "var(--secondary)",
                      }}
                    >
                      {safeIndex + 1} / {totalNotices}
                    </span>
                  )}
                </strong>
                <button
                  type="button"
                  className="d1-notice-modal-close"
                  aria-label="关闭通知详情"
                  onClick={() => setDetailOpen(false)}
                >
                  ×
                </button>
              </header>

              <div
                className="d1-modal-viewport"
                onPointerDown={onModalPointerDown}
                onPointerMove={onModalPointerMove}
                onPointerUp={onModalPointerUp}
                onPointerCancel={onModalPointerUp}
              >
                {visibleModalItems.map(({ notice, idx }) => (
                  <article
                    key={notice.id}
                    className="d1-modal-slide"
                    aria-hidden={idx !== safeIndex}
                    style={{
                      transform: `translate3d(calc(${(idx - safeIndex) * 100}% + ${modalDragX}px), 0, 0)`,
                      transition: modalDragging
                        ? "none"
                        : "transform 300ms cubic-bezier(0.22, 1, 0.36, 1)",
                    }}
                  >
                    <span className="d1-modal-source-pill">
                      <i
                        className={`d1-notify-dot tone-${notice.tone}`}
                        aria-hidden="true"
                      />
                      {notice.source}
                    </span>
                    <h2 className="d1-modal-title">{notice.title}</h2>
                    <p className="d1-modal-body">{notice.body}</p>
                  </article>
                ))}
              </div>

              <div className="d1-modal-actions-bar">
                <Button
                  disabled={busy}
                  onClick={() => void handlePrimaryNotice(currentNotice)}
                >
                  {currentNotice.primaryLabel}
                </Button>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => handleSecondaryNotice(currentNotice)}
                >
                  {currentNotice.secondaryLabel}
                </Button>
              </div>

              {totalNotices > 1 && (
                <footer className="d1-modal-footer">
                  <span className="d1-deck-dots" aria-hidden="true">
                    {visibleDots.map((dot) => (
                      <i
                        key={dot.id}
                        className={
                          dot.idx === safeIndex
                            ? "is-active"
                            : dot.isEdge
                              ? "is-edge"
                              : ""
                        }
                      />
                    ))}
                  </span>
                  <div className="d1-deck-stepper">
                    <button
                      type="button"
                      aria-label="上一条提醒"
                      disabled={safeIndex === 0}
                      onClick={() => setActiveIndex(Math.max(0, safeIndex - 1))}
                    >
                      <Icon name="back" size={12} />
                    </button>
                    <span>
                      {safeIndex + 1} / {totalNotices}
                    </span>
                    <button
                      type="button"
                      aria-label="下一条提醒"
                      disabled={safeIndex === totalNotices - 1}
                      onClick={() =>
                        setActiveIndex(
                          Math.min(totalNotices - 1, safeIndex + 1),
                        )
                      }
                    >
                      <Icon name="next" size={12} />
                    </button>
                  </div>
                </footer>
              )}
            </div>
          </div>,
          document.body,
        )
      : null;

  const calendarModal =
    calOpen && typeof document !== "undefined"
      ? createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setCalOpen(false);
            }}
          >
            <div
              className="calendar-modal"
              role="dialog"
              aria-modal="true"
              aria-label="按日期筛选"
            >
              <header className="calendar-modal-head">
                <h3>选择日期</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={() => {
                      setSelectedDate(today);
                      setCalOpen(false);
                    }}
                  >
                    今天
                  </button>
                  {selectedDate && (
                    <button
                      type="button"
                      className="text-action"
                      onClick={() => {
                        setSelectedDate(undefined);
                        setCalOpen(false);
                      }}
                    >
                      查看全部
                    </button>
                  )}
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭日历"
                    onClick={() => setCalOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              <CalendarSheet
                month={calMonth}
                selected={selectedDate}
                today={today}
                activeDays={activeCalendarDays}
                onMonthChange={setCalMonth}
                onSelect={(day) => {
                  setSelectedDate(day);
                  setCalOpen(false);
                }}
                legend={
                  <div className="calendar-legend">
                    <span>
                      <i className="dot-record" />
                      有记录的日期
                    </span>
                  </div>
                }
              />
            </div>
          </div>,
          document.body,
        )
      : null;

  return (
    <div className="personal-hub">
      <h1>个人备忘</h1>

      {totalNotices > 0 && (
        <section className="d1-notify-stack-wrap" aria-label="来自 Mango 的提醒">
          <div className="d1-notify-stack-head">
            <strong>
              来自 Mango
              <span className="d1-stack-badge">{totalNotices}</span>
            </strong>
            {totalNotices > 1 && (
              <div className="d1-deck-stepper">
                <button
                  type="button"
                  aria-label="上一条提醒"
                  disabled={safeIndex === 0}
                  onClick={() => setActiveIndex(Math.max(0, safeIndex - 1))}
                >
                  <Icon name="back" size={12} />
                </button>
                <span>
                  {safeIndex + 1} / {totalNotices}
                </span>
                <button
                  type="button"
                  aria-label="下一条提醒"
                  disabled={safeIndex === totalNotices - 1}
                  onClick={() =>
                    setActiveIndex(Math.min(totalNotices - 1, safeIndex + 1))
                  }
                >
                  <Icon name="next" size={12} />
                </button>
              </div>
            )}
          </div>

          <div
            ref={stackDeckRef}
            className="d1-notice-stack-deck"
            style={{ height: stackDeckHeight }}
            onPointerDown={onStackPointerDown}
            onPointerMove={onStackPointerMove}
            onPointerUp={onStackPointerUp}
            onPointerCancel={onStackPointerUp}
          >
            {visibleStackItems.map(({ notice, idx }) => {
              const { style, veilFactor, isFront } =
                getStackCardPresentation(idx);
              const isActive = idx === safeIndex;
              return (
                <article
                  key={notice.id}
                  className={`d1-stack-card${isFront ? " is-front" : ""}`}
                  style={style}
                  role={isActive ? "button" : undefined}
                  tabIndex={isActive ? 0 : -1}
                  aria-hidden={!isActive}
                  onClick={
                    isActive
                      ? () => {
                          if (Date.now() - stackLastSwipeAt.current < 260) return;
                          noticeBackdropDownRef.current = false;
                          setDetailOpen(true);
                        }
                      : undefined
                  }
                  onKeyDown={
                    isActive
                      ? (e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            noticeBackdropDownRef.current = false;
                            setDetailOpen(true);
                          }
                        }
                      : undefined
                  }
                >
                  <div className="d1-stack-card-inner">
                    <div className="d1-notify-top">
                      <span className="d1-notify-source">
                        <i
                          className={`d1-notify-dot tone-${notice.tone}`}
                          aria-hidden="true"
                        />
                        {notice.source}
                      </span>
                      <span className="d1-notice-detail-cue">
                        查看详情 <Icon name="next" size={12} />
                      </span>
                    </div>
                    <h3 className="d1-notify-title">{notice.title}</h3>
                    <p className="d1-notify-body-clamp">{notice.body}</p>
                  </div>
                  <div
                    className="d1-stack-card-veil"
                    style={{ opacity: veilFactor }}
                    aria-hidden="true"
                  />
                </article>
              );
            })}
          </div>
        </section>
      )}

      {noticeModal}
      <RecordContextMenu
        target={contextMenu}
        onClose={() => setContextMenu(null)}
      />

      <div className="d1-memo-toolbar">
        <div className="segmented" aria-label="筛选个人记录">
          {(
            [
              ["todo", "待办"],
              ["advice", "空间建议"],
              ["memo", "随记"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              aria-pressed={filter === key}
              onClick={() => {
                setContextMenu(null);
                setParams({ filter: key });
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="d1-memo-tool-actions">
          <button
            type="button"
            className={`d1-icon-circle${selectedDate ? " is-active" : ""}`}
            aria-label="选择日期"
            title="选择日期"
            onClick={openCalendar}
          >
            <Icon name="calendar" size={20} weight="regular" />
          </button>
          <Link
            className="d1-icon-circle"
            aria-label="新建"
            title="新建记录"
            to={"/memo/new?kind=" + (filter === "memo" ? "memo" : "todo")}
          >
            <svg
              width="19"
              height="19"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.05"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 5.25v13.5M5.25 12h13.5" />
            </svg>
          </Link>
        </div>
      </div>

      {selectedDate && (
        <div className="d1-active-date-pill">
          <Icon name="calendar" size={14} />
          <span>{friendlyDateLabel(selectedDate)}</span>
          <button
            type="button"
            aria-label="清除日期筛选"
            onClick={() => setSelectedDate(undefined)}
          >
            ×
          </button>
        </div>
      )}

      {calendarModal}

      {query.isLoading && filter !== "advice" && (
        <Loading label="正在读取个人记录" />
      )}
      {query.error && filter !== "advice" && (
        <p role="alert">
          {query.error.message}
          <button className="text-action" onClick={() => void query.refetch()}>
            重新加载
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}

      {filter === "advice" ? (
        advice.isLoading ? (
          <Loading label="正在读取建议" />
        ) : !visibleAdvice.length ? (
          <div className="journal-empty">
            <BrandIllustration name="empty-notes" />
            <h2>
              {selectedDate
                ? `${friendlyDateLabel(selectedDate)}没有空间建议`
                : "还没有建议"}
            </h2>
            <p>
              {selectedDate
                ? "点上方日历切换其他日期，或查看全部。"
                : "开启关系建议后，Mango 会在这里给你温和的提示。"}
            </p>
          </div>
        ) : (
          <div className="space-advice-list">
            {visibleAdvice.map((item) => (
              <article className="space-advice-card" key={item.id}>
                <header>
                  <span>
                    <Icon name="agent" size={15} />
                    {spaceName(item.relationship_id)}
                  </span>
                  <time dateTime={item.created_at}>
                    {new Date(item.created_at).toLocaleDateString("zh-CN", {
                      timeZone: "Asia/Shanghai",
                    })}
                  </time>
                </header>
                <h3>{item.title || "一个小建议"}</h3>
                <p className="space-advice-content">{item.advice}</p>
                <AdviceFeedback adviceId={item.id} />
              </article>
            ))}
          </div>
        )
      ) : !query.isLoading && !query.error && !dateFilteredItems.length ? (
        <div className="journal-empty">
          <BrandIllustration name="empty-notes" />
          <h2>
            {selectedDate
              ? `${friendlyDateLabel(selectedDate)}没有${filter === "memo" ? "随记" : "待办"}`
              : "这里还是空的"}
          </h2>
          <p>
            {selectedDate
              ? "可以点日历切换其他带小圆点的日期。"
              : "点右上角「＋」开始记下第一件事。"}
          </p>
        </div>
      ) : (
        !!dateFilteredItems.length &&
        (filter === "memo" ? (
          <div className="d1-record-list">
            {groupByDate(dateFilteredItems).map((group) => (
              <section className="date-group-section" key={group.key}>
                <div className="date-group-heading">
                  <span>{group.label}</span>
                </div>
                <div className="d1-record-group-items">
                  {group.items.map((item) => (
                    <LongPressCard
                      key={item.id}
                      disabled={busy}
                      className={
                        contextMenu?.id === item.id ? "is-lifted" : undefined
                      }
                      onLongPress={(rect) => openMemoContextMenu(item, rect)}
                    >
                      <article
                        className="d1-memo-card"
                        data-kind={item.kind}
                      >
                        <p className="d1-memo-card-content">{item.content}</p>
                        <footer className="d1-memo-card-foot">
                          <time dateTime={item.created_at}>
                            {new Date(item.created_at).toLocaleTimeString(
                              "zh-CN",
                              { hour: "2-digit", minute: "2-digit" },
                            )}
                          </time>
                        </footer>
                      </article>
                    </LongPressCard>
                  ))}
                </div>
              </section>
            ))}
          </div>
        ) : (
          <div className="d1-todo-day-stack">
            {todoDayGroups.map((group) => (
              <TodoDayCard
                key={group.key}
                label={group.label}
                items={group.items}
                activeMenuId={contextMenu?.id ?? null}
                onOpenMenu={openTodoContextMenu}
                onToggle={(id, nextDone) => void handleToggleTodo(id, nextDone)}
                disabled={busy}
              />
            ))}
          </div>
        ))
      )}

      {query.hasNextPage && filter !== "advice" && (
        <div className="d1-list-load-more">
          <Button
            type="button"
            variant="ghost"
            disabled={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {query.isFetchingNextPage ? "正在加载…" : "加载更多"}
          </Button>
        </div>
      )}

      <FeatureRow
        to="/settings/reviews/memo"
        icon="notes"
        title="最近生活"
        description="回看自己留下的生活记录"
      />
    </div>
  );
}
