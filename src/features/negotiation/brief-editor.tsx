import { useLayoutEffect, useRef, useState } from "react";
import { z } from "zod";
import { Button } from "../../components/ui/button";
import { invoke } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
import { DraftSharing, type ShareKind } from "./brief-sharing";

const alignmentResult = z.object({
  draft: z.string().trim().min(1).max(2000),
  question: z.string().trim().min(1).max(250).nullable(),
  contextUsed: z.boolean().optional(),
  contextHint: z.string().trim().nullish(),
});

export type DraftEdit = {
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
  const change = (next: string, revised?: string) => {
    setMessage("");
    if (revised === undefined) setHint("");
    onEdit({ text: next, confirmed: revised, share: "private" });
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
          ...(question ? { question, clarification: answer.trim() } : {}),
        },
        user,
      );
      if (!current() || attempt !== pending.current) return;
      const result = alignmentResult.parse(raw);
      change(text, result.draft);
      // Private prompts never enter draft state, revision requests or sharing.
      setHint(result.contextUsed === false ? "" : (result.contextHint ?? ""));
      setQuestion(question ? null : result.question);
      setAnswer("");
    } catch {
      if (current() && attempt === pending.current)
        setMessage("这次没能整理好。可以重试，也可以自己整理后提交。");
    } finally {
      if (current() && attempt === pending.current) setWaiting(false);
    }
  }

  return (
    <div className="form brief-editor">
      {reviewing && (
        <details className="brief-reference">
          <summary>对照我的原稿</summary>
          <p className="brief-copy">{text}</p>
        </details>
      )}
      {!reviewing ? (
        <>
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
          <div className="brief-tools">
            <button
              type="button"
              className="brief-text-action"
              disabled={disabled || !original}
              onClick={() => void align()}
            >
              让 Mango 帮我整理
            </button>
            <button
              type="button"
              className="brief-text-action"
              disabled={disabled || !original}
              onClick={() => change(text, text)}
            >
              自己整理
            </button>
          </div>
          <p className="brief-caption">
            让 Mango 整理时，私人 AI 会阅读原稿，并按授权参考你的画像和近 7
            天的生活、情绪记录。直接提交则用原稿生成双方可见的建议。
          </p>
        </>
      ) : (
        <>
          {hint && (
            <aside className="brief-question" aria-label="仅给我的提示">
              <strong>只给你的小提示</strong>
              <p>{hint}</p>
              <p className="brief-caption">这条提示不会随稿件提交。</p>
            </aside>
          )}
          {question && (
            <div className="brief-question">
              <strong>Mango 想确认一下</strong>
              <p>{question}</p>
              <textarea
                aria-label="补充我的想法"
                rows={2}
                maxLength={600}
                value={answer}
                disabled={disabled}
                onChange={(e) => setAnswer(e.target.value)}
                placeholder="只用于这次整理，不单独保存问答"
              />
              <div className="brief-tools">
                <button
                  type="button"
                  className="brief-text-action"
                  disabled={disabled || !answer.trim()}
                  onClick={() => void align()}
                >
                  根据补充再整理
                </button>
                <button
                  type="button"
                  className="brief-text-action"
                  disabled={disabled}
                  onClick={() => {
                    clearQuestion();
                    setMessage("");
                  }}
                >
                  跳过，自己改
                </button>
              </div>
            </div>
          )}
          <label className="brief-final">
            {question ? "暂拟的表达" : "我的确认稿"}
            <textarea
              aria-label="我的确认稿"
              rows={question ? 2 : 4}
              maxLength={2000}
              value={confirmed}
              disabled={busy || waiting}
              readOnly={conflict || !!question}
              onChange={(e) => change(text, e.target.value)}
            />
          </label>
          <p className="brief-caption">
            请核对你的意思和底线。确认稿会用于生成双方可见的建议，原稿和确认稿都可由你回看。
          </p>
        </>
      )}
      {waiting && (
        <div className="brief-tools">
          <span role="status">Mango 正在整理…</span>
          <button
            type="button"
            className="brief-text-action"
            onClick={() => {
              pending.current++;
              setWaiting(false);
            }}
          >
            停止等待
          </button>
        </div>
      )}
      {message && <p role="alert">{message}</p>}
      {conflict && (
        <>
          <p role="alert">
            另一处更新了草稿。本机输入尚未保存，请选择要继续编辑的版本。
          </p>
          <details className="brief-reference">
            <summary>查看另一处草稿</summary>
            <p className="brief-copy">{savedBrief}</p>
          </details>
          <div className="d1-step-btn-row">
            <Button
              type="button"
              variant="outline"
              onClick={() => resolveDraft(false)}
            >
              使用另一处草稿
            </Button>
            <Button type="button" onClick={() => resolveDraft(true)}>
              保留本机输入
            </Button>
          </div>
        </>
      )}
      {!question && (
        <DraftSharing
          name={name}
          kind={kind}
          disabled={!canSubmit || !shareable}
          texts={{ confirmed: brief, original }}
          choose={(next) => onEdit({ text, confirmed, share: next })}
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
