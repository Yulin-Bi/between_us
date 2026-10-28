import { useId, useRef, useState, type PointerEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import {
  preferenceFields,
  type PersonalMemory,
  type PreferenceAnswers,
} from "../../lib/memory/types";
import { memoryProvider } from "./service";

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
  const confirm = useConfirm();
  const id = useId();
  const [answers, setAnswers] = useState<PreferenceAnswers>(() =>
    Object.fromEntries(data.entries.map((e) => [e.field, e.value])),
  );
  const [version, setVersion] = useState(data.version);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const pointer = useRef<{ x: number; y: number } | null>(null);
  const field = preferenceFields[step];
  // Draft answers and their base version remain paired, including after reconnect/refetch.
  const persist = async (
    nextStep: number,
    complete = false,
    nextAnswers = answers,
    skip = false,
  ) => {
    if (lock.current || data.paused) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const result = await memoryProvider().saveAnswers(
        nextAnswers,
        version,
        complete || !onboarding,
      );
      setVersion(result.version);
      setAnswers(nextAnswers);
      if (skip && onSkip) await onSkip();
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
      setStep(nextStep);
      setSaved(true);
      if (complete) onComplete?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "未能保存，请重试。");
    } finally {
      lock.current = false;
      setBusy(false);
    }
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
                    setAnswers((a) => ({
                      ...a,
                      [field.key]: a[field.key] === option ? "" : option,
                    }));
                    setSaved(false);
                  }}
                >
                  <span>{option}</span>
                  <Icon
                    name={answers[field.key] === option ? "check" : "circle"}
                    size={18}
                  />
                </button>
              ))}
            </div>
            <textarea
              aria-label={field.title}
              rows={2}
              maxLength={200}
              placeholder="用自己的话说…"
              value={answers[field.key] ?? ""}
              onChange={(e) => {
                setAnswers((a) => ({ ...a, [field.key]: e.target.value }));
                setSaved(false);
              }}
            />
            <button
              className="preference-unsure"
              type="button"
              aria-pressed={!answers[field.key]}
              onClick={() => {
                setAnswers((a) => ({ ...a, [field.key]: "" }));
                setSaved(false);
              }}
            >
              暂不确定
            </button>
          </div>
        </section>
        <div className="preference-navigation">
          <Button
            type="button"
            variant="ghost"
            disabled={step === 0 || busy || data.paused}
            onClick={() => void persist(step - 1)}
          >
            <Icon name="back" size={16} />
            上一题
          </Button>
          <span role="status" aria-live="polite">
            {busy ? "保存中…" : saved ? "已自动保存" : ""}
          </span>
          <Button type="submit">
            {step === 4 ? "完成" : "下一题"}
            <Icon name={step === 4 ? "check" : "next"} size={16} />
          </Button>
        </div>
        {onSkip ? (
          <Button
            type="button"
            data-preference-skip
            variant="ghost"
            onClick={() => void persist(step, false, answers, true)}
          >
            以后再说
          </Button>
        ) : (
          <Button
            className="preference-clear"
            type="button"
            variant="ghost"
            onClick={async () => {
              if (await confirm("清空全部偏好？", "清空答案"))
                void persist(0, false, {});
            }}
          >
            清空答案
          </Button>
        )}
      </fieldset>
      {error && (
        <div className="memory-error" role="alert">
          <p>{error}</p>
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
