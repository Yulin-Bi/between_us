import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { FeatureRow } from "../../components/prototype";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import type { PersonalMemory, MemoryItem } from "../../lib/memory/types";
import { memoryProvider, usePersonalMemory } from "./service";
import { PreferenceDeck } from "./preference-deck";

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
      <h1>{title}</h1>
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
  return (
    <div className="memory-page">
      <MemoryHeader title="个人记忆" home />
      <div className="memory-entry-list">
        <FeatureRow
          to="/settings/memory/preferences"
          icon="pencil"
          title="用户偏好"
          description={
            query.data
              ? `已填写 ${query.data.entries.length} / 5 项`
              : "填写与修改"
          }
        />
        <FeatureRow
          to="/settings/memory/portrait"
          icon="user"
          title="个人画像"
          description={
            portraits.length ? `${portraits.length} 条分析结果` : "尚未形成画像"
          }
        />
      </div>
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
  const items =
    query.data?.memories.filter((m) => m.source_kind === "inferred") ?? [];
  const manage = async (
    m: MemoryItem,
    action: "confirm" | "archive" | "forget",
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
      await cache.invalidateQueries({ queryKey: ["personal-memory"] });
    } catch {
      setError("操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-page">
      <MemoryHeader title="个人画像" />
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
              {items.map((m) => (
                <article className="portrait-card" key={m.id}>
                  <div className="row">
                    <span className="pill">{typeLabels[m.type]}</span>
                    <small>
                      {m.confirmation_state === "confirmed"
                        ? "已确认"
                        : "待确认"}
                    </small>
                  </div>
                  <p>{m.content}</p>
                  <details>
                    <summary>查看依据</summary>
                    <p>
                      {m.relationship_id ? "来自对应关系空间" : "个人范围"} ·{" "}
                      {new Date(m.updated_at).toLocaleDateString("zh-CN")}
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
          ) : (
            <div className="portrait-empty">
              <span>
                <Icon name="agent" size={32} />
              </span>
              <h2>尚未形成画像</h2>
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
