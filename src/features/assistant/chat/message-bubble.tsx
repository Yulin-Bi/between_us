import { memo, type ReactNode } from "react";
import { Markdown } from "./markdown";
import {
  AssistantDraftSlips,
  AssistantThoughtBlock,
  hasVisibleThought,
} from "./insight-panel";
import type { ChatInsight } from "../../../lib/agent-client";

/** 单条消息：用户 = 鼠尾草绿气泡右对齐；助手 = 暖纸色气泡左对齐（可附带思考溯源、草案卡或自定义内嵌卡片）。 */
export const MessageBubble = memo(function MessageBubble({
  messageId,
  role,
  content,
  pending,
  insight,
  relationshipId,
  draftsSuperseded = false,
  footer,
}: {
  messageId?: string;
  role: "user" | "assistant";
  content: string;
  pending?: boolean;
  insight?: ChatInsight;
  relationshipId?: string;
  draftsSuperseded?: boolean;
  footer?: ReactNode;
}) {
  const showThought = role === "assistant" && hasVisibleThought(insight);
  const showDrafts =
    role === "assistant" && !!insight && insight.draftActions.length > 0;
  return (
    <article
      className={`chat-message chat-${role}${pending ? " is-pending" : ""}${
        showThought ? " has-thought" : ""
      }`}
    >
      {showThought && insight && <AssistantThoughtBlock insight={insight} />}
      <div className="chat-bubble">
        <Markdown text={content} />
        {showDrafts && insight && (
          <AssistantDraftSlips
            drafts={insight.draftActions}
            messageId={messageId}
            draftStates={insight.draftStates}
            relationshipId={relationshipId}
            superseded={draftsSuperseded}
          />
        )}
        {footer}
      </div>
    </article>
  );
});
