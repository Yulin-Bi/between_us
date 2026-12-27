import {
  Fragment,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type ReactNode,
  type Ref,
} from "react";
import { Icon } from "../../../components/ui/icons";
import { beijingDateKey, friendlyDateLabel } from "../../../lib/date-groups";
import type { ChatStatus } from "./use-chat-stream";
import type { ChatInsight } from "../../../lib/agent-client";
import { MessageBubble } from "./message-bubble";
import { LiveStreamingBubble } from "./live-streaming-bubble";

export type HistoryMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  insight?: ChatInsight;
};

export type MessageListHandle = {
  pinBottom: () => void;
};

/**
 * 消息列表（与 demo1 统一的流式动效体验 + 真实后端历史分页、日期分隔、Markdown、草稿卡与思考溯源）：
 * - 生成过程中由底部 Prompt Box 状态栏展示思考/查记忆步骤；
 * - 首个 SSE token 到达后以 LiveStreamingBubble 弹簧逐词生长；
 * - 贴底锁滚与上滑暂停自动跟随。
 */
export function MessageList({
  handleRef,
  messages,
  status,
  statusText,
  pendingText,
  streamText,
  streamFinalized,
  streamKey,
  onStreamRevealDone,
  notice,
  empty,
  conversationId,
  relationshipId,
  insightsByMessageId,
  hasOlder,
  loadingOlder,
  onLoadOlder,
}: {
  handleRef?: Ref<MessageListHandle>;
  messages: HistoryMessage[];
  status: ChatStatus;
  statusText?: string;
  pendingText: string;
  streamText: string;
  streamFinalized?: boolean;
  streamKey?: string;
  onStreamRevealDone?: () => void;
  notice?: ReactNode;
  empty?: ReactNode;
  conversationId?: string;
  relationshipId?: string;
  insightsByMessageId?: Record<string, ChatInsight>;
  hasOlder?: boolean;
  loadingOlder?: boolean;
  onLoadOlder?: () => void;
}) {
  const listRef = useRef<HTMLElement>(null);
  const atBottomRef = useRef(true);
  const pinningUntilRef = useRef(0);
  const followFrameRef = useRef(0);
  const settledRef = useRef(false);
  const prependAnchorRef = useRef<number | null>(null);
  const [showJump, setShowJump] = useState(false);

  const pinBottomSync = useCallback(() => {
    const list = listRef.current;
    if (!list || !atBottomRef.current) return;
    const targetTop = Math.max(0, list.scrollHeight - list.clientHeight);
    if (Math.abs(list.scrollTop - targetTop) > 0.5) {
      pinningUntilRef.current = performance.now() + 100;
      list.scrollTop = targetTop;
    }
  }, []);

  useImperativeHandle(
    handleRef,
    () => ({
      pinBottom: pinBottomSync,
    }),
    [pinBottomSync],
  );

  const follow = useCallback((smooth: boolean) => {
    if (followFrameRef.current) return;
    followFrameRef.current = requestAnimationFrame(() => {
      followFrameRef.current = 0;
      const list = listRef.current;
      if (!list) return;
      const reduce = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
      ).matches;
      pinningUntilRef.current = performance.now() + 120;
      list.scrollTo({
        top: list.scrollHeight,
        behavior: smooth && !reduce ? "smooth" : "auto",
      });
    });
  }, []);

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const onScroll = () => {
      const distance =
        list.scrollHeight - list.scrollTop - list.clientHeight;
      if (distance <= 32) {
        atBottomRef.current = true;
        setShowJump(false);
      } else if (
        performance.now() > pinningUntilRef.current &&
        distance > 64
      ) {
        atBottomRef.current = false;
        setShowJump(true);
      }
    };
    list.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => list.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    settledRef.current = false;
    atBottomRef.current = true;
    setShowJump(false);
    follow(false);
  }, [conversationId, follow]);

  useEffect(() => {
    if (!messages.length || settledRef.current) return;
    settledRef.current = true;
    atBottomRef.current = true;
    setShowJump(false);
    follow(false);
  }, [messages.length, follow]);

  useEffect(() => {
    const prevHeight = prependAnchorRef.current;
    const list = listRef.current;
    if (prevHeight === null || !list || loadingOlder) return;
    prependAnchorRef.current = null;
    const delta = list.scrollHeight - prevHeight;
    if (delta > 0) list.scrollTop += delta;
  }, [messages.length, loadingOlder]);

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const observer = new ResizeObserver(() => {
      if (atBottomRef.current) pinBottomSync();
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, [pinBottomSync]);

  useEffect(() => {
    if (atBottomRef.current) pinBottomSync();
  }, [streamText, status, pinBottomSync]);

  useEffect(() => {
    if (!pendingText) return;
    atBottomRef.current = true;
    setShowJump(false);
    follow(false);
  }, [pendingText, follow]);

  const showPendingUser =
    (status === "submitted" ||
      status === "streaming" ||
      status === "stopped" ||
      status === "error") &&
    !!pendingText;
  const showLiveStream =
    !!streamText &&
    (status === "streaming" || status === "error" || status === "stopped");
  const hasEmpty = !messages.length && !showPendingUser && !showLiveStream && !!empty;

  return (
    <>
      <p className="sr-only" role="status" aria-live="polite">
        {status === "submitted"
          ? statusText || "Mango 正在思考"
          : status === "streaming"
            ? "Mango 正在回复"
            : status === "error"
              ? "回复中断"
              : status === "stopped"
                ? "已停止生成"
                : ""}
      </p>
      <section
        ref={listRef}
        className={`chat-history d1-chat-history${hasEmpty ? " has-empty" : ""}`}
        aria-label="私人对话"
        aria-busy={status === "submitted" || status === "streaming"}
      >
        {hasEmpty && empty}
        {hasOlder && onLoadOlder && (
          <div className="chat-load-older">
            <button
              type="button"
              disabled={loadingOlder}
              onClick={() => {
                if (listRef.current)
                  prependAnchorRef.current = listRef.current.scrollHeight;
                onLoadOlder();
              }}
            >
              {loadingOlder ? "正在加载更早消息…" : "加载更早消息"}
            </button>
          </div>
        )}
        {messages.map((message, idx) => {
          const dayKey = beijingDateKey(message.created_at);
          const prevDayKey =
            idx > 0 ? beijingDateKey(messages[idx - 1].created_at) : null;
          const showDate = dayKey !== prevDayKey;
          return (
            <Fragment key={message.id}>
              {showDate && (
                <div className="chat-date-divider" role="separator">
                  <span>{friendlyDateLabel(dayKey)}</span>
                </div>
              )}
              <MessageBubble
                messageId={message.id}
                role={message.role}
                content={message.content}
                insight={
                  message.role === "assistant"
                    ? (message.insight ?? insightsByMessageId?.[message.id])
                    : undefined
                }
                relationshipId={relationshipId}
                draftsSuperseded={
                  idx < messages.length - 1 || showPendingUser || showLiveStream
                }
              />
            </Fragment>
          );
        })}
        {showPendingUser && (
          <article className="chat-message chat-user d1-msg-enter">
            <div className="chat-bubble">
              <p style={{ whiteSpace: "pre-wrap" }}>{pendingText}</p>
            </div>
          </article>
        )}
        {showLiveStream && (
          <LiveStreamingBubble
            key={streamKey ?? "live"}
            text={streamText}
            finalized={streamFinalized}
            containerRef={listRef}
            onFrameGrow={pinBottomSync}
            onRevealDone={onStreamRevealDone}
          />
        )}
        {notice}
        {showJump && (
          <button
            type="button"
            className="chat-jump"
            onClick={() => {
              atBottomRef.current = true;
              setShowJump(false);
              follow(true);
            }}
          >
            <Icon name="next" size={16} /> 回到最新
          </button>
        )}
      </section>
    </>
  );
}
