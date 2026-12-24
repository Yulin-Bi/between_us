import { useCallback, useRef, useState } from "react";

type PendingCommit<T> = {
  payload: T;
  onCommit: (payload: T) => void;
};

/**
 * 私人助手与协商整理弹窗共用的 LiveStreamingBubble 逐词浮出状态机：
 * - 管理 `streamText`、`streamFinalized`、`streamKey` 与尾段播完回调；
 * - 在 `prefers-reduced-motion: reduce` 或空文本时立即落定，不阻塞交互；
 * - 用户点击停止或关闭时，若服务端已完成，则立即提交完整结果而不丢内容。
 */
export function useStreamingReveal<T>() {
  const [streamText, setStreamText] = useState("");
  const [streamFinalized, setStreamFinalized] = useState(false);
  const [streamKey, setStreamKey] = useState(0);
  const textRef = useRef("");
  const pendingRef = useRef<PendingCommit<T> | null>(null);

  const clear = useCallback((preserveText = false) => {
    pendingRef.current = null;
    setStreamFinalized(false);
    if (!preserveText) {
      textRef.current = "";
      setStreamText("");
    }
  }, []);

  const begin = useCallback(() => {
    pendingRef.current = null;
    textRef.current = "";
    setStreamText("");
    setStreamFinalized(false);
    setStreamKey((k) => k + 1);
  }, []);

  const appendDelta = useCallback((chunk: string) => {
    if (!chunk) return;
    textRef.current += chunk;
    setStreamText(textRef.current);
  }, []);

  const replaceText = useCallback((text: string) => {
    textRef.current = text;
    setStreamText(text);
    if (!text) {
      setStreamFinalized(false);
      setStreamKey((k) => k + 1);
    }
  }, []);

  const flushPending = useCallback(() => {
    const pending = pendingRef.current;
    if (!pending) return false;
    pendingRef.current = null;
    textRef.current = "";
    setStreamFinalized(false);
    setStreamText("");
    pending.onCommit(pending.payload);
    return true;
  }, []);

  const finalize = useCallback(
    (payload: T, finalText: string, onCommit: (payload: T) => void) => {
      const reduce =
        typeof window !== "undefined" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (!finalText.trim() || reduce) {
        pendingRef.current = null;
        textRef.current = "";
        setStreamFinalized(false);
        setStreamText("");
        onCommit(payload);
        return false;
      }
      pendingRef.current = { payload, onCommit };
      textRef.current = finalText;
      setStreamText(finalText);
      setStreamFinalized(true);
      return true;
    },
    [],
  );

  const completeReveal = useCallback(() => {
    flushPending();
  }, [flushPending]);

  const detach = useCallback(() => {
    pendingRef.current = null;
    textRef.current = "";
  }, []);

  return {
    streamText,
    streamFinalized,
    streamKey,
    textRef,
    begin,
    appendDelta,
    replaceText,
    finalize,
    completeReveal,
    flushPending,
    clear,
    detach,
  };
}
