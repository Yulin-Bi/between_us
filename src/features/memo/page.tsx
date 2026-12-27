import { useEffect, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Loading } from "../../components/ui/loading";
import { Icon } from "../../components/ui/icons";
import { SheetModal } from "../../components/ui/sheet-modal";
import { BrandIllustration } from "../../components/brand/assets";
import { FeatureRow } from "../../components/page-primitives";
import { useApp } from "../../app/provider";
import { usePersonalActiveDays, usePersonalItems } from "./service";
import {
  useAdvice,
  useAdviceActiveDays,
  markAdviceRead,
  acceptAdvice,
  submitAdviceFeedback,
  type AdviceFeedbackReason,
  type AdviceFeedbackValue,
} from "../insights/advice";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import {
  AdviceFeedback,
  AdvicePlaybookSummary,
} from "../insights/feedback";
import { CalendarSheet } from "../../components/calendar-picker";
import {
  LongPressCard,
  RecordContextMenu,
  type ContextMenuTarget,
} from "../../components/record-context-menu";
import { TodoDayCard, type TodoDayItem } from "../../components/todo-day-card";
import { usePlaza } from "../plaza/service";
import { dayKey } from "../reviews/dates";
import { requireClient } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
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
  echoId?: string;
  adviceId?: string;
};

const STACK_RENDER_BEHIND = 1;
const STACK_RENDER_AHEAD = 3;
const MODAL_RENDER_RADIUS = 1;
const MAX_VISIBLE_DOTS = 5;

export type UnreadAdviceDismissOption = {
  key: string;
  label: string;
  sensitive?: boolean;
  feedback?: AdviceFeedbackValue;
  reason?: AdviceFeedbackReason | null;
  toastText?: string;
};

export const UNREAD_ADVICE_DISMISS_OPTIONS: ReadonlyArray<UnreadAdviceDismissOption> =
  [
    {
      key: "not_now",
      label: "暂不需要（7天内少提醒）",
      feedback: "not_now",
      reason: null,
      toastText: "已收起，7 天内会减少此类提醒",
    },
    {
      key: "not_relevant",
      label: "不太符合当下",
      feedback: "not_helpful",
      reason: "not_relevant",
      toastText: "已记住你的反馈，下次会更贴合当下",
    },
    {
      key: "offensive",
      label: "有点冒犯（暂停14天）",
      sensitive: true,
      feedback: "not_helpful",
      reason: "offensive",
      toastText: "已暂停此类建议 14 天，抱歉打扰了",
    },
    {
      key: "read_only",
      label: "仅标记已读",
    },
  ];

/** 今天和明天到期的待办，按北京时间的日历日期筛选。 */
function useDueTodos() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["due-todos", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const now = Date.now();
      const today = beijingDateKey(new Date(now).toISOString());
      const tomorrow = beijingDateKey(
        new Date(now + 86_400_000).toISOString(),
      );
      const { data, error } = await requireClient()
        .from("personal_items")
        .select("id,content,due_at")
        .eq("owner_id", user!)
        .eq("kind", "todo")
        .is("completed_at", null)
        .not("due_at", "is", null)
        .lte("due_at", tomorrow)
        .gte("due_at", today)
        .order("due_at", { ascending: true })
        .limit(30);
      if (error) throw Error("到期待办读取失败，请重试。");
      return (data ?? []) as {
        id: string;
        content: string;
        due_at: string;
      }[];
    },
  });
}

export function PersonalHub() {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useApp();
  const { latestEcho, markEchoesRead } = usePlaza({
    includePosts: false,
  });

  const welcomeKey = `zhijian-welcome-suggestion-${user ?? "anonymous"}`;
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
  const [activeIndex, setActiveIndex] = useState(0);
  const [detailId, setDetailId] = useState<string>();
  const [dismissPickerForId, setDismissPickerForId] = useState<string | null>(
    null,
  );
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [modalError, setModalError] = useState("");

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

  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchDraft, setSearchDraft] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchDraft.trim());
    }, 240);
    return () => window.clearTimeout(timer);
  }, [searchDraft]);

  const showToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((cur) => (cur === msg ? "" : cur));
    }, 3000);
  };

  const [params, setParams] = useSearchParams();
  const selected = params.get("filter");
  const filter =
    selected === "memo" || selected === "advice" ? selected : "todo";
  const [selectedDate, setSelectedDate] = useState<string | undefined>(
    undefined,
  );
  const today = dayKey(new Date());
  const [calMonth, setCalMonth] = useState(() => today.slice(0, 7));
  const [calOpen, setCalOpen] = useState(false);
  const [contextMenu, setContextMenu] = useState<ContextMenuTarget | null>(
    null,
  );

  const query = usePersonalItems(filter === "advice" ? "todo" : filter, {
    completed: "all",
    selectedDate: filter === "advice" ? undefined : selectedDate,
    searchQuery: filter === "advice" ? "" : debouncedSearch,
    enabled: filter !== "advice",
  });
  const personalActiveDays = usePersonalActiveDays(
    filter === "memo" ? "memo" : "todo",
    calMonth,
    filter !== "advice" && calOpen,
  );
  const dueTodos = useDueTodos();
  const unread = useAdvice("unread");
  const advice = useAdvice("accepted", filter === "advice", selectedDate);
  const adviceActiveDays = useAdviceActiveDays(calMonth, filter === "advice" && calOpen);
  const spaces = useSpaces();
  const spaceName = (rid: string) =>
    (spaces.spaces ?? []).find((s) => s.id === rid)?.name ?? "关系空间";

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
    const active = sessionGuard(user);
    if (!(await confirm("删除后无法恢复。", title))) return;
    if (!active()) return;
    setError("");
    void query.remove(id).catch(() => {
      setError("删除失败，请重试。");
    });
  };

  // 聚合多来源 Mango 通知：待办截止提醒 + 回声海匿名回音 + 关系空间新建议 + 欢迎卡
  const stackNotices: StackNotice[] = [];
  for (const d of (dueTodos.data ?? []).filter(
    (item) => !dismissedIds.has("due-" + item.id),
  )) {
    stackNotices.push({
      id: "due-" + d.id,
      kind: "due",
      tone: "oat",
      source: "个人待办 · 即将截止",
      title: d.content,
      body: `计划于 ${d.due_at} 完成，趁记得顺手勾掉，或者改到更合适的一天。`,
      primaryLabel: "立即完成",
      secondaryLabel: "调整日期",
      todoId: d.id,
    });
  }
  if (latestEcho && !dismissedIds.has("echo:" + latestEcho.id)) {
    stackNotices.push({
      id: "echo:" + latestEcho.id,
      echoId: latestEcho.id,
      kind: "echo",
      tone: "sage",
      source: "来自回声海 · 匿名回音",
      title: "你扔进海里的漂流瓶，收到了一句回音",
      body:
        latestEcho.body ??
        "有一位路过的旅人捡起了你的漂流瓶并留下了温柔回应。",
      primaryLabel: "去看看回音",
      secondaryLabel: "知道了",
    });
  }
  for (const a of (unread.data?.pages.flatMap((page) => page.items) ?? []).filter(
    (x) => !x.is_read && !x.accepted && !dismissedIds.has("advice:" + x.id),
  )) {
    stackNotices.push({
      id: "advice:" + a.id,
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
  // Other sources can insert or remove cards while a dialog is open. Never
  // repurpose an action button under an in-progress tap or keyboard press.
  const detailIndex = stackNotices.findIndex((notice) => notice.id === detailId);
  const detailOpen = detailIndex >= 0;
  const safeIndex = detailOpen ? detailIndex : Math.max(0, Math.min(activeIndex, totalNotices - 1));
  const previousId = stackNotices[safeIndex - 1]?.id;
  const nextId = stackNotices[safeIndex + 1]?.id;

  const { hasNextPage: hasMoreUnread, isFetching: fetchingUnread,
    isError: unreadError, fetchNextPage: fetchUnread } = unread;
  useEffect(() => {
    if (hasMoreUnread && !fetchingUnread && !unreadError && totalNotices - safeIndex <= 3)
      void fetchUnread();
  }, [hasMoreUnread, fetchingUnread, unreadError, totalNotices, safeIndex, fetchUnread]);

  useEffect(() => {
    if (detailId && !detailOpen) {
      setDetailId(undefined);
      setDismissPickerForId(null);
      setModalError("");
    }
  }, [detailId, detailOpen]);

  useEffect(() => {
    if (!detailOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDetailId(undefined);
        setDismissPickerForId(null);
        setModalError("");
      } else if (e.key === "ArrowRight" && nextId) {
        setDetailId(nextId);
        setDismissPickerForId(null);
        setModalError("");
      } else if (e.key === "ArrowLeft" && previousId) {
        setDetailId(previousId);
        setDismissPickerForId(null);
        setModalError("");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detailOpen, previousId, nextId]);

  useEffect(() => {
    if (!calOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCalOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [calOpen]);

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
      if (Math.abs(dx) <= 6 || Math.abs(dx) <= Math.abs(dy)) return;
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
        setDetailId(nextId);
        setDismissPickerForId(null);
        setModalError("");
      } else if ((dx >= 44 || projectedDx >= 115) && safeIndex > 0) {
        setDetailId(previousId);
        setDismissPickerForId(null);
        setModalError("");
      }
    }
  };

  const dismissNotice = (id: string, adviceId?: string, accept = false) => {
    const active = sessionGuard(user);
    setDismissedIds((prev) => new Set(prev).add(id));
    if (adviceId) {
      setError("");
      setModalError("");
      void (accept ? acceptAdvice(user, adviceId) : markAdviceRead(user, adviceId))
        .then(() => {
          if (!active()) return;
          return queryClient.invalidateQueries({
            queryKey: ["relationship-advice", user],
          });
        })
        .catch(() => {
          if (!active()) return;
          setDismissedIds((prev) => {
            const next = new Set(prev);
            next.delete(id);
            return next;
          });
          setDetailId((current) => current === id ? undefined : current);
          setError(accept ? "收入建议失败，请重试。" : "标记已读失败，请重试。");
        });
    }
  };

  const dismissAdviceWithOption = async (
    notice: StackNotice,
    option: UnreadAdviceDismissOption,
  ) => {
    if (!notice.adviceId || feedbackBusy) return;
    const adviceId = notice.adviceId;
    const active = sessionGuard(user);
    setError("");
    setModalError("");
    setFeedbackBusy(true);
    try {
      if (option.feedback) {
        await submitAdviceFeedback(
          user,
          adviceId,
          option.feedback,
          option.reason ?? null,
        );
        if (!active()) return;
      }
      await markAdviceRead(user, adviceId);
      if (!active()) return;
      setDismissPickerForId(null);
      setDismissedIds((prev) => new Set(prev).add(notice.id));
      if (option.toastText) showToast(option.toastText);
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["relationship-advice", user],
        }),
        queryClient.invalidateQueries({
          queryKey: ["advice-feedback", user],
        }),
        queryClient.invalidateQueries({
          queryKey: ["advice-playbook", user],
        }),
      ]);
    } catch {
      if (active()) {
        setModalError("反馈保存失败，请重试。");
      }
    } finally {
      if (active()) setFeedbackBusy(false);
    }
  };

  const handlePrimaryNotice = (notice: StackNotice) => {
    setError("");
    setModalError("");
    setDismissPickerForId(null);
    if (notice.kind === "due" && notice.todoId) {
      const todoId = notice.todoId;
      setDetailId(undefined);
      void query.toggleCompleted(todoId, null).catch(() => {
        setError("待办完成失败，请稍后重试。");
      });
    } else if (notice.kind === "advice" && notice.adviceId) {
      dismissNotice(notice.id, notice.adviceId, true);
    } else if (notice.kind === "echo") {
      setDetailId(undefined);
      navigate("/plaza/sea?tab=thrown");
    } else if (notice.kind === "welcome") {
      hideWelcome();
      void query
        .save(
          {
            kind: "todo",
            content: "欢迎来到 Mango 的知间APP，希望你在这里收获温暖和成长。",
            due_at: null,
          },
          crypto.randomUUID(),
        )
        .catch(() => {
          setError("加入待办失败，请稍后重试。");
        });
    }
  };

  const handleSecondaryNotice = (notice: StackNotice) => {
    if (notice.kind === "due" && notice.todoId) {
      setDetailId(undefined);
      navigate("/memo/edit/" + notice.todoId);
      return;
    }
    if (notice.kind === "echo" && notice.echoId) {
      setDetailId(undefined);
      void markEchoesRead([notice.echoId])
        .then(() => dismissNotice(notice.id))
        .catch(() => setError("回音已读状态同步失败，请重试。"));
      return;
    }
    if (notice.kind === "advice" && notice.adviceId) {
      setModalError("");
      setDismissPickerForId(notice.id);
      return;
    }
    if (notice.kind === "welcome") hideWelcome();
    else dismissNotice(notice.id, notice.adviceId);
  };

  const visibleAdvice = advice.data?.pages.flatMap(({ items }) => {
    const pageIds = items.map((item) => item.id);
    return items.map((item) => ({ ...item, pageIds }));
  }) ?? [];

  const activeCalendarDays =
    filter === "advice" ? adviceActiveDays.data : personalActiveDays.data;
  const loadingCalendarDays =
    filter === "advice" ? adviceActiveDays.isLoading : personalActiveDays.isLoading;

  const todoDayGroups = (() => {
    if (filter !== "todo") return [];
    const map = new Map<string, typeof query.items>();
    for (const item of query.items) {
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
    const groupRank = (dayStr: string, items: typeof query.items) => {
      if (dayStr === "__undated__") return 3;
      const ms = dayToMs(dayStr);
      const hasOpen = items.some((it) => !it.completed_at);
      if (ms < todayMs && hasOpen) return 0; // 逾期未完成最优先提醒
      if (ms === todayMs) return 1; // 今天
      if (ms > todayMs) return 2; // 即将到来按时间先后
      return 4; // 历史已完成日期
    };
    return [...map.entries()]
      .sort(([a, itemsA], [b, itemsB]) => {
        const rankA = groupRank(a, itemsA);
        const rankB = groupRank(b, itemsB);
        if (rankA !== rankB) return rankA - rankB;
        if (rankA === 2) return a.localeCompare(b);
        return b.localeCompare(a);
      })
      .map(([key, items]) => ({
        key,
        label: key === "__undated__" ? "随时可做" : formatShortDate(key),
        items,
      }));
  })();

  const handleToggleTodo = (id: string) => {
    const target = query.items.find((it) => it.id === id);
    if (!target) return;
    setContextMenu(null);
    setError("");
    void query
      .toggleCompleted(target.id, target.completed_at)
      .then((res) => {
        if (res?.spawned) {
          const nextLabel = res.spawned.due_at
            ? formatShortDate(res.spawned.due_at)
            : "下个周期";
          showToast(`已完成，已为你安排好${nextLabel}的重复待办`);
        }
      })
      .catch((e) => {
        setError(e instanceof Error ? e.message : "更新失败，请重试");
      });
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

  const openCalendar = () => {
    setCalMonth((selectedDate ?? today).slice(0, 7));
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
                setDetailId(undefined);
                setDismissPickerForId(null);
                setModalError("");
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
                  onClick={() => {
                    setDetailId(undefined);
                    setDismissPickerForId(null);
                    setModalError("");
                  }}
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

              {currentNotice.kind === "advice" &&
              dismissPickerForId === currentNotice.id ? (
                <div
                  key={currentNotice.id + ":dismiss"}
                  style={{
                    padding: "4px 20px 18px",
                    background: "var(--surface)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 10,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 8,
                    }}
                  >
                    <span
                      style={{
                        fontSize: 12.5,
                        fontWeight: 600,
                        color: "var(--secondary)",
                      }}
                    >
                      不想看这条建议？可以直接告诉 Mango
                    </span>
                    <button
                      type="button"
                      className="text-action"
                      disabled={feedbackBusy}
                      onClick={() => {
                        setModalError("");
                        setDismissPickerForId(null);
                      }}
                    >
                      返回
                    </button>
                  </div>
                  <div
                    role="group"
                    aria-label="暂不需要建议的原因"
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 8,
                    }}
                  >
                    {UNREAD_ADVICE_DISMISS_OPTIONS.map((option) => (
                      <button
                        key={option.key}
                        type="button"
                        className="d1-align-chip"
                        disabled={feedbackBusy}
                        style={
                          option.sensitive
                            ? {
                                color: "var(--danger)",
                                borderColor:
                                  "color-mix(in srgb, var(--danger) 30%, var(--art-hairline))",
                              }
                            : undefined
                        }
                        onClick={() =>
                          void dismissAdviceWithOption(currentNotice, option)
                        }
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                  {modalError && (
                    <p
                      role="alert"
                      style={{
                        margin: 0,
                        fontSize: 12.5,
                        color: "var(--danger)",
                      }}
                    >
                      {modalError}
                    </p>
                  )}
                </div>
              ) : (
                <div key={currentNotice.id} className="d1-modal-actions-bar">
                  <Button
                    disabled={feedbackBusy}
                    onClick={() => handlePrimaryNotice(currentNotice)}
                  >
                    {currentNotice.primaryLabel}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={feedbackBusy}
                    onClick={() => handleSecondaryNotice(currentNotice)}
                  >
                    {currentNotice.secondaryLabel}
                  </Button>
                </div>
              )}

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
                      onClick={() => {
                        setDetailId(previousId);
                        setDismissPickerForId(null);
                        setModalError("");
                      }}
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
                      onClick={() => {
                        setDetailId(nextId);
                        setDismissPickerForId(null);
                        setModalError("");
                      }}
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

  const calendarModal = (
    <SheetModal
      open={calOpen}
      onClose={() => setCalOpen(false)}
      variant="center"
      title="选择日期"
      closeLabel="关闭日历"
      className="calendar-modal"
      headerActions={
        <>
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
        </>
      }
    >
      {(filter === "advice"
        ? adviceActiveDays.error
        : personalActiveDays.error) && (
        <p role="alert">
          记录日期读取失败。
          <button
            type="button"
            className="text-action"
            onClick={() =>
              void (filter === "advice"
                ? adviceActiveDays.refetch()
                : personalActiveDays.refetch())
            }
          >
            重试
          </button>
        </p>
      )}
      <CalendarSheet
        month={calMonth}
        selected={selectedDate}
        today={today}
        loading={loadingCalendarDays}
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
    </SheetModal>
  );

  return (
    <div className="personal-hub">
      <h1>个人备忘</h1>

      {dueTodos.error && (
        <p role="alert">
          {dueTodos.error.message}
          <button
            type="button"
            className="text-action"
            onClick={() => void dueTodos.refetch()}
          >
            重试
          </button>
        </p>
      )}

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
                          setDetailId(notice.id);
                        }
                      : undefined
                  }
                  onKeyDown={
                    isActive
                      ? (e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            noticeBackdropDownRef.current = false;
                            setDetailId(notice.id);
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
          {filter !== "advice" && (
            <button
              type="button"
              className={`d1-icon-circle${searchOpen || debouncedSearch ? " is-active" : ""}`}
              aria-label="搜索个人记录"
              title="搜索记录"
              aria-expanded={searchOpen}
              onClick={() => {
                setSearchOpen((open) => {
                  if (open && searchDraft) {
                    setSearchDraft("");
                    setDebouncedSearch("");
                  }
                  return !open;
                });
              }}
            >
              <Icon name="search" size={18} weight="regular" />
            </button>
          )}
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

      {searchOpen && filter !== "advice" && (
        <div className="d1-memo-search-bar" role="search">
          <Icon name="search" size={16} />
          <input
            type="search"
            value={searchDraft}
            autoFocus
            aria-label="按关键词搜索个人记录"
            placeholder={
              filter === "memo" ? "搜索随记关键词…" : "搜索待办关键词…"
            }
            onChange={(e) => setSearchDraft(e.target.value)}
          />
          {searchDraft && (
            <button
              type="button"
              className="d1-memo-search-clear"
              aria-label="清除搜索关键词"
              onClick={() => {
                setSearchDraft("");
                setDebouncedSearch("");
              }}
            >
              <Icon name="close" size={14} />
            </button>
          )}
        </div>
      )}

      {toast && (
        <p className="d1-drift-toast" role="status">
          {toast}
        </p>
      )}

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
      {unread.isError && (
        <p role="alert">未读建议暂时无法读取。
          <button className="text-action" onClick={() => void (unread.isFetchNextPageError
            ? unread.fetchNextPage() : unread.refetch())}>重试</button>
        </p>
      )}
      {filter === "advice" && advice.isError && !advice.isFetchNextPageError && (
        <p role="alert">空间建议读取失败。
          <button className="text-action" onClick={() => void advice.refetch()}>重试</button>
        </p>
      )}

      {filter === "advice" ? (
        advice.isLoading ? (
          <Loading label="正在读取建议" />
        ) : advice.isError && !visibleAdvice.length ? null : !visibleAdvice.length ? (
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
            <AdvicePlaybookSummary
              relationshipIds={visibleAdvice.map((i) => i.relationship_id)}
              spaceName={spaceName}
            />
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
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "flex-end",
                    marginTop: 10,
                  }}
                >
                  <button
                    type="button"
                    className="d1-align-chip"
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: 4,
                      color: "var(--accent)",
                      borderColor:
                        "color-mix(in srgb, var(--accent) 26%, var(--art-hairline))",
                    }}
                    onClick={() =>
                      navigate(`/spaces/${item.relationship_id}/cards`)
                    }
                  >
                    <span>去空间传达心意</span>
                    <Icon name="next" size={12} />
                  </button>
                </div>
                <AdviceFeedback
                  adviceId={item.id}
                  pageIds={item.pageIds}
                />
              </article>
            ))}
          </div>
        )
      ) : !query.isLoading && !query.error && !query.items.length ? (
        <div className="journal-empty">
          <BrandIllustration name="empty-notes" />
          <h2>
            {debouncedSearch
              ? `没有找到包含「${debouncedSearch}」的${filter === "memo" ? "随记" : "待办"}`
              : selectedDate
                ? `${friendlyDateLabel(selectedDate)}没有${filter === "memo" ? "随记" : "待办"}`
                : "这里还是空的"}
          </h2>
          <p>
            {debouncedSearch
              ? "换一个关键词试试，或清空搜索查看全部。"
              : selectedDate
                ? "可以点日历切换其他带小圆点的日期。"
                : "点右上角「＋」开始记下第一件事。"}
          </p>
        </div>
      ) : (
        !!query.items.length &&
        (filter === "memo" ? (
          <div className="d1-record-list">
            {groupByDate(query.items).map((group) => (
              <section className="date-group-section" key={group.key}>
                <div className="date-group-heading">
                  <span>{group.label}</span>
                </div>
                <div className="d1-record-group-items">
                  {group.items.map((item) => (
                    <LongPressCard
                      key={item.id}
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
                onToggle={(id) => handleToggleTodo(id)}
              />
            ))}
          </div>
        ))
      )}

      {filter === "advice" && advice.hasNextPage && (
        <div className="list-load-more">
          <Button variant="outline" disabled={advice.isFetching}
            onClick={() => void advice.fetchNextPage()}>
            {advice.isFetchingNextPage ? "正在加载…" : advice.isFetchNextPageError
              ? "加载失败，重试" : "加载更多建议"}
          </Button>
        </div>
      )}
      {query.hasNextPage && filter !== "advice" && (
        <div className="list-load-more">
          <Button
            variant="outline"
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
