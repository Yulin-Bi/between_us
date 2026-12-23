import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import type { PersonalMemory } from "../../lib/memory/types";
import {
  memoryProvider,
  usePortraits,
  usePreferenceState,
} from "./service";
import { PreferenceDeck } from "./preference-deck";
import { groupPortraits } from "./portrait-model";
import { ChatMemorySetting } from "./chat-memory-setting";
import { MemoryEntryCard } from "./entry-card";

function MemoryHeader({
  title,
  home = false,
}: {
  title: string;
  home?: boolean;
}) {
  return (
    <header className="memory-header d1-mem-header">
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
    <Loading label="正在读取记忆" />
  );
}

export function PersonalMemoryPage() {
  const query = usePreferenceState("overview");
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
              <Icon name="pencil" size={18} />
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
              <Icon name="agent" size={18} />
              从日常中发现
            </span>
            <span>
              {query.isPending ? "正在读取…" : `${query.data?.portrait_count ?? 0} 条记忆`}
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
      {query.isError && <QueryState error retry={() => void query.refetch()} />}
    </div>
  );
}

export function PreferencesPage() {
  const query = usePreferenceState("edit");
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

function SuppressedEntries({ data }: { data: Omit<PersonalMemory, "memories"> }) {
  const { user } = useApp();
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
                  await memoryProvider(user).restore("profile_entries", e.id);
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
  const { user } = useApp();
  const [params, setParams] = useSearchParams();
  const archived = params.get("archived") === "1";
  const setArchived = (value: boolean) =>
    setParams(value ? { archived: "1" } : {});
  const current = usePortraits(archived);
  const items = current.data?.pages.flatMap((page) => page.memories) ?? [];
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
        <>
          <div className="d1-group">
            <ChatMemorySetting key={user} />
          </div>
          <p className="memory-archive-note">
            随记和情绪记录中提炼的画像仍需你确认。聊天记忆仅自己可见，删除原对话后也会失效。
          </p>
        </>
      )}
      {current.isPending ? (
        <QueryState error={false} retry={() => void current.refetch()} />
      ) : current.isError && !items.length ? (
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
                />
              ))}
            </section>
          ))}
        </section>
      ) : (
        <div className="portrait-empty d1-surface-card">
          <img
            className="d1-empty-art"
            src="/assets/dogcat/scenes-new/dogcat-empty-notes-light.webp"
            alt=""
            aria-hidden="true"
          />
          <h2 className="d1-editorial-title">
            {archived ? "还没有归档的画像" : "尚未形成画像"}
          </h2>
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
      {current.hasNextPage && (
        <Button
          variant="ghost"
          loading={current.isFetchingNextPage}
          onClick={() => void current.fetchNextPage()}
        >
          {current.isFetchNextPageError ? "加载失败，重试" : "加载更多画像"}
        </Button>
      )}
    </div>
  );
}
