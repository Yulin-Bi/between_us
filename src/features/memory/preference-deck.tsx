import { useEffect, useId, useRef, useState, type PointerEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { AnswerSaveQueue } from "./answer-save-queue";
import { useApp } from "../../app/provider";
import {
  preferenceFields,
  type PersonalMemory,
  type PreferenceAnswers,
} from "../../lib/memory/types";
import { memoryProvider } from "./service";

type PreferenceDraft = {
  answers: PreferenceAnswers;
  queue: AnswerSaveQueue;
  dirty: boolean;
  error: string;
};

export function PreferenceDeck({
  data,
  onboarding = false,
  onComplete,
  onSkip,
}: {
  data: PersonalMemory;
  onboarding?: boolean;
  onComplete?: () => void;
  onSkip?: () => Promise<void>;
}) {
  const cache = useQueryClient();
  const { user } = useApp();
  const [draftKey] = useState(() => ["preference-draft", user]);
  const [session] = useState<PreferenceDraft>(
    () =>
      cache.getQueryData<PreferenceDraft>(draftKey) ?? {
        answers: Object.fromEntries(
          data.entries.map((e) => [e.field, e.value]),
        ),
        queue: new AnswerSaveQueue(data.version, (...args) =>
          memoryProvider().saveAnswers(...args),
        ),
        dirty: false,
        error: "",
      },
  );
  const id = useId();
  const [answers, setAnswers] = useState(session.answers);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(session.error);
  const queue = session.queue;
  const draft = useRef(answers);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const paused = useRef(data.paused);
  useEffect(() => {
    paused.current = data.paused;
  }, [data.paused]);
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      if (session.dirty && !paused.current) {
        const snapshot = session.answers;
        void queue
          .save(snapshot, !onboarding)
          .then(() => {
            if (session.answers === snapshot) {
              session.dirty = false;
              cache.removeQueries({ queryKey: draftKey, exact: true });
            }
            void cache.invalidateQueries({ queryKey: ["personal-memory"] });
          })
          .catch((e: unknown) => {
            session.error =
              e instanceof Error ? e.message : "未能保存，请重试。";
            cache.setQueryData(draftKey, session);
          });
      }
    },
    [queue, cache, onboarding, session, draftKey],
  );
  const pointer = useRef<{ x: number; y: number } | null>(null);
  const field = preferenceFields[step];
  // A network round trip never holds up swiping or disables the choices.
  const persist = async (
    nextStep: number,
    complete = false,
    nextAnswers = draft.current,
    skip = false,
    retry = false,
  ) => {
    if (data.paused) return;
    clearTimeout(timer.current);
    if (!complete && !skip) setStep(nextStep);
    if (complete || skip) setBusy(true);
    try {
      await queue.save(nextAnswers, complete || !onboarding, retry);
      if (JSON.stringify(draft.current) === JSON.stringify(nextAnswers)) {
        session.dirty = false;
        cache.removeQueries({ queryKey: draftKey, exact: true });
      }
      session.error = "";
      setError("");
      if (skip && onSkip) await onSkip();
      void cache.invalidateQueries({ queryKey: ["personal-memory"] });
      if (complete) onComplete?.();
    } catch (e) {
      session.error = e instanceof Error ? e.message : "未能保存，请重试。";
      cache.setQueryData(draftKey, session);
      setError(session.error);
    } finally {
      setBusy(false);
    }
  };
  const change = (next: PreferenceAnswers) => {
    draft.current = next;
    session.answers = next;
    session.dirty = true;
    cache.setQueryData(draftKey, session);
    setAnswers(next);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      void persist(step, false, next);
    }, 650);
  };
  const forward = () => void persist(Math.min(step + 1, 4), step === 4);
  const start = (e: PointerEvent<HTMLElement>) => {
    if ((e.target as HTMLElement).closest("textarea, input") || e.button !== 0)
      return;
    pointer.current = { x: e.clientX, y: e.clientY };
  };
  const end = (e: PointerEvent<HTMLElement>) => {
    const p = pointer.current;
    pointer.current = null;
    if (!p) return;
    const dx = e.clientX - p.x,
      dy = e.clientY - p.y;
    if (Math.abs(dx) < 55 || Math.abs(dx) < Math.abs(dy) * 1.3) return;
    if (dx < 0) forward();
    else if (step > 0) void persist(step - 1);
  };
  return (
    <form
      className="preference-deck"
      aria-label="用户偏好问卷"
      onSubmit={(e) => {
        e.preventDefault();
        forward();
      }}
    >
      {data.paused && <p role="status">注销期间暂不可修改。</p>}
      <fieldset disabled={busy || data.paused}>
        <div className="preference-progress" role="group" aria-label="问卷进度">
          {preferenceFields.map((f, index) => (
            <button
              key={f.key}
              type="button"
              aria-label={`第 ${index + 1} 题`}
              aria-current={step === index ? "step" : undefined}
              onClick={() => {
                if (step !== index) void persist(index);
              }}
            >
              <span />
            </button>
          ))}
          <small>{step + 1} / 5</small>
        </div>
        <section
          className="preference-slide"
          onPointerDown={start}
          onPointerUp={end}
          onPointerCancel={() => {
            pointer.current = null;
          }}
        >
          <div className="preference-slide-content" key={field.key}>
            <span className="preference-number">0{step + 1}</span>
            <h2 id={`${id}-title`}>{field.title}</h2>
            <div
              className="preference-choices"
              role="group"
              aria-labelledby={`${id}-title`}
            >
              {field.options.map((option) => (
                <button
                  type="button"
                  key={option}
                  aria-pressed={answers[field.key] === option}
                  onClick={() => {
                    change({
                      ...draft.current,
                      [field.key]:
                        draft.current[field.key] === option ? "" : option,
                    });
                  }}
                >
                  <span>{option}</span>
                  <span className="preference-choice-dot" aria-hidden="true">
                    {answers[field.key] === option && (
                      <Icon name="check" size={16} />
                    )}
                  </span>
                </button>
              ))}
            </div>
            <div className="preference-custom">
              <small>也可以用自己的话写</small>
              <textarea
                aria-label={field.title}
                rows={2}
                maxLength={200}
                placeholder="用自己的话说…"
                value={answers[field.key] ?? ""}
                onChange={(e) => {
                  change({ ...draft.current, [field.key]: e.target.value });
                }}
              />
            </div>
            <button
              className="preference-unsure"
              type="button"
              aria-pressed={!answers[field.key]}
              onClick={() => {
                change({ ...draft.current, [field.key]: "" });
              }}
            >
              暂不确定
            </button>
          </div>
        </section>
        <div className="preference-navigation">
          <Button
            type="button"
            variant="outline"
            disabled={step === 0 || busy || data.paused}
            onClick={() => void persist(step - 1)}
          >
            <Icon name="back" size={16} />
            上一题
          </Button>
          <Button type="submit">
            {step === 4 ? "完成" : "下一题"}
            <Icon name={step === 4 ? "check" : "next"} size={16} />
          </Button>
        </div>
        {onSkip && (
          <Button
            type="button"
            data-preference-skip
            variant="ghost"
            onClick={() => void persist(step, false, draft.current, true)}
          >
            以后再说
          </Button>
        )}
      </fieldset>
      {error && (
        <div className="memory-error" role="alert">
          <p>{error} 本次输入仍保留在当前页面。</p>
          <Button
            type="button"
            variant="outline"
            onClick={() =>
              void persist(step, false, draft.current, false, true)
            }
          >
            重试保存
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => window.location.reload()}
          >
            载入最新内容
          </Button>
        </div>
      )}
    </form>
  );
}
