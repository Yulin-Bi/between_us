import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";
import { useSharedMemory } from "./shared-service";
import { MemoryEntryCard } from "./entry-card";

type SharedFilter = "all" | "pending" | "confirmed";

export function SharedMemoryPage() {
  const { id = "" } = useParams();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const query = useSharedMemory(id);
  const [filter, setFilter] = useState<SharedFilter>("all");
  const state = query.data;
  const ready =
    !!state && state.member_count === 2 && state.enabled && state.peer_enabled;

  const allItems = state?.items ?? [];
  const pendingItems = allItems.filter(
    (it) => it.confirmation_state !== "confirmed",
  );
  const confirmedItems = allItems.filter(
    (it) => it.confirmation_state === "confirmed",
  );
  const visibleItems =
    filter === "pending"
      ? pendingItems
      : filter === "confirmed"
        ? confirmedItems
        : allItems;

  return (
    <div className="memory-page shared-memory-page">
      <header className="memory-header d1-mem-header">
        <Link className="back" to="/settings/memory/spaces">
          <Icon name="back" size={16} /> 空间记忆
        </Link>
        <div className="d1-title-action-row">
          <div>
            <h1>共同记忆</h1>
            <div className="d1-space-mem-sub">
              <Icon name="spaces" size={14} />
              <span>{space?.name ?? "属于你们的空间"}</span>
            </div>
          </div>
          {ready && (
            <button
              type="button"
              className="d1-icon-circle is-compact"
              aria-label="刷新共同记忆"
              title="刷新共同记忆"
              disabled={query.isFetching}
              onClick={() => void query.refetch()}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className={query.isFetching ? "d1-spin" : undefined}
              >
                <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                <path d="M21 3v6h-6" />
              </svg>
            </button>
          )}
        </div>
      </header>

      {query.isError ? (
        <div className="portrait-empty d1-surface-card memory-error" role="alert">
          <Icon name="info" size={32} />
          <h2 className="d1-editorial-title">暂时没能读到共同记忆</h2>
          <p>请重试，已保存的记录不会因此改变。</p>
          <Button variant="outline" onClick={() => void query.refetch()}>
            重新载入
          </Button>
        </div>
      ) : !state ? (
        <div className="memory-loading" role="status">
          <span className="memory-loading-line" />
          <span className="memory-loading-line" />
          <p>正在取回你们的共同记忆…</p>
        </div>
      ) : !ready ? (
        <div className="portrait-empty d1-surface-card">
          <img
            className="d1-empty-art"
            src="/assets/dogcat/scenes-new/dogcat-empty-notes-light.webp"
            alt=""
            aria-hidden="true"
          />
          <h2 className="d1-editorial-title">
            {state.member_count < 2
              ? "等对方加入，一起留下回忆"
              : !state.enabled
                ? "共同记忆尚未开启"
                : "等对方开启共同记忆"}
          </h2>
          <p>
            {state.member_count < 2
              ? "两个人加入空间后，才能一起整理相处中的模式。"
              : "需要双方都允许，才会从共同记录中整理记忆。对方的私人情绪不会被读取。"}
          </p>
          <Link
            className="button outline"
            to={
              state.member_count < 2 ? `/spaces/${id}/invite` : "/settings/ai"
            }
          >
            {state.member_count < 2 ? "邀请对方" : "授权设置"}
            <Icon name="arrow" size={16} />
          </Link>
        </div>
      ) : (
        <>
          <div
            className="memory-list-tabs d1-mem-tabs-3"
            role="group"
            aria-label="共同记忆状态"
          >
            <button
              type="button"
              aria-pressed={filter === "all"}
              onClick={() => setFilter("all")}
            >
              全部 <em className="d1-seg-count">{allItems.length}</em>
            </button>
            <button
              type="button"
              aria-pressed={filter === "pending"}
              onClick={() => setFilter("pending")}
            >
              待确认 <em className="d1-seg-count">{pendingItems.length}</em>
            </button>
            <button
              type="button"
              aria-pressed={filter === "confirmed"}
              onClick={() => setFilter("confirmed")}
            >
              已确认 <em className="d1-seg-count">{confirmedItems.length}</em>
            </button>
          </div>

          {visibleItems.length ? (
            <section className="portrait-section" aria-label="共同模式">
              <div className="portrait-topic">
                <header className="portrait-topic-heading">
                  <h2>相处模式</h2>
                  <span>{visibleItems.length} 条</span>
                </header>
                {visibleItems.map((item) => (
                  <MemoryEntryCard
                    key={item.id}
                    item={item}
                    shared
                    to={`/settings/memory/spaces/${id}/${item.id}`}
                  />
                ))}
              </div>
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
                {allItems.length
                  ? "当前分类下还没有记录"
                  : "相处的默契，慢慢长出来"}
              </h2>
              <p>
                {allItems.length
                  ? "可以切换标签查看其他共同记忆。"
                  : "有足够的共同经历后，这里会整理反复出现的相处模式。"}
              </p>
            </div>
          )}
        </>
      )}
    </div>
  );
}
