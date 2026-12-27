import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import type { MemoryItem, PersonalMemory } from "../../lib/memory/types";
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

export function isPendingPortrait(item: MemoryItem): boolean {
  return (
    item.source_kind === "inferred" &&
    item.confirmation_state !== "confirmed" &&
    item.context_tag !== "chat"
  );
}

export function PersonalMemoryPage() {
  const query = usePreferenceState("overview");
  const pendingCount = Math.max(
    0,
    Number(query.data?.pending_portrait_count ?? 0) || 0,
  );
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
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                flexWrap: "wrap",
                justifyContent: "flex-end",
              }}
            >
              {pendingCount > 0 && (
                <span className="d1-mem-pill is-pending">
                  {pendingCount} 条待确认
                </span>
              )}
              <span>
                {query.isPending
                  ? "正在读取…"
                  : `${query.data?.portrait_count ?? 0} 条记忆`}
              </span>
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
          {pendingCount >= 6 && (
            <p style={{ marginTop: 8, fontSize: 12.5, opacity: 0.85 }}>
              确认或归档后将继续整理新记录
            </p>
          )}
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

type PortraitTab = "active" | "pending" | "archived";

export function PortraitPage() {
  const { user } = useApp();
  const [params, setParams] = useSearchParams();
  const tab: PortraitTab =
    params.get("archived") === "1"
      ? "archived"
      : params.get("tab") === "pending"
        ? "pending"
        : "active";
  const archived = tab === "archived";
  const selectTab = (next: PortraitTab) => {
    if (next === "archived") setParams({ archived: "1" });
    else if (next === "pending") setParams({ tab: "pending" });
    else setParams({});
  };
  const overview = usePreferenceState("overview");
  const current = usePortraits(archived);
  const items = current.data?.pages.flatMap((page) => page.memories) ?? [];
  const pendingItems = archived ? [] : items.filter(isPendingPortrait);
  const settledItems = archived
    ? items
    : items.filter((m) => !isPendingPortrait(m));
  const serverPendingCount = Math.max(
    0,
    Number(overview.data?.pending_portrait_count ?? 0) || 0,
  );
  const pendingCount = Math.max(serverPendingCount, pendingItems.length);
  const sortedPending = [...pendingItems].sort((a, b) => {
    const first = Date.parse(a.updated_at);
    const second = Date.parse(b.updated_at);
    return (
      (Number.isFinite(second) ? second : 0) -
      (Number.isFinite(first) ? first : 0)
    );
  });
  const hasVisibleContent =
    tab === "pending" ? sortedPending.length > 0 : items.length > 0;

  return (
    <div className="memory-page">
      <MemoryHeader title="个人画像" />
      <div
        className="memory-list-tabs d1-mem-tabs-3"
        role="group"
        aria-label="画像状态"
      >
        <button
          type="button"
          aria-pressed={tab === "active"}
          onClick={() => selectTab("active")}
        >
          当前画像
        </button>
        <button
          type="button"
          aria-pressed={tab === "pending"}
          onClick={() => selectTab("pending")}
        >
          待确认{" "}
          {pendingCount > 0 && (
            <em className="d1-seg-count">{pendingCount}</em>
          )}
        </button>
        <button
          type="button"
          aria-pressed={tab === "archived"}
          onClick={() => selectTab("archived")}
        >
          已归档
        </button>
      </div>
      {archived ? (
        <p className="memory-archive-note">
          归档的画像保留在这里，不再用于建议；点进任意一条可随时恢复使用。
        </p>
      ) : (
        <>
          {tab === "active" && (
            <div className="d1-group">
              <ChatMemorySetting key={user} />
            </div>
          )}
          <p className="memory-archive-note">
            {tab === "pending"
              ? "从随记和情绪记录中提炼出的候选画像，确认后才会用于建议。"
              : "随记和情绪记录中提炼的画像仍需你确认。聊天记忆仅自己可见，删除原对话后也会失效。"}
          </p>
          {pendingCount >= 6 && (
            <p className="memory-archive-note" role="status">
              当前有 {pendingCount} 条待确认画像，确认或归档后将继续整理新记录。
            </p>
          )}
        </>
      )}
      {current.isPending ? (
        <QueryState error={false} retry={() => void current.refetch()} />
      ) : current.isError && !items.length ? (
        <QueryState error retry={() => void current.refetch()} />
      ) : hasVisibleContent ? (
        <section className="portrait-section">
          {!archived && sortedPending.length > 0 && (
            <section
              className="portrait-topic"
              aria-labelledby="portrait-topic-pending"
            >
              <header className="portrait-topic-heading">
                <h2 id="portrait-topic-pending">待确认</h2>
                <span>{sortedPending.length} 条</span>
              </header>
              {sortedPending.map((m) => (
                <MemoryEntryCard
                  key={m.id}
                  item={m}
                  to={`/settings/memory/portrait/${m.id}`}
                />
              ))}
            </section>
          )}
          {tab !== "pending" &&
            groupPortraits(settledItems).map((topic) => (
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
            {archived
              ? "还没有归档的画像"
              : tab === "pending"
                ? "当前没有待确认的画像"
                : "尚未形成画像"}
          </h2>
          <p>
            {archived
              ? "归档后，你可以在这里重新查看结论和依据。原记录或授权变化后，失效的画像会自动移除。"
              : tab === "pending"
                ? "所有已发现的画像都已处理完成，有新发现时会在这里等待你确认。"
                : "画像来自获准分析的记录。需要一点积累，也可能暂时没有值得提炼的发现。"}
          </p>
          {tab === "pending" && items.length > 0 ? (
            <Button variant="outline" onClick={() => selectTab("active")}>
              查看当前画像
            </Button>
          ) : (
            !archived && (
              <Link className="button outline" to="/memo">
                去记录日常
                <Icon name="arrow" size={16} />
              </Link>
            )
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
