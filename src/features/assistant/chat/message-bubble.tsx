import { memo } from "react";
import { Markdown } from "./markdown";

/** 单条消息：用户 = 鼠尾草绿气泡右对齐；Mango = 暖纸色气泡左对齐。 */
export const MessageBubble = memo(function MessageBubble({
  role,
  content,
  pending,
}: {
  role: "user" | "assistant";
  content: string;
  pending?: boolean;
}) {
  return (
    <article
      className={`chat-message chat-${role}${pending ? " is-pending" : ""}`}
    >
      <div className="chat-bubble">
        <Markdown text={content} />
      </div>
    </article>
  );
});
