import { useLayoutEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { parseChatInsight } from "../../lib/agent-client";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import { BrandIllustration } from "../../components/brand/assets";
import { PageHeader } from "../../components/page-primitives";
import { useSpaces } from "../spaces/service";
import { compareMessages } from "./message-order";
import {
  useChatStream,
  type ChatFinish,
  type ChatInsight,
} from "./chat/use-chat-stream";
import { MessageList, type HistoryMessage } from "./chat/message-list";
import { ChatComposer } from "./chat/chat-composer";
import { ChatHistorySheet } from "./chat/history-sheet";
import {
  deleteAllChatThreads,
  deleteChatThread,
  listChatThreads,
  type ChatThread,
} from "./chat/threads";
const suggestions = [
  "今天有点累，想说说",
  "帮我理一理最近的情绪",
  "有件事，我还没想清楚",
];
function localId() {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto)
    return crypto.randomUUID();
  return `local-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
function readableError(error: unknown, fallback: string) {
  const raw = error instanceof Error ? error.message : "";
  if (raw.includes("FORBIDDEN")) return "没有权限执行这个操作";
  return raw || fallback;
}
export function Assistant() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const isCompanion = !!space?.is_companion;
  const client = useQueryClient();
  const confirm = useConfirm();
  const [message, setMessage] = useState("");
  const [selectedThreadId, setSelectedThreadId] = useState<
    string | null | undefined
  >(undefined);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deletingAll, setDeletingAll] = useState(false);
  const [insightsByMessageId, setInsightsByMessageId] = useState<
    Record<string, ChatInsight>
  >({});
  // 让整页进入“视口高度”模式：只有消息区滚动，输入条不再悬浮遮挡。
  useLayoutEffect(() => {
    const frame = document.querySelector(".app-frame");
    frame?.classList.add("chat-mode");
    return () => frame?.classList.remove("chat-mode");
  }, []);
  const threadsKey = ["chat-threads", user, id];
  const threadsQuery = useQuery<ChatThread[]>({
    queryKey: threadsKey,
    queryFn: () => listChatThreads(id),
    enabled: !!user,
  });
  const threads = threadsQuery.data ?? [];
  const activeThreadId =
    selectedThreadId === null
      ? undefined
      : (selectedThreadId ?? threads[0]?.thread_id);
  const CHAT_PAGE_SIZE = 30;
  type MessageCursor = Pick<HistoryMessage, "created_at" | "id">;
  type MessagePage = { items: HistoryMessage[]; nextCursor?: MessageCursor };
  const messagesKey = ["chat-messages", user, id, activeThreadId ?? "new"];
  const messagesQuery = useInfiniteQuery<
    MessagePage,
    Error,
    InfiniteData<MessagePage>,
    (string | null | undefined)[],
    MessageCursor | undefined
  >({
    queryKey: messagesKey,
    enabled: !!user && !!activeThreadId,
    initialPageParam: undefined,
    queryFn: async ({ pageParam }) => {
      let req = requireClient()
        .from("agent_messages")
        .select("id,role,content,created_at,metadata")
        .eq("thread_id", activeThreadId!)
        .eq("owner_id", user!)
        .eq("relationship_id", id)
        .order("created_at", { ascending: false })
        .order("id", { ascending: false })
        .limit(CHAT_PAGE_SIZE + 1);
      if (pageParam) {
        const { created_at, id } = pageParam;
        req = req.or(`created_at.lt.${created_at},and(created_at.eq.${created_at},id.lt.${id})`);
      }
      const { data, error } = await req;
      if (error) throw error;
      const parsed = z
        .array(
          z.object({
            id: z.uuid(),
            role: z.enum(["user", "assistant"]),
            content: z.string(),
            created_at: z.string(),
            metadata: z.unknown().optional(),
          }),
        )
        .parse(data)
        .map((row) => ({
          id: row.id,
          role: row.role,
          content: row.content,
          created_at: row.created_at,
          insight:
            row.role === "assistant"
              ? parseChatInsight(row.metadata)
              : undefined,
        }));
      const slice = parsed.slice(0, CHAT_PAGE_SIZE);
      const oldest = slice[slice.length - 1];
      return {
        items: slice,
        nextCursor:
          parsed.length > CHAT_PAGE_SIZE && oldest
            ? { created_at: oldest.created_at, id: oldest.id }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.nextCursor,
  });
  const messages = (() => {
    const pages = messagesQuery.data?.pages ?? [];
    const seen = new Set<string>();
    const merged: HistoryMessage[] = [];
    for (const page of pages) {
      for (const msg of page.items) {
        if (seen.has(msg.id)) continue;
        seen.add(msg.id);
        merged.push(msg);
      }
    }
    return merged.sort(compareMessages);
  })();
  const isLoading = threadsQuery.isLoading || messagesQuery.isLoading;
  const loadFailed =
    (!!threadsQuery.error && !threadsQuery.data) ||
    (!!messagesQuery.error && !messagesQuery.data);
  const onFinish = (result: ChatFinish) => {
    setSelectedThreadId(result.threadId);
    const targetKey = ["chat-messages", user, id, result.threadId];
    const created = new Date().toISOString();
    const assistantId = result.assistantMessageId ?? localId();
    if (result.insight) {
      const captured = result.insight;
      setInsightsByMessageId((prev) => ({ ...prev, [assistantId]: captured }));
    }
    // 先把这一轮写进缓存，再后台刷新；否则 done 到 REST 返回之间，
    // 界面会先清空、再让回复“闪回来”。
    client.setQueryData<InfiniteData<MessagePage>>(targetKey, (previous) => {
      const pages = previous?.pages ?? [{ items: [], nextCursor: undefined }];
      const pageParams = previous?.pageParams ?? [undefined];
      const all = pages.flatMap((p) => p.items);
      const last = all[0];
      if (
        result.assistantMessageId
          ? all.some((m) => m.id === result.assistantMessageId)
          : last?.role === "assistant" && last.content === result.answer
      )
        return previous;
      const appended: HistoryMessage[] = [
        {
          id: assistantId,
          role: "assistant" as const,
          content: result.answer,
          created_at: created,
          insight: result.insight,
        },
        {
          id: result.userMessageId ?? localId(),
          role: "user" as const,
          content: result.message,
          created_at: created,
        },
      ];
      return {
        pageParams,
        pages: [
          { ...pages[0], items: [...appended, ...pages[0].items] },
          ...pages.slice(1),
        ],
      };
    });
    void client.invalidateQueries({ queryKey: targetKey });
    void client.invalidateQueries({ queryKey: threadsKey });
  };
  const stream = useChatStream({
    userId: user,
    relationshipId: id,
    threadId: activeThreadId,
    onFinish,
  });
  const send = (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || stream.busy || loadFailed || !user) return;
    if (stream.send(trimmed)) setMessage("");
  };
  const startNew = () => {
    if (stream.busy) return;
    stream.reset();
    setSelectedThreadId(null);
    setMessage("");
    setHistoryOpen(false);
  };
  const selectThread = (threadId: string) => {
    if (stream.busy) return;
    if (threadId === activeThreadId) return;
    stream.reset();
    setSelectedThreadId(threadId);
    setMessage("");
  };
  const removeThread = async (threadId: string) => {
    if (stream.busy || deletingId || deletingAll) return;
    const ok = await confirm(
      "这段对话和其中所有消息都会被删除，且无法恢复。",
      "删除这段对话？",
    );
    if (!ok) return;
    setDeletingId(threadId);
    setHistoryError("");
    try {
      await deleteChatThread(id, threadId);
      const remaining = threads.filter((item) => item.thread_id !== threadId);
      if (activeThreadId === threadId) {
        stream.reset();
        setMessage("");
        setSelectedThreadId(remaining[0]?.thread_id ?? null);
      }
      client.removeQueries({
        queryKey: ["chat-messages", user, id, threadId],
      });
      await client.invalidateQueries({ queryKey: threadsKey });
    } catch (error) {
      setHistoryError(readableError(error, "删除失败，请稍后重试"));
    } finally {
      setDeletingId(null);
    }
  };
  const removeAll = async () => {
    if (stream.busy || deletingId || deletingAll || !threads.length) return;
    const ok = await confirm(
      "所有会话和消息都会删除，且无法恢复。",
      "删除全部会话？",
    );
    if (!ok) return;
    setDeletingAll(true);
    setHistoryError("");
    try {
      await deleteAllChatThreads(id);
      stream.reset();
      setMessage("");
      setSelectedThreadId(null);
      client.removeQueries({ queryKey: ["chat-messages", user, id] });
      await client.invalidateQueries({ queryKey: threadsKey });
      setHistoryOpen(false);
    } catch (error) {
      setHistoryError(readableError(error, "删除失败，请稍后重试"));
    } finally {
      setDeletingAll(false);
    }
  };
  const restoreInput = () => {
    setMessage(stream.pendingText);
    stream.reset();
    requestAnimationFrame(() => {
      document
        .querySelector<HTMLTextAreaElement>(".chat-composer textarea")
        ?.focus();
    });
  };
  const streamNotice =
    stream.status === "error" ? (
      <div className="chat-notice is-error" role="alert">
        <span>{stream.error || "回复中断了，可以再试一次"}</span>
        <button type="button" className="text-action" onClick={stream.retry}>
          重试
        </button>
        {stream.streamText && (
          <button
            type="button"
            className="text-action"
            onClick={() =>
              void navigator.clipboard?.writeText(stream.streamText)
            }
          >
            复制已收到的内容
          </button>
        )}
      </div>
    ) : stream.status === "stopped" ? (
      <div className="chat-notice" role="status">
        <span>已停止生成。你可以重新生成，或把刚才的话收回输入框。</span>
        <button type="button" className="text-action" onClick={stream.retry}>
          重新生成
        </button>
        <button type="button" className="text-action" onClick={restoreInput}>
          收回输入
        </button>
      </div>
    ) : null;
  const loadNotice = loadFailed ? (
    <div className="chat-notice is-error" role="alert">
      <span>会话读取失败，请稍后重试。</span>
      <button
        type="button"
        className="text-action"
        onClick={() => {
          void threadsQuery.refetch();
          void messagesQuery.refetch();
        }}
      >
        重试
      </button>
    </div>
  ) : null;
  const notice = streamNotice ?? loadNotice;
  const empty = isLoading ? (
    <Loading label="正在恢复私人会话" />
  ) : !loadFailed && !messages.length && stream.status === "idle" ? (
    <div className="chat-empty">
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
  ) : undefined;
  return (
    <div className="assistant-page chat-stream-page">
      <div className="chat-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={16} /> 回到空间
        </Link>
        <div className="chat-actions">
          <button
            type="button"
            className="chat-icon-action"
            aria-label="新建对话"
            title="新建对话"
            disabled={stream.busy || !user}
            onClick={startNew}
          >
            <Icon name="plus" size={20} />
          </button>
          <button
            type="button"
            className="chat-icon-action"
            aria-label={`会话记录${threads.length ? `，共 ${threads.length} 段` : ""}`}
            title="会话记录"
            disabled={stream.busy}
            onClick={() => {
              setHistoryError("");
              setHistoryOpen(true);
            }}
          >
            <Icon name="chat" size={20} />
          </button>
        </div>
      </div>
      <PageHeader
        className="chat-heading"
        kicker={isCompanion ? "MANGO COMPANION" : "PRIVATE ASSISTANT"}
        title={isCompanion ? "和 Mango 聊聊" : "私人助手"}
      />

      <MessageList
        messages={messages}
        status={stream.status}
        statusText={stream.statusText}
        consultedSteps={stream.consultedSteps}
        pendingText={stream.pendingText}
        streamText={stream.streamText}
        notice={notice}
        empty={empty}
        conversationId={activeThreadId ?? "new"}
        relationshipId={id}
        insightsByMessageId={insightsByMessageId}
        hasOlder={messagesQuery.hasNextPage}
        loadingOlder={messagesQuery.isFetchingNextPage}
        onLoadOlder={() => void messagesQuery.fetchNextPage()}
      />

      <ChatComposer
        value={message}
        onChange={setMessage}
        onSend={send}
        onStop={stream.stop}
        busy={stream.busy}
        disabled={isLoading || loadFailed || !user}
      />

      <ChatHistorySheet
        open={historyOpen}
        threads={threads}
        activeThreadId={activeThreadId}
        loading={threadsQuery.isLoading}
        error={
          historyError ||
          (threadsQuery.error && !threadsQuery.data
            ? "会话记录读取失败，请稍后重试"
            : "")
        }
        deletingId={deletingId}
        deletingAll={deletingAll}
        onClose={() => setHistoryOpen(false)}
        onNew={startNew}
        onSelect={selectThread}
        onDelete={(threadId) => void removeThread(threadId)}
        onDeleteAll={() => void removeAll()}
      />
    </div>
  );
}
