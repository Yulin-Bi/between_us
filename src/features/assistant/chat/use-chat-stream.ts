import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { agentServerUrl, requireClient } from "../../../lib/api";
import type { Selection } from "./model-settings";
import { forOwner, sessionGuard } from "../../../lib/session-boundary";
import {
  ChatRequestError,
  executeChatRequest,
  pendingKey,
  readPending,
  savePending,
  type ChatRequest,
  type ChatFinish,
  type RequestState,
} from "./request-protocol";
import { useStreamingReveal } from "./use-streaming-reveal";
export type { ChatFinish, ChatInsight } from "./request-protocol";

const AGENT_URL = agentServerUrl("/v1/personal-agent");
export type ChatStatus =
  "idle" | "submitted" | "streaming" | "error" | "stopped";

function shortConsultedName(status: string): string {
  if (!status.startsWith("正在查阅")) return "";
  const cleaned = status
    .replace(/^正在查阅/, "")
    .replace(/[….\s]+$/g, "")
    .trim();
  if (cleaned === "小约定") return "共同约定";
  return cleaned;
}

export function useChatStream(config: {
  selection?: Selection | null;
  userId: string | null;
  relationshipId: string;
  threadId: string | undefined;
  onFinish: (result: ChatFinish) => void;
  onRejected: (message: string) => void;
}) {
  const [status, setStatus] = useState<ChatStatus>("idle");
  const [statusText, setStatusText] = useState("");
  const [consultedSteps, setConsultedSteps] = useState<string[]>([]);
  const [pendingText, setPendingText] = useState("");
  const [error, setError] = useState("");
  const [recovery, setRecovery] = useState<"retry" | "edit" | "reenter">("retry");
  const reveal = useStreamingReveal<ChatFinish>();
  const {
    begin: beginReveal,
    appendDelta: appendRevealDelta,
    replaceText: replaceRevealText,
    finalize: finalizeReveal,
    flushPending: flushRevealPending,
    clear: clearReveal,
    detach: detachReveal,
    completeReveal,
  } = reveal;
  const statusRef = useRef<ChatStatus>("idle");
  const runRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const pendingRef = useRef<ChatRequest | null>(null);
  const configRef = useRef(config);
  configRef.current = config;

  const updateStatus = useCallback((next: ChatStatus) => {
    statusRef.current = next;
    setStatus(next);
  }, []);

  const clearPending = useCallback((request: ChatRequest, owner: string) => {
    if (pendingRef.current?.requestId === request.requestId)
      pendingRef.current = null;
    try {
      if (
        readPending(sessionStorage, owner, request.relationshipId)
          ?.requestId === request.requestId
      )
        sessionStorage.removeItem(pendingKey(owner, request.relationshipId));
    } catch {
      /* storage can be disabled */
    }
  }, []);

  const commitFinish = useCallback(
    (result: ChatFinish) => {
      configRef.current.onFinish(result);
      updateStatus("idle");
      setStatusText("");
      setConsultedSteps([]);
      setPendingText("");
    },
    [updateStatus],
  );

  const run = useCallback(
    async (request: ChatRequest, intent: "new" | "resume" = "resume") => {
      const owner = configRef.current.userId;
      if (
        !owner ||
        statusRef.current === "submitted" ||
        statusRef.current === "streaming"
      )
        return;
      abortRef.current?.abort();
      const sequence = ++runRef.current;
      const controller = new AbortController();
      abortRef.current = controller;
      const current = sessionGuard(owner);
      const alive = () => sequence === runRef.current && current();
      pendingRef.current = request;
      setRecovery("retry");
      try {
        savePending(sessionStorage, owner, request);
      } catch {
        /* in-memory recovery still works */
      }
      beginReveal();
      updateStatus("submitted");
      setStatusText("");
      setConsultedSteps([]);
      setPendingText(request.message ?? "");
      setError("");
      try {
        if (!AGENT_URL) throw new Error("尚未配置智能体服务地址，请检查环境配置。");
        const client = requireClient();
        const session = (await client.auth.getSession()).data.session;
        if (!alive()) return;
        if (!session || session.user.id !== owner)
          throw new Error("登录已过期，请重新登录");
        const result = await executeChatRequest(
          request,
          {
            status: async (r) => {
              // An ID-only recovery cannot safely resend a missing request.
              // Fence the delayed original POST before prompting for new input.
              if (!alive()) throw new Error("登录状态已变化");
              const response = await forOwner(
                client,
                owner,
                client.rpc(r.message ? "chat_request_status" : "recover_chat_request", {
                  p_request: r.requestId,
                  p_relationship: r.relationshipId,
                }),
              );
              if (response.error)
                throw new Error("回复状态读取失败，请重试恢复");
              return response.data as RequestState;
            },
            send: async (r, signal) => {
              const { personalTicket, ...payload } = r;
              const own = personalTicket !== undefined;
              if (own && !personalTicket)
                throw new ChatRequestError("个人 Key 需要重新连接，请打开模型设置", true, true);
              const auth = "Bearer " + session.access_token;
              let pending = true;
              const timer = setTimeout(() => {
                if (!alive() || signal.aborted) return;
                void fetch(AGENT_URL + "/queue/" + encodeURIComponent(r.requestId), {
                  signal,
                  cache: "no-store",
                  headers: { Authorization: auth },
                })
                  .then(async (res) => {
                    if (
                      res.ok &&
                      (await res.json()).waiting &&
                      pending &&
                      alive() &&
                      !signal.aborted
                    )
                      setStatusText("高峰期排队中，轮到你会自动开始…");
                  })
                  .catch(() => {});
              }, 800);
              try {
                return await fetch(own ? AGENT_URL + "/own" : AGENT_URL, {
                  method: "POST",
                  signal,
                  redirect: "error",
                  headers: {
                    "Content-Type": "application/json",
                    apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
                    Authorization: auth,
                  },
                  body: JSON.stringify({
                    ...payload,
                    ...(own ? { ticket: personalTicket } : {}),
                    consent: true,
                  }),
                });
              } finally {
                pending = false;
                clearTimeout(timer);
                if (alive()) setStatusText("");
              }
            },
          },
          controller.signal,
          (text) => {
            if (!alive()) return;
            updateStatus("streaming");
            appendRevealDelta(text);
          },
          (text) => {
            if (!alive()) return;
            replaceRevealText(text);
            if (!text) updateStatus("submitted");
          },
          undefined,
          (text) => {
            if (!alive()) return;
            setStatusText(text);
            if (text) {
              const shortName = shortConsultedName(text);
              if (shortName) {
                setConsultedSteps((prev) =>
                  prev.includes(shortName) ? prev : [...prev, shortName],
                );
              }
            }
          },
          intent,
        );
        if (!alive()) return;
        clearPending(request, owner);
        if (finalizeReveal(result, result.answer, commitFinish)) {
          updateStatus("streaming");
        }
      } catch (e) {
        if (!alive()) return;
        clearReveal(true);
        setStatusText("");
        setConsultedSteps([]);
        if (controller.signal.aborted) return;
        if (e instanceof ChatRequestError && e.terminal) {
          clearPending(request, owner);
          if (!request.message) {
            setRecovery("reenter");
          } else if (e.rejected) {
            configRef.current.onRejected(request.message);
            setRecovery("edit");
          }
        }
        setError(e instanceof Error ? e.message : "发送失败，请重试");
        updateStatus("error");
      } finally {
        if (alive()) abortRef.current = null;
      }
    },
    [
      appendRevealDelta,
      beginReveal,
      clearPending,
      clearReveal,
      commitFinish,
      finalizeReveal,
      replaceRevealText,
      updateStatus,
    ],
  );

  const send = useCallback(
    (text: string) => {
      const message = text.trim();
      if (!message) return false;
      const previous = pendingRef.current;
      if (previous) {
        if (previous.message !== message) {
          setError("请先恢复上一条回复，或新建对话");
          return false;
        }
        void run(previous);
        return true;
      }
      void run(
        {
          requestId: crypto.randomUUID(),
          relationshipId: configRef.current.relationshipId,
          threadId: configRef.current.threadId,
          personalTicket: configRef.current.selection?.ticket,
          message,
        },
        "new",
      );
      return true;
    },
    [run],
  );

  const stop = useCallback(() => {
    if (flushRevealPending()) return;
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (!request || !owner) return;
    const sequence = ++runRef.current;
    abortRef.current?.abort();
    setStatusText("");
    setConsultedSteps([]);
    clearReveal(true);
    updateStatus("stopped");
    void (async () => {
      try {
        const client = requireClient();
        const result = await forOwner(
          client,
          owner,
          client.rpc("cancel_chat_request", {
            p_request: request.requestId,
            p_relationship: request.relationshipId,
          }),
        );
        if (sequence !== runRef.current || result.error) return;
        const state = result.data as RequestState;
        if (
          state.status === "completed" &&
          state.threadId &&
          state.answer &&
          state.message
        ) {
          clearReveal();
          commitFinish(state as ChatFinish);
        }
        if (state.status !== "running") {
          clearPending(request, owner);
          if (!request.message) setRecovery("reenter");
        }
      } catch {
        /* keep the ID so retry can resolve the uncertain cancellation */
      }
    })();
  }, [clearPending, clearReveal, commitFinish, flushRevealPending, updateStatus]);

  const reset = useCallback(() => {
    flushRevealPending();
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (request && owner) {
      const client = requireClient();
      void forOwner(
        client,
        owner,
        client.rpc("cancel_chat_request", {
          p_request: request.requestId,
          p_relationship: request.relationshipId,
        }),
      ).catch(() => {});
      clearPending(request, owner);
    }
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    clearReveal();
    updateStatus("idle");
    setStatusText("");
    setConsultedSteps([]);
    setPendingText("");
    setError("");
  }, [clearPending, clearReveal, flushRevealPending, updateStatus]);

  const detach = useCallback(() => {
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    pendingRef.current = null;
    detachReveal();
    statusRef.current = "idle";
  }, [detachReveal]);

  useLayoutEffect(() => {
    clearReveal();
    updateStatus("idle");
    setStatusText("");
    setConsultedSteps([]);
    setPendingText("");
    setError("");
    try {
      if (config.userId) {
        const request = readPending(
          sessionStorage,
          config.userId,
          config.relationshipId,
        );
        if (request) void run(request);
      }
    } catch {
      /* storage may be disabled */
    }
    return detach;
  }, [config.userId, config.relationshipId, run, detach, clearReveal, updateStatus]);

  return {
    status,
    statusText,
    consultedSteps,
    busy: status === "submitted" || status === "streaming",
    pendingText,
    streamText: reveal.streamText,
    streamFinalized: reveal.streamFinalized,
    streamKey: reveal.streamKey,
    error,
    recovery,
    send,
    stop,
    reset,
    completeReveal,
    retry: () =>
      pendingRef.current ? void run(pendingRef.current) : send(pendingText),
  };
}
