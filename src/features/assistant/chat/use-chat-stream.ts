import { useCallback, useEffect, useRef, useState } from "react";
import { requireClient } from "../../../lib/api";

const AGENT_URL = `${import.meta.env.VITE_SUPABASE_URL}/functions/v1/personal-agent`;
const FIRST_TOKEN_TIMEOUT = 22000;

/** idle 空闲 | submitted 已提交等首字 | streaming 流式中 | error 失败 | stopped 用户停止 */
export type ChatStatus =
  | "idle"
  | "submitted"
  | "streaming"
  | "error"
  | "stopped";
type StreamEvent =
  | { type: "delta"; text: string }
  | { type: "done"; threadId: string }
  | { type: "error"; code: string };
export type ChatFinish = {
  threadId: string;
  answer: string;
  message: string;
};

/**
 * 私人助手流式会话状态机。
 *
 * - 发送后立即进入 submitted（乐观消息由调用方渲染 pendingText）；
 * - SSE 逐帧解析（容忍 CRLF、坏帧与跨包 UTF-8）；
 * - 文本按约 45 字/秒平滑显示，积压时自动加速；请求结束后 220ms 内补齐，
 *   避免模型突然吐完一大段、界面瞬间“跳”出整段文字；
 * - runRef 竞态守卫：旧请求的回调不得覆盖新一轮状态；
 * - AbortController 支持停止生成与组件卸载清理；
 * - 失败/停止保留已经显示的部分，不把用户刚看到的内容瞬间清空。
 */
export function useChatStream(config: {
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
  const abortReasonRef = useRef<"stop" | "timeout" | "reset" | "unmount" | null>(
    null,
  );
  const configRef = useRef(config);
  configRef.current = config;

  const targetRef = useRef("");
  const shownRef = useRef(0);
  const rafRef = useRef(0);
  const lastPaintRef = useRef(0);
  const flushRef = useRef(false);
  const idleTimerRef = useRef<number | undefined>(undefined);

  const updateStatus = useCallback((next: ChatStatus) => {
    statusRef.current = next;
    setStatus(next);
  }, []);

  const cancelFrame = useCallback(() => {
    if (rafRef.current) cancelAnimationFrame(rafRef.current);
    rafRef.current = 0;
  }, []);

  const clearIdleTimer = useCallback(() => {
    if (idleTimerRef.current !== undefined)
      window.clearTimeout(idleTimerRef.current);
    idleTimerRef.current = undefined;
  }, []);

  useEffect(
    () => () => {
      runRef.current++;
      abortReasonRef.current = "unmount";
      abortRef.current?.abort();
      cancelFrame();
      clearIdleTimer();
    },
    [cancelFrame, clearIdleTimer],
  );

  const send = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      if (
        statusRef.current === "submitted" ||
        statusRef.current === "streaming"
      )
        return;

      abortRef.current?.abort(); // 旧流立即作废
      cancelFrame();
      clearIdleTimer();
      const run = ++runRef.current;
      const controller = new AbortController();
      abortRef.current = controller;
      abortReasonRef.current = null;
      targetRef.current = "";
      shownRef.current = 0;
      lastPaintRef.current = performance.now();
      flushRef.current = false;
      const alive = () => run === runRef.current;

      updateStatus("submitted");
      setPendingText(trimmed);
      setStreamText("");
      setError("");

      let firstToken = false;
      let finished = false;
      let finishedThread = "";

      const paintProgress = () => {
        rafRef.current = 0;
        if (!alive()) return;
        const target = targetRef.current;
        const remaining = target.length - shownRef.current;
        if (remaining <= 0) return;
        const now = performance.now();
        const elapsed = Math.min(90, now - (lastPaintRef.current || now));
        if (elapsed < 30) {
          rafRef.current = requestAnimationFrame(paintProgress);
          return;
        }
        lastPaintRef.current = now;
        // 基准约 45 字/秒；积压超过 90 字时按比例追帧，避免落后太多。
        let step = Math.max(
          1,
          Math.floor(elapsed * (flushRef.current ? 0.9 : 0.048)),
        );
        if (remaining > 90)
          step = Math.max(step, Math.ceil(remaining * 0.09));
        step = Math.min(step, remaining);
        let end = shownRef.current + step;
        const code = target.charCodeAt(end - 1);
        if (code >= 0xd800 && code <= 0xdbff) end = Math.max(shownRef.current + 1, end - 1);
        shownRef.current = end;
        setStreamText(target.slice(0, end));
        if (shownRef.current < targetRef.current.length)
          rafRef.current = requestAnimationFrame(paintProgress);
      };
      const schedulePaint = () => {
        if (!rafRef.current) rafRef.current = requestAnimationFrame(paintProgress);
      };

      const fail = (message: string) => {
        if (!alive()) return;
        cancelFrame();
        clearIdleTimer();
        // 保留已经到达的文本，只把状态切到失败；重试时可以重新生成。
        flushRef.current = true;
        shownRef.current = targetRef.current.length;
        setStreamText(targetRef.current);
        setError(message);
        updateStatus("error");
      };

      try {
        const session = (await requireClient().auth.getSession()).data.session;
        if (!alive()) return;
        if (!session) throw Error("登录已过期，请重新登录");
        if (!firstToken) {
          idleTimerRef.current = window.setTimeout(() => {
            if (!alive() || firstToken) return;
            abortReasonRef.current = "timeout";
            controller.abort();
          }, FIRST_TOKEN_TIMEOUT);
        }
        const res = await fetch(AGENT_URL, {
          method: "POST",
          signal: controller.signal,
          headers: {
            "Content-Type": "application/json",
            apikey: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
            Authorization: `Bearer ${session.access_token}`,
          },
          body: JSON.stringify({
            relationshipId: configRef.current.relationshipId,
            threadId: configRef.current.threadId,
            message: trimmed,
            consent: true,
          }),
        });
        if (!alive()) return;
        if (!res.ok || !res.body) {
          const payload = (await res
            .json()
            .catch(() => null)) as { message?: string } | null;
          throw Error(payload?.message ?? "发送失败，请稍后重试");
        }
        updateStatus("streaming");
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!finished) {
          const { done, value } = await reader.read();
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
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trimStart())
              .join("\n")
              .trim();
            if (!data) continue;
            let event: StreamEvent;
            try {
              event = JSON.parse(data) as StreamEvent;
            } catch {
              continue; // 坏帧跳过，不中断整条流
            }
            if (!alive()) {
              void reader.cancel().catch(() => {});
              return;
            }
            if (event.type === "delta" && event.text) {
              if (!firstToken) {
                firstToken = true;
                clearIdleTimer();
              }
              targetRef.current += event.text;
              schedulePaint();
            } else if (event.type === "done") {
              if (!event.threadId) throw Error("回复没有正确保存，请重试");
              finished = true;
              finishedThread = event.threadId;
              break;
            } else if (event.type === "error") {
              throw Error(
                event.code === "RATE_LIMITED"
                  ? "今日额度已用完或请求过于频繁"
                  : "回复中断了，可以再试一次",
              );
            }
          }
        }
        clearIdleTimer();
        if (!alive()) return;
        if (!finished) throw Error("连接中断，可以重试");
        if (!targetRef.current.trim())
          throw Error("这次没有收到内容，请再试一次");

        // 让剩余文字自然补齐；最多等 220ms，之后直接落定。
        flushRef.current = true;
        const settleAt = performance.now();
        while (
          shownRef.current < targetRef.current.length &&
          performance.now() - settleAt < 220
        ) {
          await new Promise((resolve) => window.setTimeout(resolve, 16));
        }
        if (!alive()) return;
        cancelFrame();
        shownRef.current = targetRef.current.length;
        setStreamText(targetRef.current);
        const answer = targetRef.current;
        try {
          configRef.current.onFinish({
            threadId: finishedThread,
            answer,
            message: trimmed,
          });
        } catch {
          /* 缓存写入失败不应让已经收到的回复消失 */
        }
        updateStatus("idle");
        setPendingText("");
        setStreamText("");
        targetRef.current = "";
        shownRef.current = 0;
        flushRef.current = false;
        abortRef.current = null;
        void reader.cancel().catch(() => {});
      } catch (e) {
        if (!alive()) return;
        clearIdleTimer();
        if (controller.signal.aborted) {
          cancelFrame();
          abortRef.current = null;
          if (abortReasonRef.current === "timeout") {
            fail("狗猫这次没有回应，请检查网络后再试");
            return;
          }
          if (abortReasonRef.current === "stop") {
            // 用户主动停止：保留已经收到的部分，由输入条旁的操作重新生成。
            flushRef.current = true;
            shownRef.current = targetRef.current.length;
            setStreamText(targetRef.current);
            updateStatus("stopped");
            return;
          }
          return;
        }
        fail(e instanceof Error ? e.message : "发送失败");
      }
    },
    [cancelFrame, clearIdleTimer, updateStatus],
  );

  const stop = useCallback(() => {
    if (
      statusRef.current !== "submitted" &&
      statusRef.current !== "streaming"
    )
      return;
    abortReasonRef.current = "stop";
    abortRef.current?.abort();
  }, []);

  /** 丢弃未保存的待处理/停止状态（原文由调用方取回输入框）。 */
  const reset = useCallback(() => {
    runRef.current++;
    abortReasonRef.current = "reset";
    abortRef.current?.abort();
    abortRef.current = null;
    cancelFrame();
    clearIdleTimer();
    targetRef.current = "";
    shownRef.current = 0;
    flushRef.current = false;
    updateStatus("idle");
    setPendingText("");
    setStreamText("");
    setError("");
  }, [cancelFrame, clearIdleTimer, updateStatus]);

  return {
    status,
    busy: status === "submitted" || status === "streaming",
    pendingText,
    streamText,
    error,
    send,
    stop,
    reset,
  };
}
