import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Icon } from "../../../components/ui/icons";
import { beijingDateKey, friendlyDateLabel } from "../../../lib/date-groups";
import type { ChatStatus } from "./use-chat-stream";
import type { ChatInsight } from "../../../lib/agent-client";
import { MessageBubble } from "./message-bubble";
import { StreamingIndicator } from "./streaming-indicator";
import { Markdown } from "./markdown";

export type HistoryMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  insight?: ChatInsight;
};

/**
 * 消息列表：同角色相邻消息紧凑、角色切换拉开。
 *
 * 滚动策略：
 * - `.chat-history` 自己是滚动容器，输入条在它下方、参与布局，不再遮住消息；
 * - 只在贴近底部时自动跟随；用户上滑后暂停，并提供“回到最新”；
 * - 用 ResizeObserver 跟随内容/容器高度变化，避免每个 token 都强制同步布局。
 */
export function MessageList({
  messages,
  status,
  statusText,
  consultedSteps,
  pendingText,
  streamText,
  notice,
  empty,
  conversationId,
  relationshipId,
  insightsByMessageId,
  hasOlder,
  loadingOlder,
  onLoadOlder,
}: {
  messages: HistoryMessage[];
  status: ChatStatus;
  statusText?: string;
  consultedSteps?: string[];
  pendingText: string;
  streamText: string;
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
  const followFrameRef = useRef(0);
  const settledRef = useRef(false);
  const prependAnchorRef = useRef<number | null>(null);
  const [showJump, setShowJump] = useState(false);

  const follow = useCallback((smooth: boolean) => {
    // 合并同一帧内的多次请求；不要取消已排队的帧，否则内容持续增长时
    // ResizeObserver 每次触发都会把它推迟到下一帧，滚动永远不执行。
    if (followFrameRef.current) return;
    followFrameRef.current = requestAnimationFrame(() => {
      followFrameRef.current = 0;
      const list = listRef.current;
      if (!list) return;
      const reduce = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
      ).matches;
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
      const near = distance < 80;
      atBottomRef.current = near;
      setShowJump(!near);
    };
    list.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => list.removeEventListener("scroll", onScroll);
  }, []);

  // 切换会话或首次载入历史后直接落底；之后只在用户停留底部时跟随。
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

  // 向前加载更早消息后保持当前可视位置不跳动。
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
      if (atBottomRef.current) follow(false);
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, [follow]);

  // 滚动容器高度是固定的，内容增长不会触发它自己的 ResizeObserver；
  // 所以流式文本/错误提示变化时，只要还在底部就继续跟随。
  useEffect(() => {
    if (atBottomRef.current) follow(false);
  }, [streamText, status, follow]);

  // 自己发消息时，无论之前是否上滑，都回到最新。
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
  const showLive =
    status === "submitted" ||
    status === "streaming" ||
    ((status === "error" || status === "stopped") && !!streamText);
  const liveThoughtLabel = statusText
    ? statusText
    : consultedSteps && consultedSteps.length > 0
      ? `已查阅 ${consultedSteps.join("、")}`
      : "";
  const hasEmpty = !messages.length && !!empty;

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
        className={`chat-history${hasEmpty ? " has-empty" : ""}`}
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
                    ? (insightsByMessageId?.[message.id] ?? message.insight)
                    : undefined
                }
                relationshipId={relationshipId}
              />
            </Fragment>
          );
        })}
        {showPendingUser && (
          <MessageBubble role="user" content={pendingText} pending />
        )}
        {showLive && (
          <article
            className={`chat-message chat-assistant is-live${
              liveThoughtLabel ? " has-thought" : ""
            }${status === "streaming" && streamText ? " is-streaming" : ""}`}
          >
            {liveThoughtLabel && (
              <div
                className="chat-thought is-live"
                role="status"
                aria-live="polite"
              >
                <span
                  className={`chat-thought-dot${statusText ? " is-pulsing" : ""}`}
                  aria-hidden="true"
                />
                <span className="chat-thought-label">{liveThoughtLabel}</span>
              </div>
            )}
            <div className="chat-bubble">
              {streamText ? (
                <Markdown text={streamText} streaming />
              ) : status === "submitted" || status === "streaming" ? (
                <StreamingIndicator />
              ) : null}
            </div>
          </article>
        )}
        {notice}
        {showJump && (
          <button
            type="button"
            className="chat-jump"
            onClick={() => follow(true)}
          >
            <Icon name="next" size={16} /> 回到最新
          </button>
        )}
      </section>
    </>
  );
}
