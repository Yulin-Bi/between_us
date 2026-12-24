import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { z } from "zod";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { invokeStream } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
import { useStreamingReveal } from "../assistant/chat/use-streaming-reveal";
import { BriefAlignSheet, type AlignChatTurn } from "./brief-align-sheet";
import { DraftSharing, type ShareKind } from "./brief-sharing";

const alignmentResult = z.object({
  reply: z.string().trim().min(1).max(1200),
  draft: z.string().trim().max(2000).nullable().optional(),
  needsPublicRequest: z.boolean().optional(),
  referenceContext: z.boolean().optional(),
});

type AlignmentResult = z.infer<typeof alignmentResult>;

const MAX_ALIGN_MESSAGES = 24;

export type DraftEdit = {
  referenceContext?: boolean;
  text: string;
  confirmed?: string;
  share: ShareKind;
};

type EditorProps = DraftEdit & {
  user: string | null;
  negotiationId: string;
  topic?: string;
  version: number;
  revision?: string;
  name: string;
  shareable: boolean;
  busy: boolean;
  conflict: boolean;
  savedBrief: string;
  onEdit: (edit: DraftEdit) => void;
  resolveDraft: (keepLocal: boolean) => void;
  run: (action: string, body: Record<string, unknown>) => Promise<void>;
};

function toWireMessages(turns: AlignChatTurn[]) {
  return turns.slice(-MAX_ALIGN_MESSAGES).map((t) => {
    const content =
      t.role === "assistant" && t.draft?.trim()
        ? `${t.content}\n\n建议表达稿：${t.draft.trim()}`.slice(0, 2000)
        : t.content.slice(0, 2000);
    return { role: t.role, content };
  });
}

// The parent keys this component by account, topic, version and draft revision.
// Ephemeral alignment turns live only in this editor, never in space chat or DB.
export function BriefEditor({
  user,
  negotiationId,
  topic,
  version,
  revision,
  referenceContext,
  text,
  confirmed,
  name,
  share,
  shareable,
  busy,
  conflict,
  savedBrief,
  onEdit,
  resolveDraft,
  run,
}: EditorProps) {
  const pending = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const alignedBriefRef = useRef("");
  const lastRequestTurnsRef = useRef<AlignChatTurn[] | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [turns, setTurns] = useState<AlignChatTurn[]>([]);
  const [waiting, setWaiting] = useState(false);
  const [sheetError, setSheetError] = useState("");
  const reveal = useStreamingReveal<AlignmentResult>();
  const { clear: clearReveal, detach: detachReveal } = reveal;
  const reviewing = confirmed !== undefined;
  const disabled = busy || conflict || waiting;
  const brief = (confirmed ?? text).trim();
  const original = text.trim();
  const canSubmit = !!brief && !!original && !disabled;
  const kind = shareable && !conflict ? share : "private";

  const change = (next: string, revised?: string, allowed = referenceContext) => {
    onEdit({ text: next, confirmed: revised, share: "private", referenceContext: allowed });
  };

  useLayoutEffect(
    () => () => {
      pending.current++;
      abortRef.current?.abort();
      abortRef.current = null;
      detachReveal();
    },
    [detachReveal],
  );

  // Close drawer and discard in-flight requests if a competing draft conflict appears.
  useEffect(() => {
    if (conflict) {
      pending.current++;
      abortRef.current?.abort();
      abortRef.current = null;
      clearReveal();
      setWaiting(false);
      setSheetOpen(false);
    }
  }, [conflict, clearReveal]);

  async function requestAlign(requestTurns: AlignChatTurn[], isInitial: boolean) {
    if (busy || conflict || waiting || !original) return;
    const current = sessionGuard(user);
    const attempt = ++pending.current;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    lastRequestTurnsRef.current = requestTurns;
    setSheetError("");
    reveal.begin();
    setWaiting(true);
    let animatingTail = false;
    try {
      const raw = await invokeStream<unknown>(
        "negotiation",
        {
          action: "align",
          negotiationId,
          version,
          briefRevision: revision ?? null,
          brief: original,
          messages: isInitial ? [] : toWireMessages(requestTurns),
          referenceContext: referenceContext ?? true,
          stream: true,
        },
        user,
        {
          signal: controller.signal,
          onDelta: (chunk) => {
            if (!current() || attempt !== pending.current) return;
            reveal.appendDelta(chunk);
          },
          onReset: () => {
            if (!current() || attempt !== pending.current) return;
            reveal.replaceText("");
          },
        },
      );
      if (!current() || attempt !== pending.current) return;
      const result = alignmentResult.parse(raw);
      const commitTurn = (parsed: AlignmentResult) => {
        if (!current() || attempt !== pending.current) return;
        if (parsed.referenceContext === false && referenceContext !== false) {
          change(text, confirmed, false);
        }
        setTurns((prev) => [
          ...prev,
          {
            id: crypto.randomUUID(),
            role: "assistant",
            content: parsed.reply,
            draft: parsed.draft?.trim() || null,
          },
        ]);
        setWaiting(false);
      };
      animatingTail = reveal.finalize(result, result.reply, commitTurn);
    } catch {
      if (current() && attempt === pending.current) {
        reveal.clear();
        setWaiting(false);
        if (!controller.signal.aborted) {
          setSheetError("这次没能整理好，可以重试，也可以收起弹窗自己整理后提交。");
        }
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      if (current() && attempt === pending.current && !animatingTail) {
        setWaiting(false);
      }
    }
  }

  function openAlignSheet() {
    if (disabled || !original) return;
    // Pin the active local revision in the parent so cross-device updates raise a conflict cleanly.
    change(text, confirmed);
    setSheetOpen(true);
    setSheetError("");
    if (turns.length === 0 || alignedBriefRef.current !== original) {
      alignedBriefRef.current = original;
      const opening: AlignChatTurn[] = [
        { id: crypto.randomUUID(), role: "user", content: original },
      ];
      setTurns(opening);
      void requestAlign(opening, true);
    }
  }

  function sendFollowup(followup: string) {
    if (busy || conflict || waiting || !original) return;
    const nextTurns: AlignChatTurn[] = [
      ...turns,
      { id: crypto.randomUUID(), role: "user", content: followup },
    ];
    setTurns(nextTurns);
    void requestAlign(nextTurns, false);
  }

  function retryLast() {
    const last = lastRequestTurnsRef.current;
    if (!last || waiting) return;
    const isInitial =
      last.length === 1 && last[0].role === "user" && last[0].content === original;
    void requestAlign(last, isInitial);
  }

  function stopWaiting() {
    if (reveal.flushPending()) return;
    pending.current++;
    abortRef.current?.abort();
    abortRef.current = null;
    reveal.clear();
    setWaiting(false);
  }

  function adoptDraft(draftText: string) {
    change(text, draftText);
    setSheetOpen(false);
  }

  return (
    <div className="form brief-editor">
      {reviewing && (
        <details className="d1-brief-ref">
          <summary>
            <span className="d1-brief-ref-label">
              <Icon name="scroll" size={14} />
              <span>对照我的原稿</span>
            </span>
            <Icon name="next" size={13} className="d1-brief-chevron" />
          </summary>
          <p className="brief-copy d1-brief-ref-body">{text}</p>
        </details>
      )}
      {!reviewing ? (
        <div className="d1-brief-composer">
          <textarea
            aria-label="我的想法"
            rows={5}
            maxLength={2000}
            value={text}
            disabled={busy || waiting}
            readOnly={conflict}
            onChange={(e) => change(e.target.value)}
            placeholder="写下你最在意的部分或期望的安排……"
          />
          <div className="d1-brief-composer-bar">
            <button
              type="button"
              className="d1-brief-ai-btn"
              disabled={disabled || !original}
              onClick={openAlignSheet}
            >
              <Icon name="agent" size={14} weight="duotone" />
              <span>让 Mango 帮我整理</span>
            </button>
            <button
              type="button"
              className="d1-brief-ghost-btn"
              disabled={disabled || !original}
              onClick={() => change(text, text)}
            >
              自己整理
            </button>
          </div>
        </div>
      ) : (
        <div className="d1-brief-composer is-confirmed">
          <div className="d1-brief-field-head d1-brief-field-head-row">
            <span className="d1-brief-field-head-left">
              <span className="d1-brief-field-dot" aria-hidden="true" />
              <span>我的确认稿</span>
            </span>
            <button
              type="button"
              className="d1-brief-switch-chip"
              disabled={disabled || !original}
              onClick={openAlignSheet}
            >
              <Icon name="agent" size={12} weight="duotone" />
              <span>继续让 Mango 调整</span>
            </button>
          </div>
          <textarea
            aria-label="我的确认稿"
            rows={4}
            maxLength={2000}
            value={confirmed}
            disabled={busy || waiting}
            readOnly={conflict}
            onChange={(e) => change(text, e.target.value)}
          />
        </div>
      )}

      {conflict && (
        <div className="d1-brief-conflict">
          <p className="d1-brief-conflict-title" role="alert">
            另一处更新了草稿，请选择保留哪一份。
          </p>
          <details className="d1-brief-ref is-nested">
            <summary>
              <span className="d1-brief-ref-label">
                <Icon name="scroll" size={14} />
                <span>查看另一处草稿</span>
              </span>
              <Icon name="next" size={13} className="d1-brief-chevron" />
            </summary>
            <p className="brief-copy d1-brief-ref-body">{savedBrief}</p>
          </details>
          <div className="d1-step-btn-row is-compact">
            <Button
              type="button"
              variant="outline"
              className="d1-step-outline-btn"
              onClick={() => resolveDraft(false)}
            >
              使用另一处草稿
            </Button>
            <Button
              type="button"
              className="d1-step-primary-btn"
              onClick={() => resolveDraft(true)}
            >
              保留本机输入
            </Button>
          </div>
        </div>
      )}

      <p className="d1-brief-followup-q">
        Mango 会参考本轮原稿和确认稿生成建议。对方只看到你主动分享的稿件。
      </p>

      <DraftSharing
        name={name}
        kind={kind}
        disabled={!canSubmit || !shareable}
        texts={{ confirmed: brief, original }}
        choose={(next) => onEdit({ text, confirmed, share: next, referenceContext })}
      />

      <div className="d1-step-btn-row">
        {reviewing ? (
          <Button
            type="button"
            variant="outline"
            className="d1-step-outline-btn"
            disabled={disabled}
            onClick={() => change(text)}
          >
            改用原稿
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline"
            className="d1-step-outline-btn"
            disabled={disabled || !original}
            onClick={() => void run("draft", { brief: text })}
          >
            保存草稿
          </Button>
        )}
        <Button
          type="button"
          className="d1-step-primary-btn"
          disabled={!canSubmit}
          onClick={() =>
            void run("approve", {
              brief,
              originalBrief: original,
              referenceOriginal: true,
              referenceContext,
              consent: true,
              shareWithPeer: kind !== "private",
              shareOriginal: kind === "original",
            })
          }
        >
          {reviewing ? "确认并提交" : "提交想法"}
        </Button>
      </div>

      <BriefAlignSheet
        open={sheetOpen}
        topic={topic}
        brief={original}
        adoptedDraft={confirmed}
        turns={turns}
        waiting={waiting}
        streamText={reveal.streamText}
        streamFinalized={reveal.streamFinalized}
        streamKey={`align-${reveal.streamKey}`}
        onRevealDone={reveal.completeReveal}
        error={sheetError}
        canSendMore={turns.length < MAX_ALIGN_MESSAGES}
        onClose={() => {
          if (waiting) stopWaiting();
          setSheetOpen(false);
        }}
        onSend={sendFollowup}
        onRetry={retryLast}
        onStop={stopWaiting}
        onAdopt={adoptDraft}
      />
    </div>
  );
}
