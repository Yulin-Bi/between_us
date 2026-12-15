import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Icon } from "../../../components/ui/icons";
import { InlineSpinner } from "../../../components/ui/loading";
import { requireClient } from "../../../lib/api";
import type { ChatInsight, DraftAction } from "../../../lib/agent-client";

const domainLabels: Record<string, string> = {
  personal_inferred: "个人画像",
  personal_ltm: "长期记忆",
  shared_fact: "共同记忆",
  shared_ltm: "共同记忆",
};

const toolLabels: Record<string, string> = {
  read_my_memos: "近期备忘",
  read_my_emotions: "情绪记录",
  read_shared_agreements: "共同约定",
  draft_action_suggestion: "行动草案",
};

function cleanDraftText(text: string, singleLine = false): string {
  const normalized = (text || "")
    .replace(/\\r\\n|\\n/g, "\n")
    .replace(/\\t/g, " ")
    .replace(/\r\n/g, "\n");
  if (singleLine) return normalized.replace(/\s+/g, " ").trim();
  return normalized.replace(/\n{3,}/g, "\n\n").trim();
}

const fixedPreferencePrefixes = [
  "希望被关心的方式：",
  "分歧时的沟通偏好：",
  "喜欢的建议语气：",
  "不喜欢的提醒方式：",
  "近期关注的目标：",
];

function isDynamicMemory(m: { domain: string; content: string }): boolean {
  if (m.domain === "personal_preference") return false;
  const text = m.content.trim();
  return !fixedPreferencePrefixes.some((prefix) => text.startsWith(prefix));
}

function activeRecalledMemories(insight: ChatInsight) {
  const invoked = insight.toolCalls.some(
    (t) => t.tool === "recall_my_memories",
  );
  if (!invoked) return [];
  return insight.recalledMemories.filter(isDynamicMemory);
}

export function hasVisibleThought(insight?: ChatInsight): boolean {
  if (!insight) return false;
  const dynamicMemCount = activeRecalledMemories(insight).length;
  const consultedToolCount = insight.toolCalls.filter(
    (t) =>
      t.tool !== "draft_action_suggestion" && t.tool !== "recall_my_memories",
  ).length;
  return dynamicMemCount > 0 || consultedToolCount > 0;
}

/** 气泡左上角默认折叠的思考与参考来源（仅主动调用记忆或查阅工具时才显示，克制不打扰）。 */
export function AssistantThoughtBlock({ insight }: { insight: ChatInsight }) {
  const dynamicMemories = activeRecalledMemories(insight);
  const memCount = dynamicMemories.length;
  const consultedTools = insight.toolCalls
    .filter(
      (t) =>
        t.tool !== "draft_action_suggestion" && t.tool !== "recall_my_memories",
    )
    .map((t) => toolLabels[t.tool] ?? t.tool);
  const uniqueTools = [...new Set(consultedTools)];

  if (memCount === 0 && uniqueTools.length === 0) return null;

  const summaryParts: string[] = [];
  if (memCount > 0) summaryParts.push(`已参考 ${memCount} 条记忆`);
  if (uniqueTools.length > 0)
    summaryParts.push(`查阅 ${uniqueTools.join("、")}`);

  return (
    <details className="chat-thought">
      <summary>
        <span className="chat-thought-dot" aria-hidden="true" />
        <span className="chat-thought-label">{summaryParts.join(" · ")}</span>
        <span className="chat-thought-chevron" aria-hidden="true">
          <Icon name="next" size={16} />
        </span>
      </summary>
      <div className="chat-thought-trace">
        {uniqueTools.length > 0 && (
          <p className="chat-thought-line">
            <span className="chat-thought-key">查阅记录</span>
            <span>{uniqueTools.join(" · ")}</span>
          </p>
        )}
        {memCount > 0 && (
          <div className="chat-thought-list">
            <span className="chat-thought-key">参考记忆</span>
            <ul>
              {dynamicMemories.slice(0, 5).map((m) => (
                <li key={`${m.id}-${m.domain}`}>
                  <em>{domainLabels[m.domain] ?? "相关记忆"}</em>
                  <span>{m.content}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </details>
  );
}

function DraftSlip({
  draft,
  index,
  messageId,
  initialState,
  relationshipId,
  onDismiss,
}: {
  draft: DraftAction;
  index: number;
  messageId?: string;
  initialState?: "saved" | "dismissed";
  relationshipId?: string;
  onDismiss: () => void;
}) {
  const navigate = useNavigate();
  const cache = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(initialState === "saved");
  const [error, setError] = useState("");
  const title = cleanDraftText(draft.title, true);
  const detail = cleanDraftText(draft.detail, false);

  const resolveDraft = async (action: "todo" | "dismiss") => {
    if (busy || saved) return;
    if (!messageId || messageId.startsWith("local-")) {
      setError("消息尚未保存，请刷新后重试");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const { data, error: rpcError } = await requireClient().rpc(
        "resolve_agent_draft",
        { p_message: messageId, p_index: index, p_action: action },
      );
      const expected = action === "todo" ? "saved" : "dismissed";
      if (rpcError || data?.state !== expected) throw Error("确认失败");
      if (action === "todo") {
        setSaved(true);
        for (const key of ["personal-items", "personal-items-days", "life-calendar"]) {
          void cache.invalidateQueries({ queryKey: [key] });
        }
      } else {
        onDismiss();
      }
    } catch {
      setError("未能确认草案状态，请刷新后重试");
    } finally {
      void cache.invalidateQueries({ queryKey: ["chat-messages"] });
      setBusy(false);
    }
  };

  if (saved || initialState === "saved") {
    return (
      <div className="chat-draft-slip is-saved" role="status">
        <span className="chat-draft-tag">
          <Icon name="check" size={16} />{" "}
          {draft.kind === "wish_card" ? "已送出心意卡" : "已加入待办"}
        </span>
        <span className="chat-draft-title">{title}</span>
      </div>
    );
  }

  return (
    <div className="chat-draft-slip" role="region" aria-label="行动草案">
      <div className="chat-draft-head">
        <span className="chat-draft-tag">
          {draft.kind === "wish_card" ? "心意卡草案" : "待办草案"}
        </span>
        <span className="chat-draft-title">{title}</span>
      </div>
      {detail && <p className="chat-draft-detail">{detail}</p>}
      <div className="chat-draft-footer">
        {draft.kind === "wish_card" && relationshipId ? (
          <button
            type="button"
            className="chat-draft-confirm"
            disabled={busy || !messageId || messageId.startsWith("local-")}
            onClick={() =>
              navigate(`/spaces/${relationshipId}/cards/new/message`, {
                state: {
                  draftContent: detail || title,
                  draftTitle: title,
                  sourceMessageId: messageId,
                  draftIndex: index,
                },
              })
            }
          >
            去写心意卡
          </button>
        ) : (
          <button
            type="button"
            className={`chat-draft-confirm${busy ? " is-loading" : ""}`}
            disabled={busy}
            aria-busy={busy || undefined}
            onClick={() => void resolveDraft("todo")}
          >
            <span className="chat-draft-confirm-label">+ 加入待办</span>
            {busy && <InlineSpinner size="sm" />}
          </button>
        )}
        <button
          type="button"
          className="chat-draft-dismiss"
          disabled={busy}
          onClick={() => void resolveDraft("dismiss")}
        >
          暂不需要
        </button>
      </div>
      {error && (
        <p className="chat-draft-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** 嵌入在助手气泡底部的精致便签式草案确认区。
 *  一旦用户继续发出新消息（superseded=true），未点确认的旧草案默认视为丢弃不再展示；已保存的仍保留回执。 */
export function AssistantDraftSlips({
  drafts,
  messageId,
  draftStates,
  relationshipId,
  superseded = false,
}: {
  drafts: DraftAction[];
  messageId?: string;
  draftStates?: Record<string, "saved" | "dismissed">;
  relationshipId?: string;
  superseded?: boolean;
}) {
  const [dismissed, setDismissed] = useState<number[]>([]);
  const active = drafts
    .map((draft, index) => ({
      draft,
      index,
      state: draftStates?.[String(index)],
    }))
    .filter(
      ({ draft, index, state }) =>
        state !== "dismissed" &&
        !dismissed.includes(index) &&
        (!superseded || state === "saved") &&
        (draft.kind !== "wish_card" || !!relationshipId),
    );
  if (!active.length) return null;

  return (
    <div className="chat-draft-list">
      {active.map(({ draft, index, state }) => (
        <DraftSlip
          key={`${draft.kind}-${index}-${draft.title}`}
          draft={draft}
          index={index}
          messageId={messageId}
          initialState={state}
          relationshipId={relationshipId}
          onDismiss={() => setDismissed((prev) => [...prev, index])}
        />
      ))}
    </div>
  );
}
