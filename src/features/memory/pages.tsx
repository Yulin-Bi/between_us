import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import type { PersonalMemory, MemoryItem } from "../../lib/memory/types";
import { memoryProvider, usePersonalMemory } from "./service";
import { PreferenceDeck } from "./preference-deck";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { SuppressedSources } from "./suppressed-sources";
import { groupPortraits, portraitUpdatedDate } from "./portrait-model";

const memoryKickers: Record<string, string> = {
  个人记忆: "PERSONAL MEMORY",
  用户偏好: "PREFERENCES",
  个人画像: "PORTRAIT",
};
function MemoryHeader({
  title,
  home = false,
}: {
  title: string;
  home?: boolean;
}) {
  return (
    <header className="memory-header">
      <Link className="back" to={home ? "/settings" : "/settings/memory"}>
        <Icon name="back" size={16} />
        {home ? "我的" : "个人记忆"}
      </Link>
      <small className="page-kicker">{memoryKickers[title]}</small>
      <h1>{title}</h1>
      <p className="memory-intro">
        {home
          ? "你主动告诉我的偏好，和日常里慢慢形成的画像。"
          : title === "个人画像"
            ? "从你的记录中发现，由你来确认和更正。"
            : "用舒服的方式，让 Mango 更了解你。"}
      </p>
    </header>
  );
}
function QueryState({ error, retry }: { error: boolean; retry: () => void }) {
  return error ? (
    <div className="memory-error" role="alert">
      <p>读取失败，请重试。</p>
      <Button variant="ghost" onClick={retry}>
        重新载入
      </Button>
    </div>
  ) : (
    <p role="status">加载中…</p>
  );
}
export function PersonalMemoryPage() {
  const query = usePersonalMemory();
  const portraits =
    query.data?.memories.filter((m) => m.source_kind === "inferred") ?? [];
  const pending = portraits.filter(
    (m) => m.confirmation_state !== "confirmed",
  ).length;
  return (
    <div className="memory-page">
      <MemoryHeader title="个人记忆" home />
      <div className="memory-overview">
        <Link
          className="memory-overview-card"
          to="/settings/memory/preferences"
        >
          <div className="memory-overview-topline">
            <span>
              <Icon name="pencil" size={19} />
              由你告诉我
            </span>
            <Icon name="next" size={18} />
          </div>
          <h2>用户偏好</h2>
          <p>
            怎样关心你，怎样和你说话，
            <br />
            让你的选择成为了解的起点。
          </p>
          <div className="memory-overview-meta">
            <span>
              {query.data
                ? `已填写 ${query.data.entries.length} / 5 项`
                : "填写与修改"}
            </span>
            <span>
              随时可改
              <Icon name="arrow" size={14} />
            </span>
          </div>
        </Link>
        <Link
          className="memory-overview-card memory-overview-portrait"
          to="/settings/memory/portrait"
        >
          <div className="memory-overview-topline">
            <span>
              <Icon name="agent" size={19} />
              从日常中发现
            </span>
            <Icon name="next" size={18} />
          </div>
          <h2>个人画像</h2>
          <p>
            {portraits.length
              ? portraits[0].content
              : "近期的关注、习惯与偏好，\n随着你的记录慢慢清晰。"}
          </p>
          <div className="memory-overview-meta">
            <span>
              {query.isPending
                ? "正在读取…"
                : portraits.length
                  ? `${portraits.length} 条分析结果`
                  : "尚未形成画像"}
            </span>
            {pending > 0 ? (
              <span className="memory-pending-count">{pending} 条待你确认</span>
            ) : (
              <span>
                仅自己可见
                <Icon name="lock" size={13} />
              </span>
            )}
          </div>
        </Link>
      </div>
      <aside className="memory-source-note">
        <Icon name="lock" size={18} />
        <div>
          <strong>了解你，也尊重你的边界</strong>
          <p>
            个人画像只对你可见。分析哪些记录，由你在
            <Link to="/settings/ai">分析与回顾</Link>中决定。
          </p>
        </div>
      </aside>
      {query.isError && <QueryState error retry={() => void query.refetch()} />}
    </div>
  );
}
export function PreferencesPage() {
  const query = usePersonalMemory();
  const { user } = useApp();
  return (
    <div className="memory-page">
      <MemoryHeader title="用户偏好" />
      {query.data ? (
        <PreferenceDeck key={user} data={query.data} />
      ) : (
        <QueryState error={query.isError} retry={() => void query.refetch()} />
      )}
      {query.data && <SuppressedEntries data={query.data} />}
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
      {data.entries
        .filter((e) => e.suppressed)
        .map((e) => (
          <div key={e.id}>
            <p>{e.value}</p>
            <Button
              variant="ghost"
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
const typeLabels: Record<MemoryItem["type"], string> = {
  preference: "偏好",
  goal: "近期关注",
  episode: "生活经历",
  pattern: "习惯与模式",
  shared_fact: "共同经历",
};
export function PortraitPage() {
  const query = usePersonalMemory();
  const cache = useQueryClient();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<MemoryItem | null>(null),
    [correction, setCorrection] = useState("");
  const items =
    query.data?.memories.filter((m) => m.source_kind === "inferred") ?? [];
  const manage = async (
    m: MemoryItem,
    action: "confirm" | "archive" | "forget" | "replace",
  ) => {
    if (
      action === "forget" &&
      !(await confirm(
        "停止使用这条画像，并阻止从这些来源再次提炼。",
        "不再记忆？",
      ))
    )
      return;
    setBusy(true);
    setError("");
    try {
      await memoryProvider().manage(m.id, action);
      await cache.invalidateQueries({ queryKey: ["memory-suppressed"] });
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
    } catch {
      setError("画像或关联的旧分析可能已更新，请刷新后重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-page">
      <MemoryHeader title="个人画像" />
      <SuppressedSources />
      {query.data ? (
        <>
          {items.length ? (
            <section className="portrait-section">
              <div className="portrait-caption">
                <span>{items.length} 条分析结果</span>
                <span>
                  <Icon name="lock" size={13} />
                  仅自己
                </span>
              </div>
              {groupPortraits(items).map((topic) => (
                <section
                  className="portrait-topic"
                  key={topic.key}
                  aria-labelledby={`portrait-topic-${topic.key}`}
                >
                  <header className="portrait-topic-heading">
                    <h2 id={`portrait-topic-${topic.key}`}>{topic.label}</h2>
                    <span>{topic.items.length} 条</span>
                  </header>
                  {topic.items.map((m) => (
                    <article className="portrait-card" key={m.id}>
                      <div className="portrait-card-head">
                        <span className="pill">{typeLabels[m.type]}</span>
                        <span
                          className={
                            "portrait-state" +
                            (m.confirmation_state === "confirmed"
                              ? " is-confirmed"
                              : "")
                          }
                        >
                          {m.confirmation_state === "confirmed"
                            ? "已确认"
                            : "待确认"}
                        </span>
                        <span className="portrait-updated">
                          整理于 {portraitUpdatedDate(m.updated_at)}
                        </span>
                      </div>
                      <p className="portrait-content">{m.content}</p>
                      {editing?.id === m.id && (
                        <form
                          className="form"
                          onSubmit={async (e) => {
                            e.preventDefault();
                            setBusy(true);
                            setError("");
                            try {
                              const r = await requireClient().rpc(
                                "correct_memory",
                                {
                                  p_id: m.id,
                                  p_version: m.version,
                                  p_content: correction,
                                },
                              );
                              if (r.error) throw r.error;
                              setEditing(null);
                              await cache.invalidateQueries({
                                queryKey: ["personal-memory"],
                              });
                            } catch {
                              setError("更正失败，请刷新后重试。");
                            } finally {
                              setBusy(false);
                            }
                          }}
                        >
                          <textarea
                            aria-label="修正画像"
                            maxLength={300}
                            required
                            value={correction}
                            onChange={(e) => setCorrection(e.target.value)}
                          />
                          <div className="row">
                            <Button disabled={busy}>保存更正</Button>
                            <Button
                              type="button"
                              variant="ghost"
                              disabled={busy}
                              onClick={() => setEditing(null)}
                            >
                              取消
                            </Button>
                          </div>
                        </form>
                      )}
                      <details className="memory-evidence">
                        <summary>查看依据</summary>
                        {m.factual_basis?.map((b, index) => (
                          <p key={index}>{b.quote}</p>
                        ))}
                        <p>
                          {m.relationship_id ? "来自对应关系空间" : "个人范围"}
                        </p>
                        {m.source_refs.map((s) => (
                          <p key={s.table + s.id}>
                            {s.table === "private_notes"
                              ? "情绪海"
                              : s.table === "personal_items"
                                ? "个人备忘"
                                : "获准记录"}
                          </p>
                        ))}
                      </details>
                      <div className="memory-card-actions">
                        {!demo &&
                          m.related_memory &&
                          m.related_memory_version != null &&
                          m.confirmation_state !== "confirmed" && (
                            <button
                              disabled={busy || query.data.paused}
                              onClick={async () => {
                                const previous = query.data?.memories.find(
                                  (x) => x.id === m.related_memory,
                                );
                                if (
                                  await confirm(
                                    `用这条分析替换“${previous?.content ?? "关联的旧分析"}”？手填偏好保持原样。`,
                                    "替换旧分析？",
                                  )
                                )
                                  void manage(m, "replace");
                              }}
                            >
                              替换旧分析
                            </button>
                          )}
                        {!demo && (
                          <button
                            className="memory-primary-action"
                            disabled={busy || query.data.paused}
                            onClick={() => {
                              setEditing(m);
                              setCorrection(m.content);
                            }}
                          >
                            更正
                          </button>
                        )}
                        {m.confirmation_state !== "confirmed" && (
                          <button
                            disabled={busy || query.data.paused}
                            onClick={() => void manage(m, "confirm")}
                          >
                            符合我的情况
                          </button>
                        )}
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
                  ))}
                </section>
              ))}
            </section>
          ) : (
            <div className="portrait-empty">
              <span>
                <Icon name="agent" size={32} />
              </span>
              <h2>尚未形成画像</h2>
              <p>
                画像来自获准分析的记录。需要一点积累，也可能暂时没有值得提炼的发现。
              </p>
              <Link className="button outline" to="/memo">
                去记录日常
                <Icon name="arrow" size={16} />
              </Link>
              <Link className="portrait-permission-link" to="/settings/ai">
                查看分析范围
              </Link>
            </div>
          )}
          {query.data.paused && <p role="status">注销期间已暂停。</p>}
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
  const { user } = useApp();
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
  return (
    <dialog
      ref={dialog}
      className="native-sheet memory-onboarding"
      aria-labelledby="preference-welcome"
      onCancel={(e) => {
        e.preventDefault();
        dialog.current
          ?.querySelector<HTMLButtonElement>("[data-preference-skip]")
          ?.click();
      }}
    >
      <h2 id="preference-welcome">认识一下你</h2>
      {pending && query.data && (
        <PreferenceDeck
          key={user}
          data={query.data}
          onboarding
          onComplete={() => dialog.current?.close()}
          onSkip={skip}
        />
      )}
    </dialog>
  );
}
