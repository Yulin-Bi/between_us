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
  const [streamText, setStreamText] = useState("");
  const [streamFinalized, setStreamFinalized] = useState(false);
  const [error, setError] = useState("");
  const [recovery, setRecovery] = useState<"retry" | "edit" | "reenter">("retry");
  const statusRef = useRef<ChatStatus>("idle");
  const runRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const pendingRef = useRef<ChatRequest | null>(null);
  const pendingFinishRef = useRef<ChatFinish | null>(null);
  const configRef = useRef(config);
  configRef.current = config;
  const targetRef = useRef("");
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
      pendingFinishRef.current = null;
      setStreamFinalized(false);
      configRef.current.onFinish(result);
      updateStatus("idle");
      setStatusText("");
      setConsultedSteps([]);
      setPendingText("");
      setStreamText("");
      targetRef.current = "";
    },
    [updateStatus],
  );

  const completeReveal = useCallback(() => {
    const result = pendingFinishRef.current;
    if (!result) return;
    commitFinish(result);
  }, [commitFinish]);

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
      pendingFinishRef.current = null;
      try {
        savePending(sessionStorage, owner, request);
      } catch {
        /* in-memory recovery still works */
      }
      targetRef.current = "";
      updateStatus("submitted");
      setStatusText("");
      setConsultedSteps([]);
      setPendingText(request.message ?? "");
      setStreamText("");
      setStreamFinalized(false);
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
                client, owner,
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
                  signal, cache: "no-store", headers: { Authorization: auth },
                }).then(async (res) => {
                  if (res.ok && (await res.json()).waiting && pending && alive() && !signal.aborted)
                    setStatusText("高峰期排队中，轮到你会自动开始…");
                }).catch(() => {});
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
                body: JSON.stringify({ ...payload, ...(own ? { ticket: personalTicket } : {}), consent: true }),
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
            targetRef.current += text;
            setStreamText(targetRef.current);
          },
          (text) => {
            if (!alive()) return;
            if (!text) {
              targetRef.current = "";
              setStreamText("");
              updateStatus("submitted");
              return;
            }
            targetRef.current = text;
            setStreamText(text);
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
        // 服务端已完整落库：若正文非空，先交给 LiveStreamingBubble 以 demo1 呼吸节奏播完逐词吐字，
        // 播完后由 completeReveal 无缝切换到持久化的 Markdown 气泡（避免 buffered 模式“一下全吐出来”）。
        const reduce =
          typeof window !== "undefined" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (!result.answer.trim() || reduce) {
          commitFinish(result);
        } else {
          pendingFinishRef.current = result;
          targetRef.current = result.answer;
          setStreamText(result.answer);
          setStreamFinalized(true);
          updateStatus("streaming");
        }
      } catch (e) {
        if (!alive()) return;
        pendingFinishRef.current = null;
        setStreamFinalized(false);
        setStatusText("");
        setConsultedSteps([]);
        setStreamText(targetRef.current);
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
    [clearPending, commitFinish, updateStatus],
  );

  const send = useCallback(
    (text: string) => {
      const message = text.trim();
      if (!message) return false;
      // Retain the original thread/input for uncertain retries, even if a list refresh
      // selects a different default thread after a lost done event.
      const previous = pendingRef.current;
      if (previous) {
        if (previous.message !== message) {
          setError("请先恢复上一条回复，或新建对话");
          return false;
        }
        void run(previous);
        return true;
      }
      void run({
        requestId: crypto.randomUUID(),
        relationshipId: configRef.current.relationshipId,
        threadId: configRef.current.threadId,
        personalTicket: configRef.current.selection?.ticket,
        message,
      }, "new");
      return true;
    },
    [run],
  );

  const stop = useCallback(() => {
    // 若服务端已完成落库、当前仅在播尾段吐字动画，点停止直接展示完整消息并结束动画
    if (pendingFinishRef.current) {
      commitFinish(pendingFinishRef.current);
      return;
    }
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (!request || !owner) return;
    const sequence = ++runRef.current;
    abortRef.current?.abort();
    setStatusText("");
    setConsultedSteps([]);
    setStreamFinalized(false);
    setStreamText(targetRef.current);
    updateStatus("stopped");
    void (async () => {
      try {
        const client = requireClient();
        const result = await forOwner(client, owner, client.rpc("cancel_chat_request", {
          p_request: request.requestId,
          p_relationship: request.relationshipId,
        }));
        if (sequence !== runRef.current || result.error) return;
        const state = result.data as RequestState;
        if (
          state.status === "completed" &&
          state.threadId &&
          state.answer &&
          state.message
        ) {
          configRef.current.onFinish(state as ChatFinish);
          updateStatus("idle");
          setPendingText("");
          setStreamText("");
        }
        if (state.status !== "running") {
          clearPending(request, owner);
          if (!request.message) setRecovery("reenter");
        }
      } catch {
        /* keep the ID so retry can resolve the uncertain cancellation */
      }
    })();
  }, [clearPending, commitFinish, updateStatus]);

  const reset = useCallback(() => {
    if (pendingFinishRef.current) {
      commitFinish(pendingFinishRef.current);
    }
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (request && owner) {
      const client = requireClient();
      void forOwner(
        client, owner, client.rpc("cancel_chat_request", {
          p_request: request.requestId,
          p_relationship: request.relationshipId,
        }),
      ).catch(() => {});
      clearPending(request, owner);
    }
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    pendingFinishRef.current = null;
    targetRef.current = "";
    updateStatus("idle");
    setStatusText("");
    setConsultedSteps([]);
    setPendingText("");
    setStreamText("");
    setStreamFinalized(false);
    setError("");
  }, [clearPending, commitFinish, updateStatus]);

  const detach = useCallback(() => {
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    pendingRef.current = null;
    pendingFinishRef.current = null;
    statusRef.current = "idle";
  }, []);

  useLayoutEffect(() => {
    targetRef.current = "";
    pendingFinishRef.current = null;
    updateStatus("idle");
    setStatusText("");
    setConsultedSteps([]);
    setPendingText("");
    setStreamText("");
    setStreamFinalized(false);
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
  }, [config.userId, config.relationshipId, run, detach, updateStatus]);
  return {
    status,
    statusText,
    consultedSteps,
    busy: status === "submitted" || status === "streaming",
    pendingText,
    streamText,
    streamFinalized,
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
