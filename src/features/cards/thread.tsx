import { useState } from "react";
import { useWishReplies } from "./service";
import { Button } from "../../components/ui/button";

/**
 * 卡片的一次性回复区：接收方可回复一句，展示在卡片左下角。
 * 已有回复时只展示，不再提供输入。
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
  if (replies.error) return null;
  const reply = (replies.data ?? [])[0];
  if (reply)
    return (
      <div className="wish-reply-display">
        <p>{reply.content}</p>
      </div>
    );
  if (!isRecipient || replies.isLoading || !open) return null;
  return (
    <form
      className="wish-reply-form"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!text.trim()) return;
        setError("");
        try {
          await onSend(text.trim());
        } catch (err) {
          setError(err instanceof Error ? err.message : "回复失败");
        }
      }}
    >
      <div className="wish-reply-row">
        <textarea
          aria-label="回复心里话"
          autoFocus
          maxLength={600}
          rows={1}
          value={text}
          placeholder="回复一句…"
          onChange={(e) => setText(e.target.value)}
        />
        <Button disabled={busy || !text.trim()}>回复</Button>
      </div>
      <Button
        type="button"
        variant="ghost"
        className="wish-reply-cancel"
        disabled={busy}
        onClick={onClose}
      >
        取消
      </Button>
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
      onClick={onClick}
    >
      回复
    </button>
  );
}
