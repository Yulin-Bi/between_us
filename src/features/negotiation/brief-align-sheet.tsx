import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../../components/ui/icons";
import { SheetModal } from "../../components/ui/sheet-modal";
import { ChatComposer } from "../assistant/chat/chat-composer";
import { ChatDraftCard } from "../assistant/chat/insight-panel";
import { LiveStreamingBubble } from "../assistant/chat/live-streaming-bubble";
import { MessageBubble } from "../assistant/chat/message-bubble";

export type AlignChatTurn = {
  id: string;
  role: "user" | "assistant";
  content: string;
  draft?: string | null;
  needsPublicRequest?: boolean;
};

type Props = {
  open: boolean;
  topic?: string;
  brief: string;
  adoptedDraft?: string;
  turns: AlignChatTurn[];
  waiting: boolean;
  streamText: string;
  streamFinalized: boolean;
  streamKey: string;
  onRevealDone: () => void;
  error: string;
  stoppedNotice?: string;
  needsPublicRequest?: boolean;
  canSendMore: boolean;
  onClose: () => void;
  onSend: (text: string) => void;
  onRetry: () => void;
  onStop: () => void;
  onAdopt: (draft: string) => void;
};

const QUICK_CHIPS = ["语气更温和", "再简短一点", "把条件说清楚"] as const;

export function BriefAlignSheet({
  open,
  topic,
  brief,
  adoptedDraft,
  turns,
  waiting,
  streamText,
  streamFinalized,
  streamKey,
  onRevealDone,
  error,
  stoppedNotice = "",
  needsPublicRequest = false,
  canSendMore,
  onClose,
  onSend,
  onRetry,
  onStop,
  onAdopt,
}: Props) {
  const [input, setInput] = useState("");
  const listRef = useRef<HTMLElement | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  const hasDraft = turns.some((t) => t.role === "assistant" && !!t.draft?.trim());
  const showLiveStream = waiting && !!streamText;

  const scrollToBottom = useCallback(() => {
    const node = endRef.current;
    const scroller = node?.closest<HTMLElement>(".d1-sheet-body");
    if (scroller) scroller.scrollTop = scroller.scrollHeight;
    else node?.scrollIntoView({ block: "end" });
  }, []);

  useEffect(() => {
    if (!open) return;
    const raf = window.requestAnimationFrame(scrollToBottom);
    return () => window.cancelAnimationFrame(raf);
  }, [open, turns.length, waiting, streamText, error, stoppedNotice, scrollToBottom]);

  const sendInput = (raw: string) => {
    const text = raw.trim();
    if (!text || waiting || !canSendMore) return;
    setInput("");
    onSend(text);
  };

  const sendChip = (chip: string) => {
    if (waiting || !canSendMore) return;
    onSend(chip);
  };

  const footer = (
    <div className="d1-align-footer">
      {hasDraft && canSendMore && (
        <div className="d1-align-chips" aria-label="快捷调整建议">
          {QUICK_CHIPS.map((chip) => (
            <button
              key={chip}
              type="button"
              className="d1-align-chip"
              disabled={waiting}
              onClick={() => sendChip(chip)}
            >
              {chip}
            </button>
          ))}
        </div>
      )}
      <ChatComposer
        value={input}
        onChange={setInput}
        onSend={sendInput}
        onStop={onStop}
        busy={waiting}
        disabled={!canSendMore}
        ariaLabel="说说想怎么调整"
        placeholder={
          !canSendMore
            ? "本轮对话已较长，可采用上方草稿或收起后微调"
            : needsPublicRequest
              ? "写一句你愿意和对方商量的具体安排…"
              : "说说想怎么改，或补充你的想法…"
        }
        maxLength={1200}
        statusKind={waiting ? "think" : "idle"}
        statusLabel={waiting ? (showLiveStream ? "正在回复…" : "正在整理表达…") : ""}
        statusOpen={waiting}
        onSpringFrame={scrollToBottom}
      />
    </div>
  );

  return (
    <SheetModal
      open={open}
      onClose={onClose}
      variant="sheet"
      title="整理表达"
      subtitle={topic ? `议题：${topic}` : "多轮对话打磨，满意后再采用"}
      className="d1-align-sheet"
      bodyClassName="d1-align-sheet-body"
      footer={footer}
    >
      <p className="d1-align-privacy-note">
        <Icon name="lock" size={12} />
        <span>临时对话，不会写入日常聊天，对方也看不到。</span>
      </p>

      <details className="d1-brief-ref d1-align-orig-ref">
        <summary>
          <span className="d1-brief-ref-label">
            <Icon name="scroll" size={14} />
            <span>对照我的原稿</span>
          </span>
          <Icon name="next" size={13} className="d1-brief-chevron" />
        </summary>
        <p className="brief-copy d1-brief-ref-body">{brief}</p>
      </details>

      <div className="d1-align-chat chat-stream-page d1-assistant-page">
        <section
          ref={listRef}
          className="chat-history d1-chat-history d1-align-history"
          role="log"
          aria-label="表达整理对话"
          aria-live="polite"
          aria-busy={waiting}
        >
          {turns.map((turn) => {
            const draftText = turn.role === "assistant" ? turn.draft?.trim() || "" : "";
            const isAdopted =
              !!draftText &&
              adoptedDraft !== undefined &&
              adoptedDraft.trim() === draftText;
            return (
              <MessageBubble
                key={turn.id}
                role={turn.role}
                content={turn.content}
                footer={
                  draftText ? (
                    <ChatDraftCard
                      tag="建议表达稿"
                      savedTag="已采用"
                      body={draftText}
                      confirmLabel="采用这版表达"
                      saved={isAdopted}
                      ariaLabel="建议表达稿"
                      onConfirm={() => onAdopt(draftText)}
                    />
                  ) : undefined
                }
              />
            );
          })}

          {showLiveStream && (
            <LiveStreamingBubble
              key={streamKey}
              text={streamText}
              finalized={streamFinalized}
              containerRef={listRef}
              onFrameGrow={scrollToBottom}
              onRevealDone={onRevealDone}
            />
          )}

          {error && !waiting && (
            <div className="chat-notice is-error" role="alert">
              <span>{error}</span>
              <button type="button" className="text-action" onClick={onRetry}>
                重试
              </button>
              <button type="button" className="text-action" onClick={onClose}>
                收起，自己改
              </button>
            </div>
          )}

          {!error && stoppedNotice && !waiting && (
            <div className="chat-notice" role="status">
              <span>{stoppedNotice}</span>
              <button type="button" className="text-action" onClick={onRetry}>
                重试
              </button>
              <button type="button" className="text-action" onClick={onClose}>
                收起，自己改
              </button>
            </div>
          )}

          <div ref={endRef} />
        </section>
      </div>
    </SheetModal>
  );
}
