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
}: {
  cardId: string;
  isRecipient: boolean;
  onSend: (content: string) => Promise<void>;
  busy: boolean;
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
  if (!isRecipient) return null;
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
          maxLength={600}
          rows={1}
          value={text}
          placeholder="回复一句…"
          onChange={(e) => setText(e.target.value)}
        />
        <Button disabled={busy || !text.trim()}>回复</Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form>
  );
}
