import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { promoChatHistory } from "../demo/promo-data";
import { StreamingBubble } from "./streaming-bubble";

type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  animateIn?: boolean;
};

type ChatThread = {
  id: string;
  title: string;
  updatedAt: string;
  messages: Message[];
};

type PromptStatusKind = "idle" | "think" | "done" | "stopped";

type AgentTurnPlan = {
  steps: Array<{ label: string; durationMs: number }>;
  streamingLabel: string;
  doneLabel: string;
  reply: string;
};

type ActiveStream = {
  seq: number;
  threadId: string;
  id: string;
  fullReply: string;
  doneLabel: string;
};

type Spring = { x: number; v: number; t: number; k: number; c: number };

const FIELD_MIN_H = 22;
const FIELD_MAX_H = 96;
const STATUS_MAX_H = 30;

const suggestions = [
  "今天有点累，想说说",
  "帮我理一理最近的情绪",
  "有件事，我还没想清楚",
];

const reflectiveReplies = [
  [
    "我刚刚翻了翻你最近的几条记录，发现这周你一直在帮着照顾节奏，很少替自己留喘口气的时间。",
    "",
    "先不用急着整理成完美的表达。就从此刻最让你心头一紧的那件事说起吧，我陪你慢慢理。",
  ].join("\n"),
  [
    "听起来是那种一直绷着的累，而且你其实很在意怎么把话说得不伤人。",
    "",
    "我们可以先只拆一件小事：当时最让你觉得委屈或被误解的那一瞬间，发生了什么？",
  ].join("\n"),
  [
    "我记下了。你之前也提过，情绪上头时先冷静一会儿再回来聊，会比当下硬碰舒服很多。",
    "",
    "等你想好明天想怎么开口，我们可以一起打磨一句最轻巧的开场白。",
  ].join("\n"),
];

const initialThreads: ChatThread[] = [
  {
    id: "thread-housework",
    title: "家务沟通后的心情",
    updatedAt: "今天 21:10",
    messages: promoChatHistory,
  },
  {
    id: "thread-walk",
    title: "周末散步怎么温和提议",
    updatedAt: "昨天 19:40",
    messages: [
      {
        id: "w-1",
        role: "user",
        content: "周末想去公园散步，又怕对方太累不想出门，怎么说比较温和？",
      },
      {
        id: "w-2",
        role: "assistant",
        content:
          "可以先体谅对方这周的疲惫，再给出一个随时可以取消的小提议：\n\n「这周辛苦啦，如果你周日下午有精神，我们去附近公园走 20 分钟买杯热拿铁？想在家躺着也完全没关系。」",
      },
    ],
  },
  {
    id: "thread-city",
    title: "换城市前的顾虑整理",
    updatedAt: "11月5日",
    messages: [
      {
        id: "c-1",
        role: "user",
        content:
          "最近在想换城市工作的事，有点不知道怎么开口聊才不会给对方压力。",
      },
      {
        id: "c-2",
        role: "assistant",
        content:
          "可以先强调「只是在分享想法，不是要立刻做决定」。把你的期待和顾虑一并说出来，对方反而更容易轻松接住。",
      },
    ],
  },
];

function summarizeTitle(content: string) {
  const clean = content.replace(/\s+/g, " ").trim();
  return clean.length > 14 ? clean.slice(0, 14) + "…" : clean || "新的对话";
}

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

/** 模拟线上 Agent 按需调用记忆/工具的真实步骤与回复（普通闲聊不伪造记忆调用）。 */
function planAgentTurn(prompt: string, replyIndex: number): AgentTurnPlan {
  const text = prompt.trim();

  // 1. 简单寒暄 / 短回应：直接回复，不主动查记忆
  if (
    /^(你好|嗨|哈喽|hi|hello|在吗|谢谢|谢啦|好的|好呀|嗯+|晚安|早安|拜拜|ok)[！!。.~～\s]*$/i.test(
      text,
    )
  ) {
    return {
      steps: [{ label: "正在思考…", durationMs: 480 }],
      streamingLabel: "正在回复…",
      doneLabel: "回复完成",
      reply:
        "我在呀。今天过得怎么样？不用刻意找话题，想到哪儿说到哪儿就好。",
    };
  }

  // 2. 备忘 / 待办 / 行程安排类：查阅近期备忘 + 回忆相关记忆
  if (/备忘|待办|计划|提醒|明天|这周|周末|安排|忘记/.test(text)) {
    return {
      steps: [
        { label: "正在思考…", durationMs: 440 },
        { label: "正在查阅近期备忘…", durationMs: 820 },
        { label: "正在回忆相关记忆…", durationMs: 760 },
      ],
      streamingLabel: "已参考 2 条记忆 · 正在回复…",
      doneLabel: "回复完成 · 查阅近期备忘、2 条记忆",
      reply: [
        "我顺手看了看你最近的待办，这周确实排得挺满，而且你还一直想把周三晚上空出来休息。",
        "",
        "不如只挑一件最想先完成的小事放进明天，其余的往后挪一天，先别把自己塞得太满。",
      ].join("\n"),
    };
  }

  // 3. 关系沟通 / 共同约定类：回忆相关记忆 + 查阅小约定
  if (
    /约定|商量|决定|一起|搬家|做饭|看展|阿白|对方|开口|怎么说|聊聊|吵架|家务/.test(
      text,
    )
  ) {
    return {
      steps: [
        { label: "正在思考…", durationMs: 440 },
        { label: "正在回忆相关记忆…", durationMs: 820 },
        { label: "正在查阅小约定…", durationMs: 760 },
      ],
      streamingLabel: "已参考 2 条记忆 · 正在回复…",
      doneLabel: "回复完成 · 查阅共同约定、2 条记忆",
      reply: [
        "结合你们之前的沟通节奏，先说明「我只是想把感受告诉你，不是在责怪你」，通常更容易让对方放松下来。",
        "",
        "如果你愿意，我们可以把这句开场白改得更贴近你平时说话的语气，再挑一个彼此都轻松的时间说。",
      ].join("\n"),
    };
  }

  // 4. 疲惫倾诉类：仅查阅情绪记录，轻盈回应
  if (/累|疲惫|消耗|压力|难受|委屈/.test(text)) {
    return {
      steps: [
        { label: "正在思考…", durationMs: 440 },
        { label: "正在查阅情绪记录…", durationMs: 840 },
      ],
      streamingLabel: "已查阅情绪记录 · 正在回复…",
      doneLabel: "回复完成 · 查阅情绪记录",
      reply: [
        "我在。先不用急着把一切都说清楚，想到哪儿说到哪儿就好。",
        "",
        "如果愿意，可以从今天最消耗你的那件小事开始——我不急着给建议，先陪你把它讲完。",
      ].join("\n"),
    };
  }

  // 5. 默认反思 / 情绪梳理：回忆相关记忆 + 查阅情绪记录
  return {
    steps: [
      { label: "正在思考…", durationMs: 440 },
      { label: "正在回忆相关记忆…", durationMs: 820 },
      { label: "正在查阅情绪记录…", durationMs: 780 },
    ],
    streamingLabel: "已参考 2 条记忆 · 正在回复…",
    doneLabel: "回复完成 · 查阅情绪记录、2 条记忆",
    reply: reflectiveReplies[replyIndex % reflectiveReplies.length],
  };
}

export function Assistant() {
  const { id = "" } = useParams();
  const [threads, setThreads] = useState<ChatThread[]>(initialThreads);
  const [activeId, setActiveId] = useState<string>(initialThreads[0].id);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [promptStatus, setPromptStatus] = useState<{
    kind: PromptStatusKind;
    text: string;
  }>({ kind: "idle", text: "" });
  const [activeStream, setActiveStream] = useState<ActiveStream | null>(null);

  const historyRef = useRef<HTMLElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const statusElRef = useRef<HTMLDivElement>(null);
  const arrowElRef = useRef<HTMLSpanElement>(null);
  const stopElRef = useRef<HTMLSpanElement>(null);

  const runSeqRef = useRef(0);
  const timersRef = useRef<number[]>([]);
  const doneCloseTimerRef = useRef<number | null>(null);
  const activeStreamRef = useRef<ActiveStream | null>(null);
  const revealedTextRef = useRef("");

  // 贴底滚动锚定：状态栏弹簧展开 / 输入框增高 / 气泡逐行生长时，同一帧锁底不遮挡消息
  const stickToBottomRef = useRef(true);
  const pinningUntilRef = useRef(0);

  // Motion Studies Prompt Box springs:
  // H = textarea height, SH = status bar open (0..1), M = Send(0) <-> Stop(1)
  const springsRef = useRef<{ H: Spring; SH: Spring; M: Spring }>({
    H: { x: FIELD_MIN_H, v: 0, t: FIELD_MIN_H, k: 420, c: 34 },
    SH: { x: 0, v: 0, t: 0, k: 380, c: 30 },
    M: { x: 0, v: 0, t: 0, k: 520, c: 30 },
  });
  const rafRef = useRef<number>(0);
  const lastFrameRef = useRef<number>(0);

  const activeThread = threads.find((t) => t.id === activeId) ?? null;
  const messages = activeThread?.messages ?? [];
  const visibleStream =
    activeStream && activeStream.threadId === activeId ? activeStream : null;

  const pinBottom = useCallback(() => {
    const list = historyRef.current;
    if (!list || !stickToBottomRef.current) return;
    const targetTop = Math.max(0, list.scrollHeight - list.clientHeight);
    if (Math.abs(list.scrollTop - targetTop) > 0.5) {
      pinningUntilRef.current = performance.now() + 100;
      list.scrollTop = targetTop;
    }
  }, []);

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
    // 同一渲染帧内同步锁底：状态栏向上展开多少像素，消息列表就平滑跟滚多少像素，杜绝截断
    pinBottom();
  }, [pinBottom]);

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

  const clearRunTimers = useCallback(() => {
    timersRef.current.forEach((t) => window.clearTimeout(t));
    timersRef.current = [];
  }, []);

  const clearDoneCloseTimer = useCallback(() => {
    if (doneCloseTimerRef.current !== null) {
      window.clearTimeout(doneCloseTimerRef.current);
      doneCloseTimerRef.current = null;
    }
  }, []);

  const scheduleRunTimer = useCallback((ms: number, fn: () => void) => {
    const handle = window.setTimeout(() => {
      timersRef.current = timersRef.current.filter((id) => id !== handle);
      fn();
    }, ms);
    timersRef.current.push(handle);
    return handle;
  }, []);

  useEffect(() => {
    paintSprings();
    return () => {
      clearRunTimers();
      clearDoneCloseTimer();
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [paintSprings, clearRunTimers, clearDoneCloseTimer]);

  // 监听滚动容器手动滚动 & 容器尺寸变化（键盘弹出、状态栏展开、多行输入）
  useEffect(() => {
    const list = historyRef.current;
    if (!list) return;

    const onScroll = () => {
      const distance = list.scrollHeight - list.scrollTop - list.clientHeight;
      if (distance <= 24) {
        stickToBottomRef.current = true;
      } else if (
        performance.now() > pinningUntilRef.current &&
        distance > 48
      ) {
        stickToBottomRef.current = false;
      }
    };

    list.addEventListener("scroll", onScroll, { passive: true });

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => {
        pinBottom();
      });
      observer.observe(list);
    }

    return () => {
      list.removeEventListener("scroll", onScroll);
      observer?.disconnect();
    };
  }, [pinBottom]);

  useLayoutEffect(() => {
    pinBottom();
  }, [messages.length, visibleStream?.id, activeId, pinBottom]);

  useEffect(() => {
    if (!historyOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setHistoryOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [historyOpen]);

  const scheduleStatusClose = useCallback(
    (delayMs: number) => {
      clearDoneCloseTimer();
      doneCloseTimerRef.current = window.setTimeout(() => {
        doneCloseTimerRef.current = null;
        springsRef.current.SH.t = 0;
        wakeSprings();
      }, delayMs);
    },
    [clearDoneCloseTimer, wakeSprings],
  );

  const handleStreamComplete = useCallback(
    (completed: ActiveStream) => {
      if (completed.seq !== runSeqRef.current) return;
      setThreads((prev) =>
        prev.map((t) =>
          t.id === completed.threadId
            ? {
                ...t,
                updatedAt: "刚刚",
                messages: [
                  ...t.messages,
                  {
                    id: completed.id,
                    role: "assistant",
                    content: completed.fullReply,
                  },
                ],
              }
            : t,
        ),
      );
      activeStreamRef.current = null;
      revealedTextRef.current = "";
      setActiveStream(null);
      setBusy(false);
      setPromptStatus({ kind: "done", text: completed.doneLabel });
      springsRef.current.M.t = 0;
      wakeSprings();
      scheduleStatusClose(2000);
    },
    [scheduleStatusClose, wakeSprings],
  );

  const commitPartialAndStop = useCallback(() => {
    runSeqRef.current += 1;
    clearRunTimers();
    const stream = activeStreamRef.current;
    const trimmedPartial = revealedTextRef.current.trimEnd();
    if (stream && trimmedPartial.length > 0) {
      const committed: Message = {
        id: stream.id,
        role: "assistant",
        content: trimmedPartial,
      };
      setThreads((prev) =>
        prev.map((t) =>
          t.id === stream.threadId
            ? {
                ...t,
                updatedAt: "刚刚",
                messages: [...t.messages, committed],
              }
            : t,
        ),
      );
    }
    activeStreamRef.current = null;
    revealedTextRef.current = "";
    setActiveStream(null);
    setBusy(false);
    setPromptStatus({ kind: "stopped", text: "已停止生成" });
    springsRef.current.M.t = 0;
    springsRef.current.SH.t = 1;
    wakeSprings();
    scheduleStatusClose(1500);
  }, [clearRunTimers, wakeSprings, scheduleStatusClose]);

  const send = useCallback(
    (value: string) => {
      const content = value.trim();
      if (!content || busy) return;

      clearRunTimers();
      clearDoneCloseTimer();
      const seq = ++runSeqRef.current;

      // 发消息后立刻锁定贴底，确保新消息在状态栏展开全程始终完整可见
      stickToBottomRef.current = true;

      const userMsg: Message = {
        id: crypto.randomUUID(),
        role: "user",
        content,
        animateIn: true,
      };

      let targetId = activeId;
      let existingAssistantCount = 0;
      if (!activeThread) {
        targetId = crypto.randomUUID();
        const created: ChatThread = {
          id: targetId,
          title: summarizeTitle(content),
          updatedAt: "刚刚",
          messages: [userMsg],
        };
        setThreads((prev) => [created, ...prev]);
        setActiveId(targetId);
      } else {
        existingAssistantCount = activeThread.messages.filter(
          (m) => m.role === "assistant",
        ).length;
        setThreads((prev) =>
          prev.map((t) =>
            t.id === targetId
              ? {
                  ...t,
                  title:
                    t.messages.length === 0 ? summarizeTitle(content) : t.title,
                  updatedAt: "刚刚",
                  messages: [...t.messages, userMsg],
                }
              : t,
          ),
        );
      }

      setText("");
      requestAnimationFrame(() => {
        if (textareaRef.current) {
          textareaRef.current.value = "";
        }
        measureFieldHeight();
      });

      const plan = planAgentTurn(content, existingAssistantCount);
      setBusy(true);
      activeStreamRef.current = null;
      revealedTextRef.current = "";
      setActiveStream(null);
      setPromptStatus({ kind: "think", text: plan.steps[0].label });
      springsRef.current.M.t = 1;
      springsRef.current.SH.t = 1;
      wakeSprings();

      const replyTargetId = targetId;
      const assistantId = crypto.randomUUID();

      // 1. 依次推进 Agent 过程状态（思考 → 查记忆 / 查记录 → 开始流式回复）
      let elapsed = 0;
      plan.steps.forEach((step, idx) => {
        if (idx > 0) {
          scheduleRunTimer(elapsed, () => {
            if (seq !== runSeqRef.current) return;
            setPromptStatus({ kind: "think", text: step.label });
          });
        }
        elapsed += step.durationMs;
      });

      // 2. 启动弹簧生长 + 柔焦聚焦流式气泡
      scheduleRunTimer(elapsed, () => {
        if (seq !== runSeqRef.current) return;
        setPromptStatus({ kind: "think", text: plan.streamingLabel });
        const nextStream: ActiveStream = {
          seq,
          threadId: replyTargetId,
          id: assistantId,
          fullReply: plan.reply,
          doneLabel: plan.doneLabel,
        };
        activeStreamRef.current = nextStream;
        revealedTextRef.current = "";
        setActiveStream(nextStream);
      });
    },
    [
      activeId,
      activeThread,
      busy,
      clearDoneCloseTimer,
      clearRunTimers,
      measureFieldHeight,
      scheduleRunTimer,
      wakeSprings,
    ],
  );

  const resetActiveRun = useCallback(() => {
    runSeqRef.current += 1;
    clearRunTimers();
    clearDoneCloseTimer();
    activeStreamRef.current = null;
    revealedTextRef.current = "";
    setActiveStream(null);
    setBusy(false);
    setPromptStatus({ kind: "idle", text: "" });
    springsRef.current.M.t = 0;
    springsRef.current.SH.t = 0;
    wakeSprings();
  }, [clearDoneCloseTimer, clearRunTimers, wakeSprings]);

  const startNewChat = () => {
    resetActiveRun();
    stickToBottomRef.current = true;
    setText("");
    setActiveId("");
    setHistoryOpen(false);
    requestAnimationFrame(measureFieldHeight);
  };

  const selectThread = (threadId: string) => {
    resetActiveRun();
    stickToBottomRef.current = true;
    setActiveId(threadId);
    setHistoryOpen(false);
  };

  const handleProgressText = useCallback((revealed: string) => {
    revealedTextRef.current = revealed;
  }, []);

  const empty = !messages.length && !visibleStream && !busy;
  const ready = busy || text.trim().length > 0;

  return (
    <div className="assistant-page chat-stream-page d1-assistant-page">
      <header className="d1-chat-header">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> 返回
        </Link>
        <div className="d1-chat-header-actions">
          <button
            type="button"
            className="d1-icon-circle is-compact"
            aria-label="历史对话"
            title="历史对话"
            aria-haspopup="dialog"
            aria-expanded={historyOpen}
            onClick={() => setHistoryOpen(true)}
          >
            <svg
              width="17"
              height="17"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.9"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
              <path d="M3 3v5h5" />
              <path d="M12 7.5V12l3 1.8" />
            </svg>
          </button>
          <button
            type="button"
            className="d1-icon-circle is-compact"
            aria-label="新建对话"
            title="新建对话"
            onClick={startNewChat}
          >
            <svg
              width="17"
              height="17"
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
          </button>
        </div>
      </header>

      <section
        ref={historyRef}
        className={`chat-history d1-chat-history${empty ? " has-empty" : ""}`}
        aria-label="私人对话"
        aria-busy={busy}
      >
        {empty && (
          <div className="chat-empty d1-chat-empty">
            <BrandIllustration name="private-writing" />
            <h2>想从哪里说起？</h2>
            <div className="chat-suggests">
              {suggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => send(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message) => (
          <article
            key={message.id}
            className={`chat-message chat-${message.role}${
              message.animateIn ? " d1-msg-enter" : ""
            }`}
          >
            <div className="chat-bubble">
              <p style={{ whiteSpace: "pre-wrap" }}>{message.content}</p>
            </div>
          </article>
        ))}
        {visibleStream && (
          <StreamingBubble
            key={visibleStream.id}
            reply={visibleStream.fullReply}
            containerRef={historyRef}
            onProgressText={handleProgressText}
            onFrameGrow={pinBottom}
            onComplete={() => handleStreamComplete(visibleStream)}
          />
        )}
      </section>

      <form
        className="d1-prompt-box"
        onSubmit={(event) => {
          event.preventDefault();
          if (busy) commitPartialAndStop();
          else send(text);
        }}
      >
        <div
          ref={statusElRef}
          className={`d1-pb-status${
            promptStatus.kind !== "idle" ? ` is-${promptStatus.kind}` : ""
          }`}
          role="status"
          aria-live="polite"
        >
          <span className="d1-pb-mark" aria-hidden="true" />
          <span className="d1-pb-label">{promptStatus.text}</span>
        </div>
        <div className="d1-pb-row">
          <textarea
            ref={textareaRef}
            className="d1-pb-field"
            rows={1}
            aria-label="给私人助手的话"
            placeholder="想聊点什么……"
            enterKeyHint="send"
            maxLength={2000}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              measureFieldHeight();
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                if (!busy) send(text);
              }
            }}
          />
          <button
            type="button"
            className={`d1-pb-send${ready ? " is-ready" : ""}${
              busy ? " is-busy" : ""
            }`}
            aria-label={busy ? "停止生成" : "发送"}
            disabled={!ready}
            onClick={() => {
              if (busy) commitPartialAndStop();
              else send(text);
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

      {historyOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onClick={(e) => {
              if (e.target === e.currentTarget) setHistoryOpen(false);
            }}
          >
            <div
              className="calendar-modal d1-history-modal"
              role="dialog"
              aria-modal="true"
              aria-label="历史对话"
            >
              <header className="calendar-modal-head">
                <h3>历史对话</h3>
                <div className="calendar-modal-actions">
                  <button
                    type="button"
                    className="text-action"
                    onClick={startNewChat}
                  >
                    + 新建
                  </button>
                  <button
                    type="button"
                    className="calendar-modal-close"
                    aria-label="关闭历史对话"
                    onClick={() => setHistoryOpen(false)}
                  >
                    ×
                  </button>
                </div>
              </header>
              <div className="d1-history-list">
                {threads.map((thread) => {
                  const last =
                    thread.messages[thread.messages.length - 1]?.content ?? "";
                  const isCurrent = thread.id === activeId;
                  return (
                    <button
                      key={thread.id}
                      type="button"
                      className={`d1-history-item${isCurrent ? " is-current" : ""}`}
                      onClick={() => selectThread(thread.id)}
                    >
                      <div className="d1-history-item-top">
                        <strong>{thread.title}</strong>
                        <time>{thread.updatedAt}</time>
                      </div>
                      <p>{last.replace(/\s+/g, " ")}</p>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
