import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Icon } from "../../../components/ui/icons";
import { InlineSpinner } from "../../../components/ui/loading";
import { ownedRpc } from "../../../lib/api";
import { useApp } from "../../../app/provider";
import { sessionGuard } from "../../../lib/session-boundary";
import { prepareCardDraft } from "../../cards/chat-draft";
import type { ChatInsight, DraftAction, ToolCallTrace } from "../../../lib/agent-client";

function cleanDraftText(text: string, singleLine = false): string {
  const normalized = (text || "")
    .replace(/\\r\\n|\\n/g, "\n")
    .replace(/\\t/g, " ")
    .replace(/\r\n/g, "\n");
  if (singleLine) return normalized.replace(/\s+/g, " ").trim();
  return normalized.replace(/\n{3,}/g, "\n\n").trim();
}

function sourceName(trace: ToolCallTrace) {
  switch (trace.tool) {
    case "read_my_memos":
      return trace.kind === "todo" ? "待办" : trace.kind === "memo" ? "备忘" : "备忘与待办";
    case "read_my_emotions":
      return "情绪记录";
    case "read_shared_agreements":
      return "共同约定";
    case "recall_my_memories":
      return "长期记忆";
    default:
      return "";
  }
}

function sourceResult(trace: ToolCallTrace) {
  if (trace.outcome === "budget") return "达到本轮资料上限";
  if (trace.mode === "count" || trace.mode === "days") {
    if (trace.total === undefined) return "已统计";
    return `共 ${trace.total} ${trace.mode === "days" ? "天" : "条"}`;
  }
  if (trace.outcome === "empty" || (trace.count === 0 && (trace.mode || trace.tool === "recall_my_memories")))
    return trace.page && trace.page > 1 ? "本页无记录" : "未找到匹配记录";
  // The old count=0 can also mean a successful aggregate with no rows returned.
  return trace.count ? `返回 ${trace.count} 条` : "已查询";
}

function sourceScope(t: ToolCallTrace) {
  const parts: string[] = [];
  if (t.tool === "recall_my_memories") {
    if (t.personalCount !== undefined && t.sharedCount !== undefined && t.personalCount + t.sharedCount === t.count) {
      if (t.personalCount > 0) parts.push(`个人 ${t.personalCount} 条`);
      if (t.sharedCount > 0) parts.push(`共同 ${t.sharedCount} 条`);
    }
  } else {
    if (t.startDate || t.endDate || t.mode === "days") {
      const field = t.dateField === "due" ? "截止日" : t.dateField === "completed" ? "完成日" : "创建日";
      const dates = t.startDate === t.endDate ? t.startDate
        : t.startDate && t.endDate ? `${t.startDate} 至 ${t.endDate}`
          : t.startDate ? `${t.startDate} 起` : `截至 ${t.endDate}`;
      parts.push(dates ? `${field} ${dates}` : `按${field}统计`);
    }
    if (t.status) {
      const label = t.status === "overdue" ? "已逾期且未完成" : t.status === "done" ? "已完成" : "未完成";
      parts.push(t.tool === "read_shared_agreements"
        ? t.status === "done" ? "查询时双方均已完成" : "查询时尚未共同完成"
        : label);
    }
    if (t.mood) parts.push(t.mood === "distress" ? "疲倦、哭泣、纠结、生气、愤怒、CPU烧了、做错事" : t.mood);
    if (t.keyword) parts.push("已按关键词筛选");
    if (t.mode === "days") parts.push("按北京时间去重");
    if (t.page && (t.page > 1 || t.hasMore)) {
      const size = t.limit ? `，每页 ${t.limit} 条` : "";
      parts.push(`第 ${t.page} 页${size}`);
    }
    if (t.hasMore) parts.push("还有下一页");
  }
  if (t.truncated) parts.push("内容有节选");
  return parts.join(" · ");
}

export function hasVisibleThought(insight?: ChatInsight) {
  return !!insight?.toolCalls.some(sourceName);
}

/** Show actual lookups in order, without claiming that a hit informed the answer. */
export function AssistantThoughtBlock({ insight }: { insight: ChatInsight }) {
  const traces = insight.toolCalls.filter(sourceName);
  if (!traces.length) return null;
  const beforeUpdate = insight.toolCalls.some((t) => t.tool === "draft_update_todo")
    && traces.some((t) => t.tool === "read_my_memos" && t.kind !== "memo");
  const labels = [...new Set(traces.map(sourceName))];
  const names = labels.length <= 2 ? labels.join("、") : `${labels.slice(0, 2).join("、")}等 ${labels.length} 类`;
  const summary = traces.length === 1
    ? `${labels[0]} · ${sourceResult(traces[0])}`
    : `${traces.length} 次查询 · ${names}`;

  return (
    <details className="chat-thought">
      <summary>
        <span className="chat-thought-dot" aria-hidden="true" />
        <span className="chat-thought-label">{beforeUpdate && "待办修改前 · "}{summary}</span>
        <span className="chat-thought-chevron" aria-hidden="true">
          <Icon name="next" size={16} />
        </span>
      </summary>
      <div className="chat-thought-trace">
        <ol className="chat-source-list" aria-label="本次查询记录">
          {traces.map((trace, index) => {
            const scope = sourceScope(trace);
            return (
              <li key={index} className="chat-source-entry">
                <div className="chat-source-heading">
                  <span className="chat-source-name">{sourceName(trace)}</span>
                  <span className="chat-source-result">{sourceResult(trace)}</span>
                </div>
                {scope && <div className="chat-source-scope">{scope}</div>}
              </li>
            );
          })}
        </ol>
        <span className="chat-source-note">查询结果供回答参考，未必全部采用。</span>
      </div>
    </details>
  );
}

export function isVisibleDraft(
  draft: DraftAction,
  relationshipId?: string,
): boolean {
  return (
    draft.kind === "todo" ||
    draft.kind === "todo_update" ||
    draft.kind === "todo_complete" ||
    draft.kind === "memo" ||
    !!relationshipId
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
  const { user } = useApp();
  const cache = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(initialState === "saved");
  const [error, setError] = useState("");
  const shared = draft.kind === "wish_card" || draft.kind === "invitation";
  const invite = draft.kind === "invitation";
  const todoUpdate = draft.kind === "todo_update";
  const todoComplete = draft.kind === "todo_complete";
  const memo = draft.kind === "memo";
  const markDone = draft.done !== false;
  const title = cleanDraftText(draft.title, true);
  const memoBody = cleanDraftText(draft.title, false);
  const detail = cleanDraftText(draft.detail, false);
  const detailSingleLine = detail ? cleanDraftText(draft.detail, true) : "";
  const titleStem = title.replace(/…$/, "");
  const memoBodyOnly =
    memo &&
    (!detail ||
      !title ||
      detailSingleLine === title ||
      (titleStem.length > 0 && detailSingleLine.startsWith(titleStem)));
  const todoCompleteDetailDistinct =
    todoComplete && !!detail && detailSingleLine !== title;
  const previousTitle = draft.previousTitle ? cleanDraftText(draft.previousTitle, true) : "";
  const dueDate = draft.dueDate || null;
  const previousDueDate = draft.previousDueDate || null;
  const displayDueDate = dueDate || (todoComplete ? previousDueDate : null);

  const resolveDraft = async (
    action: "todo" | "todo_update" | "todo_complete" | "memo" | "dismiss",
  ) => {
    const current = sessionGuard(user);
    if (busy || saved || !current()) return;
    if (!messageId || messageId.startsWith("local-")) {
      setError("消息尚未保存，请刷新后重试");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const { data, error: rpcError } = await ownedRpc(
        user,
        "resolve_agent_draft",
        { p_message: messageId, p_index: index, p_action: action },
      );
      if (!current()) return;
      const expected = action === "dismiss" ? "dismissed" : "saved";
      if (rpcError || data?.state !== expected) {
        const msg = rpcError?.message || "";
        if (msg.includes("STALE_CONTEXT")) {
          setError(
            action === "todo_update" || action === "todo_complete"
              ? "原待办已变动或消息已失效，请重新查一下再改"
              : "记录状态已变动，请刷新后重试",
          );
          return;
        }
        throw Error("确认失败");
      }
      if (action === "dismiss") {
        onDismiss();
      } else {
        setSaved(true);
        const invalidationKeys =
          action === "memo"
            ? ["personal-items", "personal-items-days", "life-calendar"]
            : [
                "personal-items",
                "personal-items-days",
                "personal-items-done-count",
                "due-todos",
                "life-calendar",
              ];
        for (const key of invalidationKeys) {
          void cache.invalidateQueries({ queryKey: [key] });
        }
      }
    } catch {
      if (current()) setError("未能确认草案状态，请刷新后重试");
    } finally {
      if (current()) {
        void cache.invalidateQueries({ queryKey: ["chat-messages"] });
        setBusy(false);
      }
    }
  };

  if (saved || initialState === "saved") {
    const savedTag = invite
      ? "已发送小邀请"
      : shared
        ? "已送出心意卡"
        : memo
          ? "已存入个人随记"
          : todoComplete
            ? "已更新待办状态"
            : todoUpdate
              ? "已更新待办"
              : "已加入待办";
    const savedTitle = title || cleanDraftText(draft.detail, true);
    return (
      <div className="chat-draft-slip is-saved" role="status">
        <span className="chat-draft-tag">
          <Icon name="check" size={16} /> {savedTag}
        </span>
        {savedTitle && <span className="chat-draft-title">{savedTitle}</span>}
        {todoComplete ? (
          <span className="chat-draft-due">
            {markDone ? "已完成" : "已恢复待办"}
          </span>
        ) : (
          !shared && !memo && dueDate && (
            <span className="chat-draft-due">截止 {dueDate}</span>
          )
        )}
      </div>
    );
  }

  const pendingTag = invite
    ? "小邀请草案"
    : shared
      ? "心意卡草案"
      : memo
        ? "随记草案"
        : todoComplete
          ? "待办状态更新"
          : todoUpdate
            ? "修改待办草案"
            : "待办草案";
  const confirmAction = memo
    ? "memo"
    : todoComplete
      ? "todo_complete"
      : todoUpdate
        ? "todo_update"
        : "todo";
  const confirmLabel = memo
    ? "保存随记"
    : todoComplete
      ? markDone
        ? "确认标为已完成"
        : "确认恢复待办"
      : todoUpdate
        ? "确认修改"
        : "+ 加入待办";
  const dismissLabel = memo
    ? "先不保存"
    : todoComplete
      ? "先不改"
      : "暂不需要";

  return (
    <div className="chat-draft-slip" role="region" aria-label="行动草案">
      <div className="chat-draft-head">
        <span className="chat-draft-tag">{pendingTag}</span>
        {!todoUpdate && !memoBodyOnly && title && (
          <span className="chat-draft-title">{title}</span>
        )}
        {!shared && !todoUpdate && !memo && displayDueDate && (
          <span className="chat-draft-due">截止 {displayDueDate}</span>
        )}
      </div>
      {memoBodyOnly && (detail || memoBody) && (
        <p className="chat-draft-body">{detail || memoBody}</p>
      )}
      {todoUpdate && (
        <div className="chat-draft-diff">
          <div className="chat-draft-diff-row is-old">
            <span className="chat-draft-diff-label">原待办</span>
            <span className="chat-draft-diff-text">{previousTitle}</span>
            {previousDueDate && (
              <span className="chat-draft-due is-muted">截止 {previousDueDate}</span>
            )}
          </div>
          <div className="chat-draft-diff-row is-new">
            <span className="chat-draft-diff-label">修改为</span>
            <span className="chat-draft-diff-text">{title}</span>
            {dueDate ? (
              <span className="chat-draft-due">截止 {dueDate}</span>
            ) : previousDueDate ? (
              <span className="chat-draft-due is-muted">取消截止日</span>
            ) : null}
          </div>
        </div>
      )}
      {detail &&
        !memoBodyOnly &&
        (!todoComplete || todoCompleteDetailDistinct) && (
          <p className="chat-draft-detail">{detail}</p>
        )}
      <div className="chat-draft-footer">
        {shared && relationshipId ? (
          <button
            type="button"
            className="chat-draft-confirm"
            disabled={busy || !messageId || messageId.startsWith("local-")}
            onClick={() => {
              if (!messageId) return;
              const kind = invite ? "invitation" : "message";
              const state = prepareCardDraft(cache, user, relationshipId, kind, {
                content: detail || title, sourceMessageId: messageId, draftIndex: index,
              });
              if (state) navigate(`/spaces/${relationshipId}/cards/new/${kind}`, { state });
            }}
          >
            {invite ? "编辑小邀请" : "去写心意卡"}
          </button>
        ) : (
          <button
            type="button"
            className={`chat-draft-confirm${busy ? " is-loading" : ""}`}
            disabled={busy}
            aria-busy={busy || undefined}
            onClick={() => void resolveDraft(confirmAction)}
          >
            <span className="chat-draft-confirm-label">{confirmLabel}</span>
            {busy && <InlineSpinner size="sm" />}
          </button>
        )}
        <button
          type="button"
          className="chat-draft-dismiss"
          disabled={busy}
          onClick={() => void resolveDraft("dismiss")}
        >
          {dismissLabel}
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
        isVisibleDraft(draft, relationshipId),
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

/** 复用助手气泡内嵌便签式确认卡（支持自定义文案、采用回调与已采用回执态）。 */
export function ChatDraftCard({
  tag,
  savedTag = "已采用",
  body,
  confirmLabel,
  saved = false,
  ariaLabel = "行动草案",
  onConfirm,
}: {
  tag: string;
  savedTag?: string;
  body: string;
  confirmLabel: string;
  saved?: boolean;
  ariaLabel?: string;
  onConfirm: () => void;
}) {
  return (
    <div className="chat-draft-list">
      {saved ? (
        <div className="chat-draft-slip is-saved is-multiline" role="status">
          <span className="chat-draft-tag">
            <Icon name="check" size={14} /> {savedTag}
          </span>
          <p className="chat-draft-body">{body}</p>
        </div>
      ) : (
        <div className="chat-draft-slip" role="region" aria-label={ariaLabel}>
          <div className="chat-draft-head">
            <span className="chat-draft-tag">{tag}</span>
          </div>
          <p className="chat-draft-body">{body}</p>
          <div className="chat-draft-footer">
            <button
              type="button"
              className="chat-draft-confirm"
              onClick={onConfirm}
            >
              {confirmLabel}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
