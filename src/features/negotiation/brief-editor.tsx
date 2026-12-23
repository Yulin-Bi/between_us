import { useLayoutEffect, useRef, useState } from "react";
import { z } from "zod";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { InlineSpinner } from "../../components/ui/loading";
import { invoke } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
import { DraftSharing, type ShareKind } from "./brief-sharing";

const alignmentResult = z
  .object({
    draft: z.string().trim().max(2000),
    needsPublicRequest: z.boolean().optional(),
    question: z.string().trim().min(1).max(250).nullable(),
    contextUsed: z.boolean().optional(),
    referenceContext: z.boolean().optional(),
    contextHint: z.string().trim().nullish(),
  })
  .refine((r) => (r.needsPublicRequest ? !!r.question && !r.draft : !!r.draft));

export type DraftEdit = {
  referenceContext?: boolean;
  text: string;
  confirmed?: string;
  share: ShareKind;
};

type EditorProps = DraftEdit & {
  user: string | null;
  negotiationId: string;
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

// The parent keys this component by account, topic, version and draft revision.
// Questions and answers live only in this editor, never in a saved contribution.
export function BriefEditor({
  user,
  negotiationId,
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
  const [hint, setHint] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [message, setMessage] = useState("");
  const [question, setQuestion] = useState<string | null>(null);
  const [answer, setAnswer] = useState("");
  const reviewing = confirmed !== undefined;
  const disabled = busy || conflict || waiting;
  const brief = (confirmed ?? text).trim();
  const original = text.trim();
  const canSubmit = !!brief && !!original && !disabled && !question;
  const kind = shareable && !conflict ? share : "private";
  const change = (next: string, revised?: string, allowed = referenceContext) => {
    setMessage("");
    if (revised === undefined) setHint("");
    onEdit({ text: next, confirmed: revised, share: "private", referenceContext: allowed });
  };
  const clearQuestion = () => {
    setQuestion(null);
    setAnswer("");
  };
  useLayoutEffect(
    () => () => {
      pending.current++;
    },
    [],
  );

  async function align() {
    if (disabled || !original || (question && !answer.trim())) return;
    const current = sessionGuard(user);
    const attempt = ++pending.current;
    change(text, confirmed);
    setHint("");
    setWaiting(true);
    try {
      const raw = await invoke<unknown>(
        "negotiation",
        {
          action: "align",
          negotiationId,
          version,
          briefRevision: revision ?? null,
          brief: original,
          referenceContext,
          ...(question ? { question, clarification: answer.trim() } : {}),
        },
        user,
      );
      if (!current() || attempt !== pending.current) return;
      const result = alignmentResult.parse(raw);
      change(text, result.draft, result.referenceContext === false ? false : referenceContext);
      // Private prompts never enter draft state, revision requests or sharing.
      setHint(
        result.needsPublicRequest || result.contextUsed === false
          ? ""
          : (result.contextHint ?? ""),
      );
      setQuestion(
        question && !result.needsPublicRequest ? null : result.question,
      );
      setAnswer("");
    } catch {
      if (current() && attempt === pending.current)
        setMessage("这次没能整理好，可重试或自己整理后提交。");
    } finally {
      if (current() && attempt === pending.current) setWaiting(false);
    }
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
              onClick={() => void align()}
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
        <>
          {hint && (
            <aside className="d1-brief-hint" aria-label="仅给我的提示">
              <div className="d1-brief-hint-head">
                <Icon name="agent" size={13} weight="duotone" />
                <strong>只给你的小提示</strong>
              </div>
              <p>{hint}</p>
            </aside>
          )}
          {question && (
            <div className="d1-brief-followup">
              <div className="d1-brief-followup-head">
                <Icon name="chat" size={14} weight="duotone" />
                <strong>Mango 想确认一下</strong>
              </div>
              <p className="d1-brief-followup-q">{question}</p>
              <textarea
                aria-label="补充我的想法"
                rows={2}
                maxLength={600}
                value={answer}
                disabled={disabled}
                onChange={(e) => setAnswer(e.target.value)}
                placeholder="补充一句你的想法……"
              />
              <div className="d1-brief-followup-actions">
                <button
                  type="button"
                  className="d1-brief-ghost-btn"
                  disabled={disabled}
                  onClick={() => {
                    clearQuestion();
                    setMessage("");
                    if (!confirmed.trim() && text.trim()) change(text, text);
                  }}
                >
                  跳过，自己改
                </button>
                <button
                  type="button"
                  className="d1-brief-ai-btn"
                  disabled={disabled || !answer.trim()}
                  onClick={() => void align()}
                >
                  根据补充再整理
                </button>
              </div>
            </div>
          )}
          {(!question || confirmed) && (
            <div
              className={`d1-brief-composer is-confirmed${question ? " is-paused" : ""}`}
            >
              <div className="d1-brief-field-head">
                <span className="d1-brief-field-dot" aria-hidden="true" />
                <span>{question ? "暂拟的表达" : "我的确认稿"}</span>
              </div>
              <textarea
                aria-label="我的确认稿"
                rows={question ? 2 : 4}
                maxLength={2000}
                value={confirmed}
                disabled={busy || waiting}
                readOnly={conflict || !!question}
                onChange={(e) => change(text, e.target.value)}
              />
            </div>
          )}
        </>
      )}
      {waiting && (
        <div className="d1-brief-waiting">
          <span className="d1-brief-waiting-status" role="status">
            <InlineSpinner size="sm" />
            <span>Mango 正在整理…</span>
          </span>
          <button
            type="button"
            className="d1-brief-ghost-btn"
            onClick={() => {
              pending.current++;
              setWaiting(false);
            }}
          >
            停止等待
          </button>
        </div>
      )}
      {message && (
        <p className="d1-brief-alert" role="alert">
          {message}
        </p>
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
      {!question && (
        <p className="d1-brief-followup-q">
          Mango 会参考本轮原稿和确认稿生成建议。对方只看到你主动分享的稿件。
        </p>
      )}
      {!question && (
        <DraftSharing
          name={name}
          kind={kind}
          disabled={!canSubmit || !shareable}
          texts={{ confirmed: brief, original }}
          choose={(next) => onEdit({ text, confirmed, share: next, referenceContext })}
        />
      )}
      <div className="d1-step-btn-row">
        {reviewing ? (
          <Button
            type="button"
            variant="outline"
            className="d1-step-outline-btn"
            disabled={disabled}
            onClick={() => {
              clearQuestion();
              change(text);
            }}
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
    </div>
  );
}
