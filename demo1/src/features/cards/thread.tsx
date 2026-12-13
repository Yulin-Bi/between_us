import { useEffect, useRef, useState } from "react";
import { useWishReplies } from "./service";

/**
 * 卡片的一次性回复区：
 * - 已有回复时展示紧凑回信气泡；
 * - 编辑态采用单行圆角胶囊输入框 +「发送」按钮，无「取消」按钮，点击外部区域或按 Esc 自动收起。
 */
export function CardReply({
  cardId,
  isRecipient,
  onSend,
  busy,
  open,
  onClose,
}: {
  cardId: string;
  isRecipient: boolean;
  onSend: (content: string) => Promise<void>;
  busy: boolean;
  open: boolean;
  onClose: () => void;
}) {
  const replies = useWishReplies(cardId);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const formRef = useRef<HTMLFormElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: globalThis.PointerEvent) => {
      const target = e.target as Node | null;
      if (formRef.current && target && !formRef.current.contains(target)) {
        onClose();
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    // 下一帧再监听，避免打开回复栏的那次点击立即触发外部关闭
    const raf = window.requestAnimationFrame(() => {
      document.addEventListener("pointerdown", onPointerDown, true);
      window.addEventListener("keydown", onKeyDown);
    });
    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  if (replies.error) return null;
  const reply = (replies.data ?? [])[0];
  if (reply)
    return (
      <div className="d1-heart-reply-display">
        <span>回复</span>
        <p>{reply.content}</p>
      </div>
    );
  if (!isRecipient || replies.isLoading || !open) return null;
  return (
    <form
      ref={formRef}
      className="d1-inline-reply"
      onClick={(e) => e.stopPropagation()}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!text.trim()) return;
        setError("");
        try {
          await onSend(text.trim());
          setText("");
          onClose();
        } catch (err) {
          setError(err instanceof Error ? err.message : "回复失败");
        }
      }}
    >
      <div className="d1-inline-reply-bar">
        <input
          type="text"
          aria-label="回复心里话"
          autoFocus
          maxLength={600}
          value={text}
          placeholder="写一句回复……"
          onChange={(e) => setText(e.target.value)}
        />
        <button
          type="submit"
          className="d1-inline-reply-send"
          disabled={busy || !text.trim()}
        >
          发送
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}

export function CardReplyAction({
  cardId,
  isRecipient,
  busy,
  open,
  onClick,
}: {
  cardId: string;
  isRecipient: boolean;
  busy: boolean;
  open: boolean;
  onClick: () => void;
}) {
  const replies = useWishReplies(cardId);
  if (
    !isRecipient ||
    replies.isLoading ||
    replies.isError ||
    replies.data?.length ||
    open
  )
    return null;
  return (
    <button
      type="button"
      className="wish-header-action"
      disabled={busy}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
    >
      回复
    </button>
  );
}
