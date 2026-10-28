import { useCallback, useLayoutEffect, useRef, useState } from "react";
import { requireClient } from "../../../lib/api";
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
export type { ChatFinish } from "./request-protocol";

const AGENT_URL = `${import.meta.env.VITE_SUPABASE_URL}/functions/v1/personal-agent`;
export type ChatStatus =
  "idle" | "submitted" | "streaming" | "error" | "stopped";

export function useChatStream(config: {
  userId: string | null;
  relationshipId: string;
  threadId: string | undefined;
  onFinish: (result: ChatFinish) => void;
}) {
  const [status, setStatus] = useState<ChatStatus>("idle");
  const [pendingText, setPendingText] = useState("");
  const [streamText, setStreamText] = useState("");
  const [error, setError] = useState("");
  const statusRef = useRef<ChatStatus>("idle");
  const runRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const pendingRef = useRef<ChatRequest | null>(null);
  const configRef = useRef(config);
  configRef.current = config;
  const targetRef = useRef("");
  const shownRef = useRef(0);
  const rafRef = useRef(0);
  const lastPaintRef = useRef(0);
  const flushRef = useRef(false);
  const updateStatus = useCallback((next: ChatStatus) => {
    statusRef.current = next;
    setStatus(next);
  }, []);
  const cancelFrame = useCallback(() => {
    cancelAnimationFrame(rafRef.current);
    rafRef.current = 0;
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

  const run = useCallback(
    async (request: ChatRequest) => {
      const owner = configRef.current.userId;
      if (
        !owner ||
        statusRef.current === "submitted" ||
        statusRef.current === "streaming"
      )
        return;
      abortRef.current?.abort();
      cancelFrame();
      const sequence = ++runRef.current;
      const controller = new AbortController();
      abortRef.current = controller;
      const alive = () => sequence === runRef.current;
      pendingRef.current = request;
      try {
        savePending(sessionStorage, owner, request);
      } catch {
        /* in-memory recovery still works */
      }
      targetRef.current = "";
      shownRef.current = 0;
      flushRef.current = false;
      lastPaintRef.current = performance.now();
      updateStatus("submitted");
      setPendingText(request.message ?? "");
      setStreamText("");
      setError("");
      const paint = () => {
        rafRef.current = 0;
        if (!alive()) return;
        const remaining = targetRef.current.length - shownRef.current;
        if (remaining <= 0) return;
        const now = performance.now(),
          elapsed = Math.min(90, now - lastPaintRef.current);
        if (elapsed >= 30) {
          lastPaintRef.current = now;
          let step = Math.max(
            1,
            Math.floor(elapsed * (flushRef.current ? 0.9 : 0.048)),
          );
          if (remaining > 90)
            step = Math.max(step, Math.ceil(remaining * 0.09));
          let end = shownRef.current + Math.min(step, remaining);
          if (
            end < targetRef.current.length &&
            /[\uD800-\uDBFF]/.test(targetRef.current[end - 1])
          )
            end++;
          shownRef.current = end;
          setStreamText(targetRef.current.slice(0, end));
        }
        if (shownRef.current < targetRef.current.length)
          rafRef.current = requestAnimationFrame(paint);
      };
      const schedule = () => {
        if (!rafRef.current) rafRef.current = requestAnimationFrame(paint);
      };
      try {
        const client = requireClient();
        const session = (await client.auth.getSession()).data.session;
        if (!alive()) return;
        if (!session || session.user.id !== owner)
          throw new Error("登录已过期，请重新登录");
        const result = await executeChatRequest(
          request,
          {
            status: async (r) => {
              const response = await client.rpc("chat_request_status", {
                p_request: r.requestId,
                p_relationship: r.relationshipId,
              });
              if (response.error)
                throw new Error("回复状态读取失败，请重试恢复");
              return response.data as RequestState;
            },
            send: (r, signal) =>
              fetch(AGENT_URL, {
                method: "POST",
                signal,
                headers: {
                  "Content-Type": "application/json",
                  apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
                  Authorization: `Bearer ${session.access_token}`,
                },
                body: JSON.stringify({ ...r, consent: true }),
              }),
          },
          controller.signal,
          (text) => {
            if (!alive()) return;
            updateStatus("streaming");
            targetRef.current += text;
            schedule();
          },
          (text) => {
            if (!alive()) return;
            targetRef.current = text;
            shownRef.current = Math.min(shownRef.current, text.length);
            schedule();
          },
        );
        if (!alive()) return;
        flushRef.current = true;
        const settle = performance.now();
        while (
          shownRef.current < targetRef.current.length &&
          performance.now() - settle < 220
        )
          await new Promise((resolve) => setTimeout(resolve, 16));
        if (!alive()) return;
        cancelFrame();
        configRef.current.onFinish(result);
        clearPending(request, owner);
        updateStatus("idle");
        setPendingText("");
        setStreamText("");
        targetRef.current = "";
      } catch (e) {
        if (!alive()) return;
        cancelFrame();
        setStreamText(targetRef.current);
        if (controller.signal.aborted) return;
        if (e instanceof ChatRequestError && e.terminal)
          clearPending(request, owner);
        setError(e instanceof Error ? e.message : "发送失败，请重试");
        updateStatus("error");
      } finally {
        if (alive()) abortRef.current = null;
      }
    },
    [cancelFrame, clearPending, updateStatus],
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
        message,
      });
      return true;
    },
    [run],
  );

  const stop = useCallback(() => {
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (!request || !owner) return;
    const sequence = ++runRef.current;
    abortRef.current?.abort();
    cancelFrame();
    setStreamText(targetRef.current);
    updateStatus("stopped");
    void (async () => {
      try {
        const result = await requireClient().rpc("cancel_chat_request", {
          p_request: request.requestId,
          p_relationship: request.relationshipId,
        });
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
        if (state.status !== "running") clearPending(request, owner);
      } catch {
        /* keep the ID so retry can resolve the uncertain cancellation */
      }
    })();
  }, [cancelFrame, clearPending, updateStatus]);

  const reset = useCallback(() => {
    const request = pendingRef.current,
      owner = configRef.current.userId;
    if (request && owner) {
      void Promise.resolve(
        requireClient().rpc("cancel_chat_request", {
          p_request: request.requestId,
          p_relationship: request.relationshipId,
        }),
      ).catch(() => {});
      clearPending(request, owner);
    }
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    cancelFrame();
    targetRef.current = "";
    shownRef.current = 0;
    updateStatus("idle");
    setPendingText("");
    setStreamText("");
    setError("");
  }, [cancelFrame, clearPending, updateStatus]);

  const detach = useCallback(() => {
    ++runRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    cancelFrame();
    pendingRef.current = null;
    statusRef.current = "idle";
  }, [cancelFrame]);

  useLayoutEffect(() => {
    targetRef.current = "";
    shownRef.current = 0;
    updateStatus("idle");
    setPendingText("");
    setStreamText("");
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
    busy: status === "submitted" || status === "streaming",
    pendingText,
    streamText,
    error,
    send,
    stop,
    reset,
    retry: () =>
      pendingRef.current ? void run(pendingRef.current) : send(pendingText),
  };
}
