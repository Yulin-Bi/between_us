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
  onRefresh?: () => void;
  run: (action: string, body: Record<string, unknown>) => Promise<void>;
};

export function toWireMessages(turns: AlignChatTurn[]) {
  const sliced = turns.slice(-MAX_ALIGN_MESSAGES);
  const wire: { role: "user" | "assistant"; content: string }[] = [];
  for (const t of sliced) {
    const content =
      t.role === "assistant" && t.draft?.trim()
        ? `${t.content}\n\n建议表达稿：${t.draft.trim()}`.slice(0, 2000)
        : t.content.slice(0, 2000);
    if (wire.length > 0 && wire[wire.length - 1].role === t.role) {
      wire[wire.length - 1] = { role: t.role, content };
    } else {
      wire.push({ role: t.role, content });
    }
  }
  return wire;
}

export function sanitizeAlignTurnsForFollowup(
  turns: AlignChatTurn[],
  followup: string,
  newId: string,
): AlignChatTurn[] {
  const base =
    turns.length > 0 && turns[turns.length - 1].role === "user"
      ? turns.slice(0, -1)
      : turns;
  return [...base, { id: newId, role: "user", content: followup }];
}

export function classifyAlignError(err: unknown): {
  message: string;
  shouldRefresh: boolean;
} {
  const raw = err instanceof Error ? err.message.trim() : "";
  if (
    /\b(STALE_CONTEXT|CONFLICT)\b/i.test(raw) ||
    raw.includes("想法或参考资料已变") ||
    raw.includes("状态已变化")
  ) {
    const message =
      raw.includes("想法或参考资料已变")
        ? "想法或参考资料已变，请重新整理。"
        : "草稿或参考资料已有更新，已为你刷新，请核对后重试。";
    return { message, shouldRefresh: true };
  }
  if (/\bALIGN_IN_PROGRESS\b/i.test(raw) || raw.includes("正在整理")) {
    return { message: "正在整理，请稍等。", shouldRefresh: false };
  }
  if (/\bALIGNMENT_OUTPUT_INVALID\b/i.test(raw) || raw.includes("没有通过核对")) {
    return {
      message: "整理稿没有通过核对，原稿仍在，可自行调整或重试。",
      shouldRefresh: false,
    };
  }
  if (/\bAI_BUSY\b/i.test(raw) || raw.includes("繁忙")) {
    return {
      message: raw.includes("AI 服务繁忙") ? "AI 服务繁忙，请稍后重试。" : "Mango 现在有点忙，请稍后重试。",
      shouldRefresh: false,
    };
  }
  if (/\bAI_TIMEOUT\b/i.test(raw) || raw.includes("超时")) {
    return {
      message: "整理超时了，可以点击重试，也可以收起后自己修改。",
      shouldRefresh: false,
    };
  }
  if (
    /\bRATE_LIMITED\b/i.test(raw) ||
    raw.includes("过于频繁") ||
    raw.includes("额度")
  ) {
    return {
      message: "当前操作较频繁或今日额度已用完，可以稍后重试，也可以收起弹窗自己整理后提交。",
      shouldRefresh: false,
    };
  }
  if (raw.includes("账号已切换")) {
    return { message: "账号已切换，请重新操作。", shouldRefresh: false };
  }
  return {
    message: "这次没能整理好，可以重试，也可以收起弹窗自己整理后提交。",
    shouldRefresh: false,
  };
}

export type AlignOpenDecision =
  | { kind: "fresh"; brief: string }
  | { kind: "retrigger_initial"; brief: string }
  | { kind: "show_retry" }
  | { kind: "resume" };

export function resolveAlignOpenAction(input: {
  reviewing: boolean;
  original: string;
  confirmed?: string;
  turns: AlignChatTurn[];
  alignedBrief: string;
  lastAdoptedDraft: string;
}): AlignOpenDecision {
  const { reviewing, original, confirmed, turns, alignedBrief, lastAdoptedDraft } = input;
  const confirmedTrim = confirmed?.trim() ?? "";

  if (reviewing && confirmedTrim) {
    if (lastAdoptedDraft) {
      if (confirmedTrim !== lastAdoptedDraft) {
        return { kind: "fresh", brief: confirmedTrim };
      }
    } else if (turns.length === 0 || alignedBrief !== confirmedTrim) {
      return { kind: "fresh", brief: confirmedTrim };
    }
  } else if (turns.length === 0 || alignedBrief !== original) {
    return { kind: "fresh", brief: original };
  }

  if (turns.length === 1 && turns[0].role === "user") {
    return { kind: "retrigger_initial", brief: alignedBrief || original };
  }
  if (turns.length > 1 && turns[turns.length - 1].role === "user") {
    return { kind: "show_retry" };
  }
  return { kind: "resume" };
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
  onRefresh,
  run,
}: EditorProps) {
  const pending = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const alignedBriefRef = useRef("");
  const lastAdoptedDraftRef = useRef("");
  const lastRequestTurnsRef = useRef<AlignChatTurn[] | null>(null);
  const lastRequestIsInitialRef = useRef(true);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [turns, setTurns] = useState<AlignChatTurn[]>([]);
  const [waiting, setWaiting] = useState(false);
  const [sheetError, setSheetError] = useState("");
  const [stoppedNotice, setStoppedNotice] = useState("");
  const reveal = useStreamingReveal<AlignmentResult>();
  const { clear: clearReveal, detach: detachReveal } = reveal;
  const reviewing = confirmed !== undefined;
  const disabled = busy || conflict || waiting;
  const brief = (confirmed ?? text).trim();
  const original = text.trim();
  const allowContext = referenceContext ?? true;
  const canSubmit = !!brief && !!original && !disabled;
  const kind = shareable && !conflict ? share : "private";
  const latestAssistant = [...turns].reverse().find((t) => t.role === "assistant");
  const needsPublicRequest = latestAssistant?.needsPublicRequest === true;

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

  async function requestAlign(
    requestTurns: AlignChatTurn[],
    isInitial: boolean,
    briefOverride?: string,
  ) {
    const activeBrief = (briefOverride ?? alignedBriefRef.current) || original;
    if (busy || conflict || waiting || !activeBrief) return;
    const current = sessionGuard(user);
    const attempt = ++pending.current;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    lastRequestTurnsRef.current = requestTurns;
    lastRequestIsInitialRef.current = isInitial;
    setSheetError("");
    setStoppedNotice("");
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
          brief: activeBrief,
          messages: isInitial ? [] : toWireMessages(requestTurns),
          referenceContext: allowContext,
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
            needsPublicRequest: parsed.needsPublicRequest === true,
          },
        ]);
        setWaiting(false);
      };
      animatingTail = reveal.finalize(result, result.reply, commitTurn);
    } catch (err) {
      if (current() && attempt === pending.current) {
        reveal.clear();
        setWaiting(false);
        if (!controller.signal.aborted) {
          const { message, shouldRefresh } = classifyAlignError(err);
          setSheetError(message);
          if (shouldRefresh) onRefresh?.();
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
    setStoppedNotice("");
    const decision = resolveAlignOpenAction({
      reviewing,
      original,
      confirmed,
      turns,
      alignedBrief: alignedBriefRef.current,
      lastAdoptedDraft: lastAdoptedDraftRef.current,
    });
    if (decision.kind === "fresh") {
      alignedBriefRef.current = decision.brief;
      lastAdoptedDraftRef.current = "";
      const opening: AlignChatTurn[] = [
        { id: crypto.randomUUID(), role: "user", content: decision.brief },
      ];
      setTurns(opening);
      void requestAlign(opening, true, decision.brief);
    } else if (decision.kind === "retrigger_initial") {
      void requestAlign(turns, true, decision.brief);
    } else if (decision.kind === "show_retry") {
      lastRequestTurnsRef.current = turns;
      lastRequestIsInitialRef.current = false;
      setStoppedNotice("上次调整尚未完成，点击重试继续，或直接发送新的调整要求。");
    }
  }

  function sendFollowup(followup: string) {
    if (busy || conflict || waiting || !original) return;
    const nextTurns = sanitizeAlignTurnsForFollowup(
      turns,
      followup,
      crypto.randomUUID(),
    );
    setTurns(nextTurns);
    void requestAlign(nextTurns, false, alignedBriefRef.current || original);
  }

  function retryLast() {
    const last =
      lastRequestTurnsRef.current ??
      (turns.length > 0 && turns[turns.length - 1].role === "user" ? turns : null);
    if (!last || waiting) return;
    const activeBrief = alignedBriefRef.current || original;
    const isInitial =
      lastRequestIsInitialRef.current &&
      last.length === 1 &&
      last[0].role === "user" &&
      last[0].content === activeBrief;
    void requestAlign(last, isInitial, activeBrief);
  }

  function stopWaiting(showNotice = true) {
    if (reveal.flushPending()) return;
    pending.current++;
    abortRef.current?.abort();
    abortRef.current = null;
    reveal.clear();
    setWaiting(false);
    if (showNotice) {
      setStoppedNotice("已暂停本次整理，可以点击重试继续，也可以补充说明后发送。");
    }
  }

  function adoptDraft(draftText: string) {
    lastAdoptedDraftRef.current = draftText.trim();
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

      <div className="d1-brief-share-card">
        <div className="d1-brief-share-bar">
          <span className="d1-brief-share-label">
            参考我的偏好与近期记录（默认开启）
          </span>
          <div className="d1-brief-share-controls">
            <button
              type="button"
              role="switch"
              aria-checked={allowContext}
              aria-label="参考我的偏好与近期记录（默认开启）"
              className={`d1-ios-switch is-sm${allowContext ? " is-on" : ""}`}
              disabled={disabled}
              onClick={() =>
                onEdit({
                  text,
                  confirmed,
                  share,
                  referenceContext: !allowContext,
                })
              }
            >
              <span className="d1-ios-switch-thumb" />
            </button>
          </div>
        </div>
      </div>

      <DraftSharing
        name={name}
        kind={kind}
        disabled={!canSubmit || !shareable}
        texts={{ confirmed: brief, original }}
        choose={(next) =>
          onEdit({ text, confirmed, share: next, referenceContext: allowContext })
        }
      />

      <div className="d1-step-btn-row">
        <Button
          type="button"
          variant="outline"
          className="d1-step-outline-btn"
          disabled={disabled || !brief}
          onClick={() => void run("draft", { brief: reviewing ? confirmed : text })}
        >
          保存草稿
        </Button>
        <Button
          type="button"
          className="d1-step-primary-btn"
          disabled={!canSubmit}
          onClick={() =>
            void run("approve", {
              brief,
              originalBrief: original,
              referenceOriginal: true,
              referenceContext: allowContext,
              consent: true,
              shareWithPeer: kind !== "private",
              shareOriginal: kind === "original",
            })
          }
        >
          {reviewing ? "确认并提交" : "提交想法"}
        </Button>
      </div>
      {reviewing && (
        <div style={{ display: "flex", justifyContent: "center" }}>
          <button
            type="button"
            className="text-action"
            disabled={disabled}
            onClick={() => change(text)}
          >
            改用原稿
          </button>
        </div>
      )}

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
        stoppedNotice={stoppedNotice}
        needsPublicRequest={needsPublicRequest}
        canSendMore={turns.length < MAX_ALIGN_MESSAGES}
        onClose={() => {
          if (waiting) stopWaiting(false);
          setSheetOpen(false);
        }}
        onSend={sendFollowup}
        onRetry={retryLast}
        onStop={() => stopWaiting(true)}
        onAdopt={adoptDraft}
      />
    </div>
  );
}
