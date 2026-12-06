import { useEffect, useRef } from "react";
import { Icon } from "../../../components/ui/icons";
import { Loading } from "../../../components/ui/loading";
import {
  threadTitle,
  threadWhen,
  type ChatThread,
} from "./threads";

export function ChatHistorySheet({
  open,
  threads,
  activeThreadId,
  loading,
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
  error: string;
  deletingId: string | null;
  deletingAll: boolean;
  onClose: () => void;
  onNew: () => void;
  onSelect: (threadId: string) => void;
  onDelete: (threadId: string) => void;
  onDeleteAll: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const busy = !!deletingId || deletingAll;

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (open && !node.open) node.showModal();
    if (!open && node.open) node.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className="native-sheet chat-history-sheet"
      aria-labelledby="chat-history-title"
      aria-busy={busy}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="chat-sheet-head">
        <div>
          <span className="chat-sheet-kicker">私人助手</span>
          <h2 id="chat-history-title">会话记录</h2>
        </div>
        <button
          type="button"
          className="icon-button chat-sheet-close"
          aria-label="关闭会话记录"
          onClick={onClose}
        >
          <Icon name="close" size={20} />
        </button>
      </div>

      <button
        type="button"
        className="chat-thread-new"
        disabled={busy}
        onClick={() => {
          onNew();
          onClose();
        }}
      >
        <Icon name="plus" size={16} weight="bold" /> 开始新对话
      </button>

      {error && (
        <p className="chat-sheet-error" role="alert">
          {error}
        </p>
      )}

      <div className="chat-sheet-body">
        {loading ? (
          <Loading label="正在读取会话记录" />
        ) : threads.length === 0 ? (
          <p className="chat-thread-empty">
            还没有会话。
            <br />
            现在开始一段新的对话吧。
          </p>
        ) : (
          <ul className="chat-thread-list">
            {threads.map((thread) => {
              const active = thread.thread_id === activeThreadId;
              const title = threadTitle(thread);
              return (
                <li
                  key={thread.thread_id}
                  className={`chat-thread-row${active ? " is-active" : ""}`}
                >
                  <button
                    type="button"
                    className="chat-thread-open"
                    aria-current={active ? "true" : undefined}
                    onClick={() => {
                      onSelect(thread.thread_id);
                      onClose();
                    }}
                  >
                    <span className="chat-thread-title">{title}</span>
                    <span className="chat-thread-meta">
                      {threadWhen(thread.created_at)} · {thread.message_count} 条
                    </span>
                  </button>
                  <button
                    type="button"
                    className="chat-thread-delete"
                    aria-label={`删除会话：${title}`}
                    disabled={busy}
                    onClick={() => onDelete(thread.thread_id)}
                  >
                    {deletingId === thread.thread_id ? (
                      <Loading compact label="正在删除会话" />
                    ) : (
                      <Icon name="trash" size={16} />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {threads.length > 0 && (
        <div className="chat-sheet-foot">
          <small>仅你可见 · 删除后不可恢复</small>
          <button
            type="button"
            className="text-action chat-sheet-danger"
            disabled={busy}
            onClick={onDeleteAll}
          >
            {deletingAll ? "正在删除…" : "删除全部"}
          </button>
        </div>
      )}
    </dialog>
  );
}
