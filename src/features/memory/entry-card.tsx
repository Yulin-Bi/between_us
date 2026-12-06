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
}: {
  item: MemoryItem | SharedMemoryItem;
  to: string;
  shared?: boolean;
  archived?: boolean;
  hideType?: boolean;
}) {
  return (
    <Link className="portrait-card memory-entry-card" to={to}>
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
    </Link>
  );
}
