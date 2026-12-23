import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import {
  useInfiniteQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { ownedRpc, requireClient } from "../../lib/api";
import { parseChatInsight } from "../../lib/agent-client";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
import { BrandIllustration } from "../../components/brand/assets";
import { Loading } from "../../components/ui/loading";
import { compareMessages } from "./message-order";
import { refreshChatPage, type ChatPage } from "./chat/refresh-page";
import {
  useChatStream,
  type ChatFinish,
  type ChatInsight,
} from "./chat/use-chat-stream";
import {
  MessageList,
  type HistoryMessage,
  type MessageListHandle,
} from "./chat/message-list";
import {
  ChatComposer,
  type PromptStatusKind,
} from "./chat/chat-composer";
import { ChatHistorySheet } from "./chat/history-sheet";
import {
  ModelSettings,
  useModelSelection,
  type Selection,
} from "./chat/model-settings";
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
  const client = useQueryClient();
  const confirm = useConfirm();
  const [message, setMessage] = useState("");
  const [selectedThreadId, setSelectedThreadId] = useState<
    string | null | undefined
  >(undefined);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [selected, setSelected] = useModelSelection(user);
  const [historyError, setHistoryError] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deletingAll, setDeletingAll] = useState(false);
  const [insightsByMessageId, setInsightsByMessageId] = useState<
    Record<string, ChatInsight>
  >({});
  const [streamSessionSeq, setStreamSessionSeq] = useState(0);

  // Prompt Box 完成/停止后的短暂回执状态（与 demo1 一致：done 展示 2s，stopped 展示 1.5s 后平滑收起）
  const [bannerOverride, setBannerOverride] = useState<{
    kind: PromptStatusKind;
    text: string;
    open: boolean;
  }>({ kind: "idle", text: "", open: false });
  const bannerTimerRef = useRef<number | null>(null);
  const listHandleRef = useRef<MessageListHandle>(null);

  const clearBannerTimer = useCallback(() => {
    if (bannerTimerRef.current !== null) {
      window.clearTimeout(bannerTimerRef.current);
      bannerTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearBannerTimer, [clearBannerTimer]);

  const flashBanner = useCallback(
    (kind: PromptStatusKind, text: string, durationMs: number) => {
      clearBannerTimer();
      setBannerOverride({ kind, text, open: true });
      bannerTimerRef.current = window.setTimeout(() => {
        bannerTimerRef.current = null;
        setBannerOverride((prev) => ({ ...prev, open: false }));
      }, durationMs);
    },
    [clearBannerTimer],
  );

  // 让整页进入“视口高度”模式：只有消息区滚动，输入条不再悬浮遮挡。
  useLayoutEffect(() => {
    const frame = document.querySelector(".app-frame");
    frame?.classList.add("chat-mode");
    return () => frame?.classList.remove("chat-mode");
  }, []);

  const threadsKey = ["chat-threads", user, id];
  type ThreadCursor = Pick<ChatThread, "thread_id" | "created_at">;
  const threadCursor = ({
    created_at,
    thread_id,
  }: ChatThread): ThreadCursor => ({ created_at, thread_id });
  const loadThreads = async (before?: ThreadCursor) => {
    const items = await listChatThreads(user, id, before ?? null);
    const nextCursor =
      items.length < 30 ? undefined : threadCursor(items[items.length - 1]);
    return { items, nextCursor };
  };
  const threadsQuery = useInfiniteQuery({
    queryKey: threadsKey,
    initialPageParam: undefined as ThreadCursor | undefined,
    queryFn: ({ pageParam }) => loadThreads(pageParam),
    getNextPageParam: (page) => page.nextCursor,
    enabled: !!user && !!id,
  });
  const refreshThreads = (thread?: string) =>
    refreshChatPage(
      client,
      threadsKey,
      loadThreads,
      (row) => row.thread_id,
      threadCursor,
      thread,
    );
  const threads = threadsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const activeThreadId =
    selectedThreadId === null
      ? undefined
      : (selectedThreadId ?? threads[0]?.thread_id);
  const CHAT_PAGE_SIZE = 20;
  type MessageCursor = Pick<HistoryMessage, "created_at" | "id">;
  type MessagePage = ChatPage<HistoryMessage, MessageCursor>;
  const messagesKey = ["chat-messages", user, id, activeThreadId ?? "new"];
  const messageCursor = ({
    created_at,
    id,
  }: HistoryMessage): MessageCursor => ({ created_at, id });
  const loadMessages = async (
    threadId: string,
    pageParam?: MessageCursor,
  ): Promise<MessagePage> => {
    let req = requireClient()
      .from("agent_messages")
      .select("id,role,content,created_at,metadata")
      .eq("thread_id", threadId)
      .eq("owner_id", user!)
      .eq("relationship_id", id)
      .order("created_at", { ascending: false })
      .order("id", { ascending: false })
      .limit(CHAT_PAGE_SIZE + 1);
    if (pageParam) {
      const { created_at, id } = pageParam;
      req = req.lte("created_at", created_at).or(
        `created_at.lt.${created_at},and(created_at.eq.${created_at},id.lt.${id})`,
      );
    }
    const { data, error } = await forOwner(requireClient(), user, req);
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
          row.role === "assistant" ? parseChatInsight(row.metadata) : undefined,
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
  };
  const messagesQuery = useInfiniteQuery({
    queryKey: messagesKey,
    enabled: !!user && !!activeThreadId,
    initialPageParam: undefined as MessageCursor | undefined,
    queryFn: ({ pageParam }) => loadMessages(activeThreadId!, pageParam),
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
    const priorPages =
      client.getQueryData<InfiniteData<MessagePage>>(targetKey)?.pages ?? [];
    const staleDrafts: Array<{ messageId: string; index: number }> = [];
    for (const page of priorPages) {
      for (const msg of page.items) {
        if (
          msg.role !== "assistant" ||
          msg.id === assistantId ||
          msg.id.startsWith("local-")
        )
          continue;
        const msgInsight = msg.insight ?? insightsByMessageId[msg.id];
        const actions = msgInsight?.draftActions ?? [];
        for (let i = 0; i < actions.length; i += 1) {
          if (!msgInsight?.draftStates?.[String(i)]) {
            staleDrafts.push({ messageId: msg.id, index: i });
          }
        }
      }
    }
    for (const item of staleDrafts) {
      void ownedRpc(user, "resolve_agent_draft", {
        p_message: item.messageId,
        p_index: item.index,
        p_action: "dismiss",
      }).catch(() => {});
    }
    void client.cancelQueries({ queryKey: targetKey, exact: true });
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
    const tools = result.insight?.toolCalls ?? [];
    const refreshTodos = () => {
      for (const key of ["personal-items", "personal-items-days", "personal-items-done-count", "due-todos", "life-calendar"]) {
        void client.invalidateQueries({ queryKey: [key, user] });
      }
    };
    if (tools.some((t) => t.tool === "manage_todo")) refreshTodos();
    const lookups = tools.filter((t) => t.tool !== "draft_action_suggestion" && t.tool !== "manage_todo").length;
    const doneLabel = lookups ? `回复完成 · ${lookups} 次查询` : "回复完成";
    flashBanner("done", doneLabel, 2000);
    void refreshChatPage(
      client,
      targetKey,
      async (cursor) => {
        const page = await loadMessages(result.threadId, cursor);
        // After reconnect the stream may have lost its insight event.
        if (!result.insight && page.items.some((item) => item.id === result.assistantMessageId &&
            item.insight?.toolCalls.some((call) => call.tool === "manage_todo"))) refreshTodos();
        return page;
      },
      (row) => row.id,
      messageCursor,
      result.assistantMessageId,
    );
    void refreshThreads(result.threadId);
  };

  const stream = useChatStream({
    userId: user,
    selection: selected,
    relationshipId: id,
    threadId: activeThreadId,
    onFinish,
    onRejected: (text) => setMessage((draft) => draft || text),
  });

  const send = (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || stream.busy || loadFailed || !user) return;
    clearBannerTimer();
    setBannerOverride({ kind: "idle", text: "", open: false });
    setStreamSessionSeq((s) => s + 1);
    if (stream.send(trimmed)) setMessage("");
  };

  const handleStop = () => {
    const alreadyDone = stream.streamFinalized;
    stream.stop();
    if (!alreadyDone) flashBanner("stopped", "已停止生成", 1500);
  };

  const startNew = () => {
    if (stream.busy) return;
    clearBannerTimer();
    setBannerOverride({ kind: "idle", text: "", open: false });
    stream.reset();
    setSelectedThreadId(null);
    setMessage("");
    setHistoryOpen(false);
  };

  const selectThread = (threadId: string) => {
    if (stream.busy) return;
    if (threadId === activeThreadId) return;
    clearBannerTimer();
    setBannerOverride({ kind: "idle", text: "", open: false });
    stream.reset();
    setSelectedThreadId(threadId);
    setMessage("");
  };

  const removeThread = async (threadId: string) => {
    if (stream.busy || deletingId || deletingAll) return;
    const current = sessionGuard(user);
    const ok = await confirm(
      "这段对话和其中所有消息都会被删除，且无法恢复。",
      "删除这段对话？",
    );
    if (!ok || !current()) return;
    setDeletingId(threadId);
    setHistoryError("");
    try {
      await deleteChatThread(user, id, threadId);
      if (!current()) return;
      const remaining = threads.filter((item) => item.thread_id !== threadId);
      if (activeThreadId === threadId) {
        stream.reset();
        setMessage("");
        setSelectedThreadId(remaining[0]?.thread_id ?? null);
      }
      client.removeQueries({
        queryKey: ["chat-messages", user, id, threadId],
      });
      const sibling = threadsQuery.data?.pages
        .find((page) =>
          page.items.some((thread) => thread.thread_id === threadId),
        )
        ?.items.find((thread) => thread.thread_id !== threadId);
      await client.cancelQueries({ queryKey: threadsKey, exact: true });
      if (!current()) return;
      client.setQueryData<InfiniteData<ChatPage<ChatThread, ThreadCursor>>>(
        threadsKey,
        (data) =>
          data && {
            ...data,
            pages: data.pages.map((page) => ({
              ...page,
              items: page.items.filter(
                (thread) => thread.thread_id !== threadId,
              ),
            })),
          },
      );
      await refreshThreads(sibling?.thread_id);
    } catch (error) {
      setHistoryError(readableError(error, "删除失败，请稍后重试"));
    } finally {
      setDeletingId(null);
    }
  };

  const removeAll = async () => {
    if (stream.busy || deletingId || deletingAll || !threads.length) return;
    const current = sessionGuard(user);
    const ok = await confirm(
      "所有会话和消息都会删除，且无法恢复。",
      "删除全部会话？",
    );
    if (!ok || !current()) return;
    setDeletingAll(true);
    setHistoryError("");
    try {
      await deleteAllChatThreads(user, id);
      if (!current()) return;
      stream.reset();
      setMessage("");
      setSelectedThreadId(null);
      client.removeQueries({ queryKey: ["chat-messages", user, id] });
      await client.cancelQueries({ queryKey: threadsKey, exact: true });
      if (!current()) return;
      client.setQueryData(threadsKey, {
        pages: [{ items: [] }],
        pageParams: [undefined],
      });
      await refreshThreads();
      setHistoryOpen(false);
    } catch (error) {
      setHistoryError(readableError(error, "删除失败，请稍后重试"));
    } finally {
      setDeletingAll(false);
    }
  };

  const restoreInput = async (button: HTMLButtonElement) => {
    if (message && message !== stream.pendingText) {
      const current = sessionGuard(user);
      const replace = await confirm(
        "收回刚才的话会替换输入框里的新内容。",
        "替换当前草稿？",
      );
      // The cancellation may have resolved to an already saved answer meanwhile.
      if (!replace || !current() || !button.isConnected) return;
    }
    setMessage(stream.pendingText);
    stream.reset();
    requestAnimationFrame(() => {
      document
        .querySelector<HTMLTextAreaElement>(".d1-prompt-box textarea")
        ?.focus();
    });
  };

  // 将真实 SSE 状态无缝映射为 demo1 风格 Prompt Box 顶部思考/流式状态条
  const promptStatus: {
    kind: PromptStatusKind;
    text: string;
    open: boolean;
  } =
    stream.status === "submitted"
      ? {
          kind: "think",
          text: stream.statusText || "正在思考…",
          open: true,
        }
      : stream.status === "streaming"
        ? {
            kind: "think",
            text:
              stream.consultedSteps.length > 0
                ? `已查阅${stream.consultedSteps.join("、")} · 正在回复…`
                : "正在回复…",
            open: true,
          }
        : stream.status === "error"
          ? { kind: "idle", text: "", open: false }
          : bannerOverride;

  const streamNotice =
    stream.status === "error" ? (
      <div className="chat-notice is-error" role="alert">
        <span>
          {stream.recovery === "reenter"
            ? "没有可恢复的回复，原文未保存在本机，请重新输入。"
            : stream.error || "回复中断了，可以再试一次"}
        </span>
        {user &&
          stream.error &&
          (stream.error.includes("个人 Key") ||
            stream.error.includes("个人模型") ||
            stream.error.includes("模型设置")) && (
            <button
              type="button"
              className="text-action"
              onClick={() => setModelOpen(true)}
            >
              模型设置
            </button>
          )}
        {stream.recovery === "retry" && (
          <button type="button" className="text-action" onClick={stream.retry}>
            {stream.pendingText ? "重试" : "恢复回复"}
          </button>
        )}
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
        <span>{stream.pendingText
          ? "已停止生成。你可以重新生成，或把刚才的话收回输入框。"
          : stream.recovery === "reenter"
            ? "已停止恢复，原文未保存在本机，请重新输入。"
            : "已暂停恢复，可再次查询回复状态。"}</span>
        {stream.recovery === "retry" && (
          <button type="button" className="text-action" onClick={stream.retry}>
            {stream.pendingText ? "重新生成" : "恢复回复"}
          </button>
        )}
        {stream.pendingText && (
          <button
            type="button"
            className="text-action"
            onClick={(event) => void restoreInput(event.currentTarget)}
          >
            收回输入
          </button>
        )}
      </div>
    ) : null;

  const loadNotice = loadFailed ? (
    <div className="chat-notice is-error" role="alert">
      <span>会话读取失败，请稍后重试。</span>
      <button
        type="button"
        className="text-action"
        onClick={() => {
          if (threadsQuery.isError && !threadsQuery.data) void threadsQuery.refetch();
          if (activeThreadId && messagesQuery.isError && !messagesQuery.data)
            void messagesQuery.refetch();
        }}
      >
        重试读取会话
      </button>
    </div>
  ) : null;

  const notice = (
    <>
      {streamNotice}
      {loadNotice}
    </>
  );
  const empty = isLoading ? (
    <Loading variant="chat" label="正在恢复私人会话" />
  ) : !loadFailed && !messages.length && stream.status === "idle" ? (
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
  ) : undefined;

  const handleComposerSpringFrame = useCallback(() => {
    listHandleRef.current?.pinBottom();
  }, []);

  return (
    <div className="assistant-page chat-stream-page d1-assistant-page">
      <header className="d1-chat-header">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> 回到空间
        </Link>
        <div className="d1-chat-header-actions">
          {user && (
            <ModelSettings
              key={user}
              owner={user}
              busy={stream.busy}
              value={selected}
              onSelect={(value: Selection | null) => setSelected(value)}
              open={modelOpen}
              onOpenChange={setModelOpen}
            />
          )}
          <button
            type="button"
            className="d1-icon-circle is-compact"
            aria-label={`历史对话${threads.length ? `，已加载 ${threads.length} 段` : ""}`}
            title="历史对话"
            disabled={stream.busy}
            onClick={() => {
              setHistoryError("");
              setHistoryOpen(true);
            }}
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
            disabled={stream.busy || !user}
            onClick={startNew}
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

      <MessageList
        handleRef={listHandleRef}
        messages={messages}
        status={stream.status}
        statusText={stream.statusText}
        pendingText={stream.pendingText}
        streamText={stream.streamText}
        streamFinalized={stream.streamFinalized}
        streamKey={`${activeThreadId ?? "new"}-${streamSessionSeq}`}
        onStreamRevealDone={stream.completeReveal}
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
        onStop={handleStop}
        busy={stream.busy}
        disabled={isLoading || loadFailed || !user}
        statusKind={promptStatus.kind}
        statusLabel={promptStatus.text}
        statusOpen={promptStatus.open}
        onSpringFrame={handleComposerSpringFrame}
      />

      <ChatHistorySheet
        open={historyOpen}
        threads={threads}
        activeThreadId={activeThreadId}
        loading={threadsQuery.isLoading}
        more={threadsQuery.hasNextPage}
        fetching={threadsQuery.isFetchingNextPage}
        onMore={() => void threadsQuery.fetchNextPage()}
        error={
          historyError ||
          (threadsQuery.error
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
