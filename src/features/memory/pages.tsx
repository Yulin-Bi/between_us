import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import type { PersonalMemory } from "../../lib/memory/types";
import { memoryProvider, usePersonalMemory } from "./service";
import { PreferenceDeck } from "./preference-deck";
import { SuppressedSources } from "./suppressed-sources";
import { groupPortraits } from "./portrait-model";
import { MemoryEntryCard } from "./entry-card";
import { PageHeader } from "../../components/page-primitives";
import { useArchivedMemory } from "./service";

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
    <PageHeader
      className="memory-header"

      back={home ? "/settings" : "/settings/memory"}
      backLabel={home ? "我的" : "个人记忆"}
      kicker={memoryKickers[title]}
      title={title}
      introClassName="memory-intro"
      intro={
        home
          ? "你主动告诉我的偏好，和日常里慢慢形成的画像。"
          : title === "个人画像"
            ? "从你的记录中发现，由你来确认和更正。"
            : "用舒服的方式，让 Mango 更了解你。"
      }
    />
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
      <div className="memory-overview">
        <Link
          className="memory-overview-card"
          to="/settings/memory/preferences"
        >
          <div className="memory-overview-topline">
            <span>
              <Icon name="pencil" size={16} />
              由你告诉我
            </span>
            <span>
              {query.data
                ? `已填写 ${query.data.entries.length} / 5 项`
                : "填写与修改"}
            </span>
          </div>
          <h2>
            用户偏好 <Icon name="next" size={16} />
          </h2>
          <p>
            怎样关心你，怎样和你说话，
            <br />
            让你的选择成为了解的起点。
          </p>
        </Link>
        <Link
          className="memory-overview-card memory-overview-portrait"
          to="/settings/memory/portrait"
        >
          <div className="memory-overview-topline">
            <span>
              <Icon name="agent" size={16} />
              从日常中发现
            </span>
            <span>
              {query.isPending ? "正在读取…" : `${portraits.length} 条分析结果`}
            </span>
          </div>
          <h2>
            个人画像 <Icon name="next" size={16} />
          </h2>
          <p>
            近期的关注、习惯与偏好，
            <br />
            随着你的记录慢慢清晰。
          </p>
        </Link>
      </div>
      <aside className="memory-source-note">
        <Icon name="lock" size={16} />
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
export function PortraitPage() {
  const query = usePersonalMemory();
  const cache = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionError, setActionError] = useState("");
  const archived = params.get("archived") === "1";
  const setArchived = (value: boolean) =>
    setParams(value ? { archived: "1" } : {});
  const archiveQuery = useArchivedMemory(archived);
  const items =
    (archived ? archiveQuery.data : query.data?.memories)?.filter(
      (m) => m.source_kind === "inferred",
    ) ?? [];
  const current = archived ? archiveQuery : query;
  const handleQuickAction = async (
    id: string,
    action: "confirm" | "archive",
  ) => {
    if (busyId) return;
    setBusyId(id);
    setActionError("");
    try {
      await memoryProvider().manage(id, action);
      await Promise.all([
        cache.invalidateQueries({ queryKey: ["personal-memory"] }),
        cache.invalidateQueries({ queryKey: ["archived-memory"] }),
      ]);
    } catch {
      setActionError("操作失败，请稍后重试。");
    } finally {
      setBusyId(null);
    }
  };
  return (
    <div className="memory-page">
      <MemoryHeader title="个人画像" />
      <div className="memory-list-tabs" aria-label="画像状态">
        <button aria-pressed={!archived} onClick={() => setArchived(false)}>
          当前画像
        </button>
        <button aria-pressed={archived} onClick={() => setArchived(true)}>
          已归档
        </button>
      </div>
      {archived ? (
        <p className="memory-archive-note">
          归档的画像保留在这里，不再用于建议；点进任意一条可随时恢复使用。
        </p>
      ) : (
        <p className="memory-archive-note">
          当你积累足够新动态时，Mango 会每 3 天在夜间安静整理一次，经你确认后才会记住。
        </p>
      )}
      {actionError && <p role="alert">{actionError}</p>}
      {current.isPending ? (
        <QueryState error={false} retry={() => void current.refetch()} />
      ) : current.isError ? (
        <QueryState error retry={() => void current.refetch()} />
      ) : items.length ? (
        <section className="portrait-section">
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
                <MemoryEntryCard
                  key={m.id}
                  item={m}
                  to={`/settings/memory/portrait/${m.id}${archived ? "?archived=1" : ""}`}
                  archived={archived}
                  hideType
                  busy={busyId === m.id}
                  onQuickAction={
                    !archived && m.confirmation_state !== "confirmed"
                      ? (act) => void handleQuickAction(m.id, act)
                      : undefined
                  }
                />
              ))}
            </section>
          ))}
        </section>
      ) : (
        <div className="portrait-empty">
          <span>
            <Icon name="agent" size={32} />
          </span>
          <h2>{archived ? "还没有归档的画像" : "尚未形成画像"}</h2>
          <p>
            {archived
              ? "归档后，你可以在这里重新查看结论和依据。原记录或授权变化后，失效的画像会自动移除。"
              : "画像来自获准分析的记录。需要一点积累，也可能暂时没有值得提炼的发现。"}
          </p>
          {!archived && (
            <Link className="button outline" to="/memo">
              去记录日常
              <Icon name="arrow" size={16} />
            </Link>
          )}
        </div>
      )}
      <SuppressedSources />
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
