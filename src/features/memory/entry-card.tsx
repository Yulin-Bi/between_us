import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import type { MemoryItem } from "../../lib/memory/types";
import type { SharedMemoryItem } from "./shared-service";

export const memoryTypeLabels: Record<string, string> = {
  preference: "偏好",
  goal: "近期关注",
  episode: "生活经历",
  pattern: "习惯与模式",
  shared_fact: "共同经历",
};
export function memoryState(
  item: MemoryItem | SharedMemoryItem,
  shared = false,
) {
  if (item.confirmation_state === "confirmed")
    return shared ? "双方已确认" : "已确认";
  return shared
    ? "confirmed_by_me" in item && item.confirmed_by_me
      ? "等待对方确认"
      : "待双方确认"
    : "待确认";
}
export function MemoryEntryCard({
  item,
  to,
  shared = false,
  archived = false,
  hideType = false,
  busy = false,
  onQuickAction,
}: {
  item: MemoryItem | SharedMemoryItem;
  to: string;
  shared?: boolean;
  archived?: boolean;
  hideType?: boolean;
  busy?: boolean;
  onQuickAction?: (action: "confirm" | "archive") => void;
}) {
  const showQuickActions =
    !shared &&
    !archived &&
    item.confirmation_state !== "confirmed" &&
    !!onQuickAction;
  const linkBody = (
    <>
      <div className="memory-entry-meta">
        {!hideType && (
          <span>{shared ? "相处模式" : memoryTypeLabels[item.type]}</span>
        )}
        <span
          className={
            item.confirmation_state === "confirmed" ? "is-confirmed" : ""
          }
        >
          {archived ? "已归档" : memoryState(item, shared)}
        </span>
      </div>
      <div className="memory-entry-body">
        <p>{item.content}</p>
        <Icon name="next" size={16} />
      </div>
    </>
  );
  if (!showQuickActions) {
    return (
      <Link className="portrait-card memory-entry-card" to={to}>
        {linkBody}
      </Link>
    );
  }
  return (
    <article className="portrait-card memory-entry-card memory-entry-card-with-actions">
      <Link className="memory-entry-link" to={to}>
        {linkBody}
      </Link>
      <div className="memory-card-actions memory-entry-quick-actions">
        <button
          type="button"
          className="memory-primary-action"
          disabled={busy}
          onClick={() => onQuickAction("confirm")}
        >
          确认符合
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onQuickAction("archive")}
        >
          暂时忽略
        </button>
      </div>
    </article>
  );
}
