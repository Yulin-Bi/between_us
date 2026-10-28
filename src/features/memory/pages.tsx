import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { FeatureRow, PageIntro } from "../../components/prototype";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import {
  preferenceFields,
  type PersonalMemory,
  type PreferenceAnswers,
  type MemoryItem,
} from "../../lib/memory/types";
import { memoryProvider, usePersonalMemory } from "./service";
import { demo } from "../../lib/client";

function QueryState({ error, retry }: { error: boolean; retry: () => void }) {
  return error ? (
    <div className="memory-status" role="alert">
      <p>个人记忆暂时读取失败，请检查网络后重试。</p>
      <Button variant="outline" onClick={retry}>
        重新载入
      </Button>
    </div>
  ) : (
    <p role="status">正在翻开你的记忆手册…</p>
  );
}
export function PersonalMemoryPage() {
  const query = usePersonalMemory();
  return (
    <div className="memory-page">
      <PageIntro
        title="个人记忆"
        description="你写下偏好，狗猫慢慢理解。这里的内容只对你可见。"
        to="/settings"
        back="我的"
      />
      <div className="memory-cover">
        <span className="memory-cover-icon">
          <Icon name="notes" size={34} />
        </span>
        <small>ABOUT YOU, WITH YOU</small>
        <h2>
          一本，慢慢写的
          <br />
          自我说明书。
        </h2>
        <p>你始终拥有更正和忘记的权利。</p>
      </div>
      <FeatureRow
        to="/settings/memory/preferences"
        icon="pencil"
        title="用户偏好"
        description="填写或修改你的关心方式、沟通节奏与小目标"
      />
      <FeatureRow
        to="/settings/memory/portrait"
        icon="user"
        title="个人画像"
        description="查看已确认偏好，以及有依据的分析结果"
      />
      {query.isError && <QueryState error retry={() => void query.refetch()} />}
      {query.data && (
        <p className="memory-footnote">
          <Icon name="lock" size={15} />
          {query.data.analysis_enabled
            ? "个人偏好分析已开启 · 可随时在用户偏好中关闭"
            : "个人偏好分析未开启 · 仍可填写并保存答案"}
        </p>
      )}
      {demo && (
        <p className="memory-footnote">
          演示内容仅保存在当前浏览器，不进行后台分析。
        </p>
      )}
    </div>
  );
}

function PreferenceForm({
  data,
  onSaved,
  onSkip,
  onboarding = false,
}: {
  data: PersonalMemory;
  onSaved: () => void;
  onSkip?: () => Promise<void>;
  onboarding?: boolean;
}) {
  const cache = useQueryClient();
  const confirm = useConfirm();
  const prefix = useId();
  const [answers, setAnswers] = useState<PreferenceAnswers>(() =>
    Object.fromEntries(data.entries.map((e) => [e.field, e.value])),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [version, setVersion] = useState(data.version);
  const lock = useRef(false);
  // 其他入口（分析开关、别的设备）保存后同步版本，避免下次保存误报冲突。
  useEffect(() => setVersion(data.version), [data.version]);
  const save = async (clear = false) => {
    if (lock.current) return;
    if (
      clear &&
      !(await confirm(
        "清空已填写的偏好及对应记忆？以后可以重新填写。",
        "清空用户偏好",
      ))
    )
      return;
    lock.current = true;
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const next = await memoryProvider().save(
        clear ? {} : answers,
        data.analysis_enabled,
        version,
      );
      setVersion(next.version);
      if (clear) setAnswers({});
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
      setSaved(true);
      onSaved();
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "保存失败，填写内容已保留，请重试。",
      );
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return (
    <form
      className="memory-form"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      {data.paused && (
        <p className="memory-status" role="status">
          注销宽限期内暂停偏好修改和分析；撤回注销后可继续。
        </p>
      )}
      <fieldset disabled={busy || data.paused}>
        <p className="memory-footnote">
          {onboarding
            ? "大约一分钟。每题都可跳过，也可以以后再填。"
            : "没有标准答案。留空表示暂不确定，保存时会清除这题的旧答案。"}
        </p>
        {preferenceFields.map((field, i) => (
          <section className="preference-question" key={field.key}>
            <label htmlFor={`${prefix}-${field.key}`}>
              <span className="memory-index">0{i + 1}</span>
              <strong>{field.title}</strong>
            </label>
            <div className="preference-options">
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
                  {option}
                </button>
              ))}
              <button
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
            <textarea
              id={`${prefix}-${field.key}`}
              aria-label={field.title}
              rows={2}
              maxLength={200}
              placeholder="也可以用自己的话说（选填）"
              value={answers[field.key] ?? ""}
              onChange={(e) => {
                setAnswers((a) => ({ ...a, [field.key]: e.target.value }));
                setSaved(false);
              }}
            />
          </section>
        ))}
        <div className="memory-actions">
          <Button type="submit">
            {busy ? "正在保存…" : onboarding ? "保存并开始" : "保存偏好"}
          </Button>
          {onSkip ? (
            <Button
              type="button"
              variant="ghost"
              onClick={async () => {
                if (lock.current) return;
                lock.current = true;
                setBusy(true);
                setError("");
                try {
                  await onSkip();
                } catch {
                  setError("暂时无法跳过，请重试。");
                } finally {
                  lock.current = false;
                  setBusy(false);
                }
              }}
            >
              以后再说
            </Button>
          ) : (
            <Button
              type="button"
              variant="ghost"
              onClick={() => void save(true)}
            >
              清空答案
            </Button>
          )}
        </div>
      </fieldset>
      {saved && <p role="status">已保存。你随时可以回来修改。</p>}
      {error && (
        <div role="alert">
          <p>{error}</p>
          <Button
            variant="outline"
            type="button"
            onClick={() => window.location.reload()}
          >
            重新载入
          </Button>
          <p className="memory-footnote">重新载入会舍弃当前未保存的内容。</p>
        </div>
      )}
    </form>
  );
}

function AnalysisToggle({ data }: { data: PersonalMemory }) {
  const cache = useQueryClient();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toggle = async (next: boolean) => {
    if (
      !(await confirm(
        next
          ? "开启后，狗猫会保存并分析你填写的偏好，用于更贴合你的回复，以及后续协商和关系建议。画像和答案仅自己可见；对方可能收到结合偏好的建议，不会直接看到你的画像。"
          : "关闭后停止分析并清理已形成的派生记忆，填写的答案仍会保留。",
        next ? "允许分析你的个人偏好" : "关闭偏好分析",
      ))
    )
      return;
    setBusy(true);
    setError("");
    try {
      // 只切换分析许可：提交当前已保存的答案，不动表单里未保存的修改。
      await memoryProvider().save(
        Object.fromEntries(data.entries.map((e) => [e.field, e.value])),
        next,
        data.version,
      );
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-consent">
      <label className="permission-row">
        <span>
          <strong>允许分析你的个人偏好</strong>
        </span>
        <input
          type="checkbox"
          role="switch"
          aria-label="允许分析你的个人偏好"
          checked={data.analysis_enabled}
          disabled={busy || data.paused}
          onChange={(e) => void toggle(e.target.checked)}
        />
      </label>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

export function PreferencesPage() {
  const query = usePersonalMemory();
  return (
    <div className="memory-page">
      <PageIntro
        title="用户偏好"
        description="让关心更合心意，从你愿意分享的小事开始。"
        to="/settings/memory"
        back="个人记忆"
      />
      {query.data ? (
        <>
          <AnalysisToggle data={query.data} />
          <PreferenceForm
            key={
              query.data.onboarding_status === "pending" ? "pending" : "settings"
            }
            data={query.data}
            onSaved={() => {}}
          />
        </>
      ) : (
        <QueryState error={query.isError} retry={() => void query.refetch()} />
      )}
      {query.data?.entries.some((e) => e.suppressed) && (
        <SuppressedEntries data={query.data} />
      )}
    </div>
  );
}
function SuppressedEntries({ data }: { data: PersonalMemory }) {
  const cache = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!data.entries.some((e) => e.suppressed)) return null;
  return (
    <section className="memory-status">
      <h2>已设为不再记忆</h2>
      <p>修改答案不会自动解除“不再记忆”。你可以明确恢复。</p>
      {data.entries
        .filter((e) => e.suppressed)
        .map((e) => (
          <div key={e.id}>
            <p>{e.value}</p>
            <Button
              variant="outline"
              disabled={busy || data.paused}
              onClick={async () => {
                setBusy(true);
                setError("");
                try {
                  await memoryProvider().restore("profile_entries", e.id);
                  await cache.invalidateQueries({
                    queryKey: ["personal-memory"],
                  });
                } catch {
                  setError("恢复失败，请重试。");
                } finally {
                  setBusy(false);
                }
              }}
            >
              重新允许记忆
            </Button>
          </div>
        ))}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

export function PortraitPage() {
  const query = usePersonalMemory();
  const cache = useQueryClient();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const manage = async (
    m: MemoryItem,
    action: "confirm" | "archive" | "forget",
  ) => {
    if (
      action === "forget" &&
      !(await confirm(
        "停止使用这条记忆并清理对应派生内容；来源记录仍保留，除非你明确恢复，否则不再从这些来源提炼。",
        "不再记忆",
      ))
    )
      return;
    setBusy(true);
    setError("");
    try {
      await memoryProvider().manage(m.id, action);
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
    } catch {
      setError("操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  const groups = [
    {
      kind: "user_confirmed",
      label: "你确认的偏好",
      copy: "来自你亲自填写的答案，会随修改而更新。",
    },
    {
      kind: "inferred",
      label: "狗猫眼中的你",
      copy: "有来源的分析，供你核对；它不是心理诊断。",
    },
  ] as const;
  return (
    <div className="memory-page">
      <PageIntro
        title="个人画像"
        description="关于你的理解，应该由你看见，也由你修正。"
        to="/settings/memory"
        back="个人记忆"
      />
      {query.data ? (
        <>
          <div className="portrait-overview">
            <Icon name="user" size={32} />
            <div>
              <strong>{query.data.memories.length} 条当前记忆</strong>
              <p>
                {query.data.paused
                  ? "注销宽限期内已暂停"
                  : query.data.analysis_enabled
                    ? "个人偏好分析已开启"
                    : "个人偏好分析未开启"}
              </p>
            </div>
            <span className="pill">
              <Icon name="lock" size={13} /> 仅自己
            </span>
          </div>
          {groups.map((group) => {
            const items = query.data.memories.filter(
              (m) => m.source_kind === group.kind,
            );
            return (
              <section className="portrait-section" key={group.kind}>
                <div className="section-heading">
                  <h2>{group.label}</h2>
                  <span className="tiny-label">{items.length} 条</span>
                </div>
                <p className="memory-footnote">{group.copy}</p>
                {items.length ? (
                  items.map((m) => (
                    <article className="portrait-card" key={m.id}>
                      <div className="row">
                        <span className="pill">
                          {m.type === "goal"
                            ? "关注目标"
                            : m.type === "pattern"
                              ? "观察到的模式"
                              : "个人偏好"}
                        </span>
                        <small>
                          {m.confirmation_state === "confirmed"
                            ? "已确认"
                            : "待你确认"}
                        </small>
                      </div>
                      <p>{m.content}</p>
                      <details>
                        <summary>查看来源与范围</summary>
                        <p>
                          {m.relationship_id
                            ? "仅来源关系空间适用"
                            : "本人全局偏好"}{" "}
                          · 更新于{" "}
                          {new Date(m.updated_at).toLocaleDateString("zh-CN")}
                        </p>
                        {m.source_refs.map((s) => (
                          <p className="memory-source" key={s.table + s.id}>
                            {s.table === "profile_entries"
                              ? "用户偏好"
                              : s.table === "private_notes"
                                ? "本人的情绪记录"
                                : s.table === "personal_items"
                                  ? "本人的个人备忘"
                                  : "获准来源"}{" "}
                            · 版本 {s.version}
                            <small>来源编号：{s.id}</small>
                          </p>
                        ))}
                      </details>
                      <div className="memory-card-actions">
                        {m.source_kind === "user_confirmed" ? (
                          <Link to="/settings/memory/preferences">
                            修改偏好
                          </Link>
                        ) : m.confirmation_state !== "confirmed" ? (
                          <button
                            disabled={busy || query.data.paused}
                            onClick={() => void manage(m, "confirm")}
                          >
                            符合我的情况
                          </button>
                        ) : null}
                        <button
                          disabled={busy || query.data.paused}
                          onClick={() => void manage(m, "archive")}
                        >
                          归档
                        </button>
                        <button
                          disabled={busy || query.data.paused}
                          onClick={() => void manage(m, "forget")}
                        >
                          不再记忆
                        </button>
                      </div>
                    </article>
                  ))
                ) : (
                  <div className="portrait-empty">
                    <Icon
                      name={group.kind === "inferred" ? "agent" : "pencil"}
                      size={25}
                    />
                    <h3>
                      {group.kind === "inferred"
                        ? "还没有分析形成的画像"
                        : "还没有已确认偏好"}
                    </h3>
                    <p>
                      {group.kind === "inferred"
                        ? "自动分析尚未开放。后续有获准且有依据的结果，会在这里呈现。"
                        : "填写偏好并开启分析后，这里会展示你确认的内容。"}
                    </p>
                    {group.kind === "user_confirmed" && (
                      <Link to="/settings/memory/preferences">
                        去填写用户偏好 <Icon name="arrow" size={16} />
                      </Link>
                    )}
                  </div>
                )}
              </section>
            );
          })}
          <SuppressedEntries data={query.data} />
        </>
      ) : (
        <QueryState error={query.isError} retry={() => void query.refetch()} />
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

export function PreferenceOnboarding() {
  const query = usePersonalMemory();
  const cache = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const pending =
    query.data?.onboarding_status === "pending" && !query.data.paused;
  useEffect(() => {
    if (pending && !dialog.current?.open) dialog.current?.showModal();
    else if (!pending) dialog.current?.close();
  }, [pending]);
  const skip = async () => {
    await memoryProvider().skipOnboarding();
    await cache.invalidateQueries({ queryKey: ["personal-memory"] });
  };
  const [error, setError] = useState("");
  return (
    <dialog
      ref={dialog}
      className="native-sheet memory-onboarding"
      aria-labelledby="preference-welcome"
      onCancel={(e) => {
        e.preventDefault();
        if (dialog.current?.querySelector("fieldset")?.disabled) return;
        void skip().catch(() => setError("跳过失败，请稍后重试。"));
      }}
    >
      <small className="page-kicker">A LITTLE ABOUT YOU</small>
      <h2 id="preference-welcome">先认识一下你，好吗？</h2>
      <p>几个小问题，让之后的陪伴更合心意。</p>
      {pending && query.data && (
        <PreferenceForm
          data={query.data}
          onboarding
          onSaved={() => dialog.current?.close()}
          onSkip={skip}
        />
      )}
      {error && <p role="alert">{error}</p>}
    </dialog>
  );
}
