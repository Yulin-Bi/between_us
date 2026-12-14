import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { Icon } from "../../../components/ui/icons";
import { Loading } from "../../../components/ui/loading";
import { threadTitle, threadWhen, type ChatThread } from "./threads";

/**
 * 历史对话弹窗（对齐 demo1 居中毛玻璃风格 + 保留单条删除、清空全部与加载状态）：
 * - 点击弹窗外遮罩或按 Esc / Android 返回手势均可退出；
 * - 删除中状态禁止误关弹窗。
 */
export function ChatHistorySheet({
  open,
  threads,
  activeThreadId,
  loading,
  more,
  fetching,
  onMore,
  error,
  deletingId,
  deletingAll,
  onClose,
  onNew,
  onSelect,
  onDelete,
  onDeleteAll,
}: {
  open: boolean;
  threads: ChatThread[];
  activeThreadId?: string;
  loading: boolean;
  more: boolean;
  fetching: boolean;
  onMore: () => void;
  error: string;
  deletingId: string | null;
  deletingAll: boolean;
  onClose: () => void;
  onNew: () => void;
  onSelect: (threadId: string) => void;
  onDelete: (threadId: string) => void;
  onDeleteAll: () => void;
}) {
  const busy = !!deletingId || deletingAll;
  const backdropDownRef = useRef(false);

  useEffect(() => {
    if (!open) return;
    backdropDownRef.current = false;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, busy, onClose]);

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div
      className="calendar-modal-backdrop"
      role="presentation"
      onPointerDown={(e) => {
        backdropDownRef.current = e.target === e.currentTarget;
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && backdropDownRef.current && !busy) {
          backdropDownRef.current = false;
          onClose();
        }
      }}
    >
      <div
        className="calendar-modal d1-history-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="chat-history-title"
        aria-busy={busy}
      >
        <header className="calendar-modal-head">
          <h3 id="chat-history-title">历史对话</h3>
          <div className="calendar-modal-actions">
            <button
              type="button"
              className="text-action"
              disabled={busy}
              onClick={() => {
                onNew();
                onClose();
              }}
            >
              + 新建
            </button>
            <button
              type="button"
              className="calendar-modal-close"
              aria-label="关闭历史对话"
              disabled={busy}
              onClick={onClose}
            >
              ×
            </button>
          </div>
        </header>

        {error && (
          <p className="d1-history-error" role="alert">
            {error}
          </p>
        )}

        <div className="d1-history-list">
          {loading ? (
            <Loading label="正在读取历史对话" />
          ) : threads.length === 0 ? (
            <p className="d1-history-empty">
              还没有历史对话，开始一段新的聊天吧。
            </p>
          ) : (
            threads.map((thread) => {
              const isCurrent = thread.thread_id === activeThreadId;
              const title = threadTitle(thread);
              const when = threadWhen(thread.created_at);
              const preview = (thread.last_message ?? "").replace(/\s+/g, " ").trim();
              const deleting = deletingId === thread.thread_id;
              return (
                <div
                  key={thread.thread_id}
                  className={`d1-history-item-row${isCurrent ? " is-current" : ""}`}
                >
                  <button
                    type="button"
                    className={`d1-history-item${isCurrent ? " is-current" : ""}`}
                    aria-current={isCurrent ? "true" : undefined}
                    disabled={busy}
                    onClick={() => {
                      onSelect(thread.thread_id);
                      onClose();
                    }}
                  >
                    <div className="d1-history-item-top">
                      <strong>{title}</strong>
                      <time>{when}</time>
                    </div>
                    <p>
                      {preview ||
                        (thread.message_count > 0
                          ? `共 ${thread.message_count} 条消息`
                          : "空白对话")}
                    </p>
                  </button>
                  <button
                    type="button"
                    className="d1-history-del"
                    aria-label={`删除对话「${title}」`}
                    title="删除这段对话"
                    disabled={busy}
                    onClick={() => onDelete(thread.thread_id)}
                  >
                    {deleting ? "…" : <Icon name="trash" size={15} />}
                  </button>
                </div>
              );
            })
          )}
          {more && (
            <button className="text-action" type="button" disabled={busy || fetching} onClick={onMore}>
              {fetching ? "正在读取…" : "加载更早的对话"}
            </button>
          )}
        </div>

        {threads.length > 0 && (
          <footer className="d1-history-foot">
            <button
              type="button"
              className="d1-history-clear-all"
              disabled={busy}
              onClick={onDeleteAll}
            >
              {deletingAll ? "正在清空…" : "清空全部历史对话"}
            </button>
          </footer>
        )}
      </div>
    </div>,
    document.body,
  );
}
