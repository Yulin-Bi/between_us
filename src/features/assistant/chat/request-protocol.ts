import { parseChatInsight, type ChatInsight } from "../../../lib/agent-client";
export type { ChatInsight } from "../../../lib/agent-client";

export type ChatRequest = {
  personalTicket?: string;
  requestId: string;
  relationshipId: string;
  threadId?: string;
  message?: string;
};
export type ChatFinish = {
  threadId: string;
  answer: string;
  message: string;
  userMessageId?: string;
  assistantMessageId?: string;
  insight?: ChatInsight;
};
export type RequestState = Partial<ChatFinish> & {
  status:
    | "missing"
    | "running"
    | "completed"
    | "failed"
    | "cancelled"
    | "unavailable";
  mode?: "stream" | "buffered";
  code?: string;
};
export type ChatBackend = {
  status(request: ChatRequest): Promise<RequestState>;
  send(request: ChatRequest, signal: AbortSignal): Promise<Response>;
};
export const CHAT_TIMEOUTS = { stream: 22000, buffered: 65000, total: 90000 };
export class ChatRequestError extends Error {
  constructor(
    message: string,
    public terminal = false,
    public rejected = false,
  ) {
    super(message);
  }
}
function completed(state: RequestState): ChatFinish {
  if (!state.threadId || !state.answer?.trim() || !state.message)
    throw new ChatRequestError("回复已不可恢复，请查看会话记录", true);
  const insight = state.assistantMessageId ? parseChatInsight(state.insight) : undefined;
  return {
    threadId: state.threadId,
    answer: state.answer,
    message: state.message,
    userMessageId: state.userMessageId,
    assistantMessageId: state.assistantMessageId,
    ...(insight ? { insight } : {}),
  };
}
function checkTerminal(state: RequestState) {
  if (["failed", "cancelled", "unavailable"].includes(state.status))
    throw new ChatRequestError(
      state.code === "RATE_LIMITED"
        ? "模型暂时繁忙，请稍后重试"
        : state.code === "STALE_CONTEXT"
          ? "偏好或授权已变化，请重新发送"
          : state.code === "THREAD_BUSY"
            ? "这段对话还有回复正在生成，请稍后重试"
            : "这次回复未完成，可以重试",
      true,
    );
}
function abortable<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const stop = () =>
      reject(signal.reason ?? new DOMException("Aborted", "AbortError"));
    if (signal.aborted) stop();
    else signal.addEventListener("abort", stop, { once: true });
    promise
      .then(resolve, reject)
      .finally(() => signal.removeEventListener("abort", stop));
  });
}
function forwardAbort(source: AbortSignal, target: AbortController) {
  const stop = () => target.abort(source.reason);
  if (source.aborted) stop();
  else source.addEventListener("abort", stop, { once: true });
  return () => source.removeEventListener("abort", stop);
}
function pause(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", stop);
      resolve();
    }, 1000);
    signal.addEventListener("abort", stop, { once: true });
    if (signal.aborted) stop();
  });
}
// Only a freshly generated ID skips recovery. An uncertain delivery never starts a
// second generation. Heartbeats do not count as body or extend either deadline.
export async function executeChatRequest(
  request: ChatRequest,
  backend: ChatBackend,
  signal: AbortSignal,
  onDelta: (text: string) => void,
  onRestore: (text: string) => void,
  onInsight?: (insight: ChatInsight) => void,
  onStatus?: (text: string) => void,
  intent: "new" | "resume" = "resume",
): Promise<ChatFinish> {
  const total = new AbortController();
  const totalTimer = setTimeout(
    () => total.abort(new Error("请求超时，请重试恢复结果")),
    CHAT_TIMEOUTS.total,
  );
  const lifetime = total.signal;
  const streamAbort = new AbortController();
  const stopForwardingUserAbort = forwardAbort(signal, total);
  const stopForwardingLifetimeAbort = forwardAbort(lifetime, streamAbort);
  let firstTimer: ReturnType<typeof setTimeout> | undefined;
  const probe: { terminal?: RequestState } = {};
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  const recover = async (): Promise<ChatFinish | null> => {
    for (;;) {
      const state = await abortable(backend.status(request), lifetime);
      if (state.status === "completed") {
        const result = completed(state);
        onRestore(result.answer);
        return result;
      }
      checkTerminal(state);
      if (state.status === "missing") return null;
      await pause(lifetime);
    }
  };
  try {
    const previous =
      intent === "new" && request.message ? null : await recover();
    if (previous) return previous;
    if (!request.message)
      throw new ChatRequestError("没有找到待恢复的回复", true);
    const started = Date.now();
    let hasBody = false;
    let latestInsight: ChatInsight | undefined;
    const setFirstDeadline = (mode: "stream" | "buffered") => {
      clearTimeout(firstTimer);
      if (!hasBody)
        firstTimer = setTimeout(
          () => {
            // A disconnect releases the server lease. A slow first token must
            // not cancel a turn that can still finish within the total budget.
            onStatus?.("仍在生成，正在确认回复进度");
            void backend
              .status(request)
              .then((state) => {
                if (hasBody || streamAbort.signal.aborted) return;
                if (state.status === "missing" || state.status === "running")
                  return;
                probe.terminal = state;
                streamAbort.abort();
              })
              .catch(() => {
                /* Keep the live stream and its total deadline. */
              });
          },
          Math.max(0, CHAT_TIMEOUTS[mode] - (Date.now() - started)),
        );
    };
    setFirstDeadline("stream");
    try {
      const res = await abortable(
        backend.send(request, streamAbort.signal),
        streamAbort.signal,
      );
      if (!res.ok || !res.body) {
        // A pre-stream rejection on a fresh ID never started generation. An
        // earlier attempt with this ID still needs status reconciliation.
        if ([400, 401, 403, 404, 413, 422, 429].includes(res.status)) {
          const message =
            res.status === 429
              ? "模型暂时繁忙，请稍后再发送。"
              : res.status === 401
                ? "登录已过期，请重新登录。"
                : "这次请求未被接受，请检查输入和访问权限。";
          throw new ChatRequestError(message, true, true);
        }
        const body = await abortable(
          res.json().catch(() => null),
          lifetime,
        );
        // Only the Agent's explicit pre-claim rejection is conclusive. A
        // gateway 503 could arrive after a successful database commit.
        if (res.status === 409 && body?.detail === "KEY_EXPIRED")
          throw new ChatRequestError("个人 Key 连接已失效，请在模型设置中重新连接或切回知间", true, true);
        if (res.status === 503 && body?.code === "AI_BUSY")
          throw new ChatRequestError("AI 服务繁忙，请稍后重试。", true, true);
        throw new Error(body?.message ?? "发送失败，请重试");
      }
      reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await abortable(
          reader.read(),
          streamAbort.signal,
        );
        if (done) break;
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(
          /\r\n/g,
          "\n",
        );
        let split: number;
        while ((split = buffer.indexOf("\n\n")) >= 0) {
          const frame = buffer.slice(0, split);
          buffer = buffer.slice(split + 2);
          const data = frame
            .split("\n")
            .filter((l) => l.startsWith("data:"))
            .map((l) => l.slice(5).trimStart())
            .join("\n");
          if (!data) continue;
          let event;
          try {
            event = JSON.parse(data);
          } catch {
            continue;
          }
          if (
            event.type === "mode" &&
            (event.mode === "buffered" || event.mode === "stream")
          )
            setFirstDeadline(event.mode);
          else if (event.type === "status" && typeof event.text === "string") {
            onStatus?.(event.text);
          } else if (event.type === "reset") {
            latestInsight = undefined;
            onRestore("");
          } else if (event.type === "insight") {
            latestInsight = parseChatInsight(event);
            if (latestInsight) onInsight?.(latestInsight);
          } else if (event.type === "delta" && typeof event.text === "string") {
            hasBody = true;
            clearTimeout(firstTimer);
            onStatus?.("");
            onDelta(event.text);
          } else if (event.type === "done") {
            const result = completed({
              ...event,
              message: request.message,
              status: "completed",
            });
            if (latestInsight) result.insight = latestInsight;
            onRestore(result.answer);
            return result;
          } else if (event.type === "pending") {
            clearTimeout(firstTimer);
            onStatus?.("上一条请求仍在生成，正在同步结果…");
            break;
          } else if (event.type === "error" && event.code === "KEY_EXPIRED")
            throw new ChatRequestError("个人 Key 连接已失效，请打开模型设置重新连接", true, true);
          else if (event.type === "error" && event.code === "PERSONAL_MODEL_UNAVAILABLE")
            throw new ChatRequestError("个人模型暂时不可用，请检查 Key、余额或稍后再试", true, true);
          else if (event.type === "error" && event.code === "AI_TIMEOUT")
            throw new Error("回复等待超时，正在核对结果");
          else if (event.type === "error")
            throw new Error("回复中断，正在恢复");
        }
      }
      throw new Error("连接中断，正在恢复");
    } catch (error) {
      clearTimeout(firstTimer);
      if (lifetime.aborted) throw lifetime.reason;
      if (probe.terminal) {
        checkTerminal(probe.terminal);
        const result = completed(probe.terminal);
        onRestore(result.answer);
        return result;
      }
      if (
        intent === "new" &&
        error instanceof ChatRequestError &&
        error.rejected
      )
        throw error;
      const recovered = await recover();
      if (recovered) return recovered;
      throw error;
    }
  } finally {
    clearTimeout(firstTimer);
    clearTimeout(totalTimer);
    stopForwardingUserAbort();
    stopForwardingLifetimeAbort();
    streamAbort.abort();
    void reader?.cancel().catch(() => {});
  }
}

// Only identifiers persist across reload; no message/preferences/answer bodies.
export function pendingKey(owner: string, relationship: string) {
  return `chat-request:${owner}:${relationship}`;
}
export function readPending(
  storage: Pick<Storage, "getItem">,
  owner: string,
  relationship: string,
): ChatRequest | null {
  try {
    const value = JSON.parse(
      storage.getItem(pendingKey(owner, relationship)) ?? "null",
    );
    if (
      value?.relationshipId !== relationship ||
      typeof value.requestId !== "string" ||
      !value.requestId.trim()
    ) return null;
    // A previous client may have written other fields. Never turn a stored
    // body into a send intent or bypass the atomic recovery fence.
    return {
      requestId: value.requestId,
      relationshipId: relationship,
      ...(typeof value.threadId === "string" ? { threadId: value.threadId } : {}),
    };
  } catch {
    return null;
  }
}
export function savePending(
  storage: Pick<Storage, "setItem">,
  owner: string,
  request: ChatRequest,
) {
  storage.setItem(
    pendingKey(owner, request.relationshipId),
    JSON.stringify({
      requestId: request.requestId,
      relationshipId: request.relationshipId,
      threadId: request.threadId,
    }),
  );
}
