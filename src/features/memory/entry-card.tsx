import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import type { MemoryConflictKind, MemoryItem } from "../../lib/memory/types";
import type { SharedMemoryItem } from "./shared-service";

export const memoryTypeLabels: Record<string, string> = {
  preference: "偏好",
  goal: "近期关注",
  episode: "生活经历",
  pattern: "习惯与模式",
  shared_fact: "共同经历",
};

export const conflictKindLabels: Record<MemoryConflictKind, string> = {
  temporal_correction: "偏好更新",
  factual_conflict: "内容冲突",
  both_valid_different_scope: "不同场景下可同时保留",
  complementary: "补充细化",
};

export function conflictKindLabel(kind?: string | null): string | null {
  if (!kind) return null;
  return conflictKindLabels[kind as MemoryConflictKind] ?? null;
}

export function memoryLabel(item: MemoryItem | SharedMemoryItem, shared: boolean) {
  if (shared) return "相处模式";
  if ("context_tag" in item && item.context_tag === "chat")
    return item.chat_space ? `私人对话 · ${item.chat_space}` : "私人对话";
  return memoryTypeLabels[item.type];
}

export function memoryState(
  item: MemoryItem | SharedMemoryItem,
  shared = false,
) {
  if (!shared && "context_tag" in item && item.context_tag === "chat")
    return "已记住";
  if (item.confirmation_state === "confirmed")
    return shared ? "双方已确认" : "已确认";
  return shared
    ? "confirmed_by_me" in item && item.confirmed_by_me
      ? "等待对方确认"
      : "待双方确认"
    : "待确认";
}

export function memoryStateTone(
  item: MemoryItem | SharedMemoryItem,
  shared = false,
  archived = false,
): "confirmed" | "waiting" | "pending" | "archived" {
  if (archived) return "archived";
  if (item.confirmation_state === "confirmed") return "confirmed";
  if (shared && "confirmed_by_me" in item && item.confirmed_by_me)
    return "waiting";
  return "pending";
}

export function MemoryEntryCard({
  item,
  to,
  shared = false,
  archived = false,
}: {
  item: MemoryItem | SharedMemoryItem;
  to: string;
  shared?: boolean;
  archived?: boolean;
}) {
  const tone = memoryStateTone(item, shared, archived);
  const pendingConflict =
    !shared &&
    !archived &&
    item.confirmation_state !== "confirmed" &&
    "related_memory" in item &&
    Boolean(item.related_memory);
  const badge =
    pendingConflict && "conflict_kind" in item
      ? conflictKindLabel(item.conflict_kind)
      : null;
  const relatedEdited =
    pendingConflict &&
    "related_user_authored" in item &&
    item.related_user_authored === true;

  return (
    <Link className="d1-mem-card memory-entry-card" to={to}>
      <div className="d1-mem-card-top">
        <span className="d1-mem-type">
          {memoryLabel(item, shared)}
        </span>
        <span className="d1-mem-card-right">
          <span className={`d1-mem-pill is-${tone}`}>
            {archived ? "已归档" : memoryState(item, shared)}
          </span>
          <Icon name="next" size={15} />
        </span>
      </div>
      <p className="d1-mem-card-text">{item.content}</p>
      {(badge || relatedEdited) && (
        <div className="d1-mem-card-meta">
          {badge && <span className="d1-mem-conflict-badge">{badge}</span>}
          {relatedEdited && (
            <span className="d1-mem-conflict-caution">旧记忆由你手动编辑过</span>
          )}
        </div>
      )}
    </Link>
  );
}
