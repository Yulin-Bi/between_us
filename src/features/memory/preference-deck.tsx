import {
  useEffect,
  useId,
  useRef,
  useState,
  type PointerEvent,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { AnswerSaveQueue } from "./answer-save-queue";
import { useApp } from "../../app/provider";
import { isCurrentUser } from "../../lib/session-boundary";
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

const RENDER_BEHIND = 1;
const RENDER_AHEAD = 3;

function rubberband(offset: number, dim: number, factor = 0.28) {
  return (offset * dim * factor) / (dim + factor * Math.abs(offset));
}

function getDepthPose(d: number) {
  const cd = Math.max(0, Math.min(d, 3));
  const y =
    cd <= 1 ? cd * 10 : cd <= 2 ? 10 + (cd - 1) * 8 : 18 + (cd - 2) * 5;
  const scale = 1 - Math.min(cd, 2.5) * 0.044;
  const opacity = cd <= 2 ? 1 : Math.max(0, 3 - cd);
  const veil = Math.min(cd, 2) * 0.45;
  return { y, scale, opacity, veil };
}

export function PreferenceDeck({
  data,
  onboarding = false,
  onComplete,
  onSkip,
  onDismiss,
}: {
  data: Omit<PersonalMemory, "memories">;
  onboarding?: boolean;
  onComplete?: () => void;
  onSkip?: () => Promise<void>;
  onDismiss?: () => void;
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
          memoryProvider(user).saveAnswers(...args),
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
  const [dragX, setDragX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [deckWidth, setDeckWidth] = useState(350);

  const queue = session.queue;
  const draft = useRef(answers);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const paused = useRef(data.paused);
  const dismissed = useRef(false);
  const dismiss = () => {
    if (!onDismiss) return;
    dismissed.current = true;
    clearTimeout(timer.current);
    onDismiss();
  };
  const deckRef = useRef<HTMLDivElement | null>(null);
  const dragStart = useRef<{
    x: number;
    y: number;
    id: number;
    captured: boolean;
    lastX: number;
    lastT: number;
    vx: number;
  } | null>(null);

  const total = preferenceFields.length;
  const last = total - 1;

  useEffect(() => {
    paused.current = data.paused;
  }, [data.paused]);

  useEffect(
    () => () => {
      clearTimeout(timer.current);
      if (session.dirty && !paused.current && !dismissed.current && isCurrentUser(user)) {
        const snapshot = session.answers;
        void queue
          .save(snapshot, !onboarding)
          .then(() => {
            if (!isCurrentUser(user)) return;
            if (session.answers === snapshot) {
              session.dirty = false;
              cache.removeQueries({ queryKey: draftKey, exact: true });
            }
            void cache.invalidateQueries({ queryKey: ["personal-memory"] });
          })
          .catch((e: unknown) => {
            if (!isCurrentUser(user)) return;
            session.error =
              e instanceof Error ? e.message : "未能保存，请重试。";
            cache.setQueryData(draftKey, session);
          });
      }
    },
    [queue, cache, onboarding, session, draftKey, user],
  );

  const persist = async (
    nextStep: number,
    complete = false,
    nextAnswers = draft.current,
    skip = false,
    retry = false,
  ) => {
    if (data.paused || dismissed.current || !isCurrentUser(user)) return;
    if (skip && !navigator.onLine && onDismiss) {
      dismiss();
      return;
    }
    clearTimeout(timer.current);
    if (!complete && !skip) setStep(nextStep);
    if (complete || skip) setBusy(true);
    try {
      await queue.save(nextAnswers, complete || !onboarding, retry);
      if (!isCurrentUser(user)) return;
      if (JSON.stringify(draft.current) === JSON.stringify(nextAnswers)) {
        session.dirty = false;
        cache.removeQueries({ queryKey: draftKey, exact: true });
      }
      session.error = "";
      setError("");
      if (dismissed.current) return;
      if (skip && onSkip) await onSkip();
      if (!isCurrentUser(user) || dismissed.current) return;
      void cache.invalidateQueries({ queryKey: ["personal-memory"] });
      if (complete) onComplete?.();
    } catch (e) {
      if (!isCurrentUser(user)) return;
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

  const goStep = (nextStep: number) => {
    const clamped = Math.max(0, Math.min(last, nextStep));
    if (clamped !== step) void persist(clamped);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "TEXTAREA" || tag === "INPUT") return;
      if (e.key === "ArrowRight" && step < last) void persist(step + 1);
      else if (e.key === "ArrowLeft" && step > 0) void persist(step - 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, last]);

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest("button, textarea, input, a")) return;
    if (e.button !== 0) return;
    const measured = deckRef.current?.clientWidth;
    if (measured && measured > 0) setDeckWidth(measured);
    dragStart.current = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      captured: false,
      lastX: e.clientX,
      lastT: performance.now(),
      vx: 0,
    };
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragStart.current;
    if (!s || s.id !== e.pointerId) return;
    const dx = e.clientX - s.x;
    const dy = e.clientY - s.y;
    if (!s.captured) {
      if (Math.abs(dx) <= 8 || Math.abs(dx) <= Math.abs(dy) * 1.15) return;
      s.captured = true;
      setDragging(true);
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    }
    const now = performance.now();
    const dt = Math.max(1, now - s.lastT);
    s.vx = (e.clientX - s.lastX) / dt;
    s.lastX = e.clientX;
    s.lastT = now;

    const atStart = step === 0 && dx > 0;
    const atEnd = step === last && dx < 0;
    const applied = atStart || atEnd ? rubberband(dx, deckWidth) : dx;
    setDragX(applied);
  };

  const finishDrag = (e: PointerEvent<HTMLDivElement>) => {
    const s = dragStart.current;
    if (!s || s.id !== e.pointerId) return;
    dragStart.current = null;
    if (!s.captured) return;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    const dx = e.clientX - s.x;
    const projected = dx + s.vx * 150;
    const threshold = Math.max(54, deckWidth * 0.17);
    if (projected < -threshold && step < last) {
      void persist(step + 1);
    } else if (projected > threshold && step > 0) {
      void persist(step - 1);
    }
    setDragging(false);
    setDragX(0);
  };

  const progress = Math.max(
    -1,
    Math.min(1, dragX / Math.max(240, deckWidth * 0.72)),
  );
  const startIdx = Math.max(0, step - RENDER_BEHIND);
  const endIdx = Math.min(last, step + RENDER_AHEAD);

  return (
    <form
      className="d1-pref-form"
      aria-label="用户偏好问卷"
      onSubmit={(e) => {
        e.preventDefault();
        void persist(last, true);
      }}
    >
      {data.paused && <p role="status">注销期间暂不可修改。</p>}
      {onboarding && (
        <div className="d1-pref-intro">
          <small>每题自动保存，可在偏好设置中修改。</small>
          <div>
            {onSkip && (
              <button
                type="button"
                className="text-action"
                disabled={busy || data.paused}
                data-preference-skip
                onClick={() => void persist(step, false, draft.current, true)}
              >
                以后再说
              </button>
            )}
            {onDismiss && (
              <button type="button" className="text-action" data-preference-dismiss onClick={dismiss}>
                仅本次关闭，不等待同步
              </button>
            )}
          </div>
        </div>
      )}
      <fieldset className="d1-pref-fieldset" disabled={busy || data.paused}>
        <div className="d1-pref-progress" role="group" aria-label="问卷进度">
          <div className="d1-pref-bars">
            {preferenceFields.map((f, index) => {
              const filled = !!(answers[f.key] ?? "").trim();
              return (
                <button
                  key={f.key}
                  type="button"
                  className={`d1-pref-bar${step === index ? " is-active" : ""}${
                    filled ? " is-filled" : ""
                  }`}
                  aria-label={`第 ${index + 1} 题`}
                  aria-current={step === index ? "step" : undefined}
                  onClick={() => goStep(index)}
                />
              );
            })}
          </div>
          <small className="d1-pref-step-count">
            {step + 1} / {total}
          </small>
          {onboarding && step < last && (
            <button type="button" className="text-action" onClick={() => goStep(step + 1)}>
              下一题
            </button>
          )}
        </div>

        <div className="d1-pref-stage-wrap">
          <div
            ref={deckRef}
            className={`d1-pref-deck${dragging ? " is-dragging" : ""}`}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={finishDrag}
            onPointerCancel={finishDrag}
          >
            {preferenceFields.slice(startIdx, endIdx + 1).map((f, offset) => {
              const i = startIdx + offset;
              const rel = i - step;
              const isFront = rel === 0;
              const val = answers[f.key] ?? "";
              const isUnsure = !val.trim();

              let transform = "";
              let opacity = 1;
              let zIndex = 10 - Math.max(0, rel);
              let veilOpacity = 0;

              if (rel < 0) {
                const pullBack =
                  rel === -1 && progress > 0 ? progress : 0;
                const x = -(deckWidth + 44) * (1 - pullBack);
                const rot = -6 * (1 - pullBack);
                transform = `translate3d(${x.toFixed(1)}px, 0, 0) rotate(${rot.toFixed(2)}deg)`;
                opacity = rel === -1 ? Math.min(1, pullBack * 1.4) : 0;
                zIndex = 24;
              } else if (isFront) {
                if (progress >= 0) {
                  const pose = getDepthPose(progress);
                  transform = `translate3d(${(dragX * 0.12).toFixed(1)}px, ${pose.y.toFixed(1)}px, 0) scale(${pose.scale.toFixed(4)})`;
                  opacity = pose.opacity;
                  veilOpacity = pose.veil;
                } else {
                  const rot = (dragX / Math.max(260, deckWidth)) * 5.2;
                  transform = `translate3d(${dragX.toFixed(1)}px, 0, 0) rotate(${rot.toFixed(2)}deg)`;
                }
                zIndex = 20;
              } else {
                const effDepth =
                  progress < 0 ? Math.max(0, rel + progress) : rel + progress;
                const pose = getDepthPose(effDepth);
                transform = `translate3d(0, ${pose.y.toFixed(1)}px, 0) scale(${pose.scale.toFixed(4)})`;
                opacity = pose.opacity;
                veilOpacity = pose.veil;
              }

              return (
                <section
                  key={f.key}
                  className={`d1-pref-card${isFront ? " is-front" : ""}`}
                  style={{
                    transform,
                    opacity,
                    zIndex,
                    pointerEvents: isFront ? "auto" : "none",
                  }}
                  aria-hidden={!isFront}
                >
                  <span
                    className="d1-pref-card-veil"
                    style={{ opacity: veilOpacity }}
                    aria-hidden="true"
                  />
                  <header className="d1-pref-card-head">
                    <span className="d1-pref-num">0{i + 1}</span>
                    <button
                      type="button"
                      className={`d1-pref-unsure${isUnsure ? " is-active" : ""}`}
                      aria-pressed={isUnsure}
                      tabIndex={isFront ? 0 : -1}
                      onClick={() => {
                        change({ ...draft.current, [f.key]: "" });
                      }}
                    >
                      {isUnsure && (
                        <svg
                          width="12"
                          height="12"
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M5 12.5l4.5 4.5L19 7.5" />
                        </svg>
                      )}
                      暂不确定
                    </button>
                  </header>

                  <h2 id={`${id}-title-${f.key}`} className="d1-pref-question">
                    {f.title}
                  </h2>

                  <div
                    className="d1-pref-choices"
                    role="group"
                    aria-labelledby={`${id}-title-${f.key}`}
                  >
                    {f.options.map((option) => {
                      const active = val === option;
                      return (
                        <button
                          type="button"
                          key={option}
                          className={`d1-pref-choice${active ? " is-selected" : ""}`}
                          aria-pressed={active}
                          tabIndex={isFront ? 0 : -1}
                          onClick={() => {
                            change({
                              ...draft.current,
                              [f.key]:
                                draft.current[f.key] === option ? "" : option,
                            });
                          }}
                        >
                          <span>{option}</span>
                          <span
                            className="d1-pref-choice-mark"
                            aria-hidden="true"
                          >
                            {active && (
                              <svg
                                width="12"
                                height="12"
                                viewBox="0 0 24 24"
                                fill="none"
                                stroke="currentColor"
                                strokeWidth="3"
                                strokeLinecap="round"
                                strokeLinejoin="round"
                              >
                                <path d="M5 12.5l4.5 4.5L19 7.5" />
                              </svg>
                            )}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  <div className="d1-pref-composer">
                    <textarea
                      aria-label={f.title}
                      rows={2}
                      maxLength={200}
                      tabIndex={isFront ? 0 : -1}
                      placeholder="或者用自己的话说……"
                      value={val}
                      onChange={(e) => {
                        change({ ...draft.current, [f.key]: e.target.value });
                      }}
                    />
                    <div className="d1-pref-composer-foot">
                      <span className="d1-pref-char-count">
                        {val.length}/200
                      </span>
                      {val.length > 0 && (
                        <button
                          type="button"
                          className="d1-pref-clear"
                          tabIndex={isFront ? 0 : -1}
                          onClick={() =>
                            change({ ...draft.current, [f.key]: "" })
                          }
                        >
                          清空
                        </button>
                      )}
                    </div>
                  </div>
                </section>
              );
            })}
          </div>
        </div>

        <div className="d1-pref-dots" role="tablist" aria-label="切换题目">
          {preferenceFields.map((f, index) => (
            <button
              key={f.key}
              type="button"
              role="tab"
              aria-selected={step === index}
              aria-label={`切换到第 ${index + 1} 题`}
              className={`d1-pref-dot${step === index ? " is-active" : ""}`}
              onClick={() => goStep(index)}
            />
          ))}
        </div>

        {step === last && (
          <div className="d1-pref-actions">
            <Button type="submit" className="d1-pref-done-btn">
                <Icon name="check" size={16} />
                完成并保存
            </Button>
          </div>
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
