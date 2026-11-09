import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";
import { useSharedMemory } from "./shared-service";
import { MemoryEntryCard } from "./entry-card";

/** 与正式端「共同记忆」页一致：条目是链接，点进去看来源与确认状态。 */
export function SharedMemoryPage() {
  const { id = "" } = useParams();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const query = useSharedMemory(id);
  const state = query.data;
  const ready =
    !!state && state.member_count === 2 && state.enabled && state.peer_enabled;
  return (
    <div className="memory-page shared-memory-page">
      <header className="memory-header">
        <Link className="back" to="/settings/memory/spaces">
          <Icon name="back" size={16} /> 空间记忆
        </Link>
        <small className="page-kicker">SHARED MEMORY</small>
        <h1>共同记忆</h1>
        <p className="memory-intro">从共同经历里，慢慢看见你们的相处习惯。</p>
        <div className="memory-kicker">
          <Icon name="spaces" size={15} />
          {space?.name ?? "属于你们的空间"}
        </div>
      </header>

      {!state ? (
        <div className="memory-loading" role="status">
          <span className="memory-loading-line" />
          <span className="memory-loading-line" />
          <p>正在取回你们的共同记忆…</p>
        </div>
      ) : !ready ? (
        <div className="memory-empty-panel">
          <Icon name={state.member_count < 2 ? "partner" : "lock"} size={28} />
          <h2>
            {state.member_count < 2
              ? "等对方加入，一起留下回忆"
              : !state.enabled
                ? "共同记忆尚未开启"
                : "等对方开启共同记忆"}
          </h2>
          <p>
            需要双方都允许，才会从共同记录中整理记忆。对方的私人情绪不会被读取。
          </p>
          <Link
            className="button outline"
            to={
              state.member_count < 2 ? `/spaces/${id}/invite` : "/settings/ai"
            }
          >
            {state.member_count < 2 ? "邀请对方" : "查看授权设置"}
            <Icon name="arrow" size={16} />
          </Link>
        </div>
      ) : (
        <>
          {state.items.length ? (
            <section aria-label="共同模式">
              {state.items.map((item) => (
                <MemoryEntryCard
                  key={item.id}
                  item={item}
                  shared
                  to={`/settings/memory/spaces/${id}/${item.id}`}
                />
              ))}
            </section>
          ) : (
            <div className="memory-empty-panel">
              <Icon name="waves" size={32} />
              <h2>相处的默契，慢慢长出来</h2>
              <p>
                有足够的共同经历后，这里会整理反复出现的相处模式。不必为了形成记忆而刻意记录。
              </p>
            </div>
          )}
          <aside className="memory-source-note">
            <Icon name="notes" size={18} />
            <div>
              <strong>记忆跟着经历更新</strong>
              <p>
                修改或删除空间中的原记录，相关记忆也会随之更新；具体约定和心意仍留在原来的位置。
              </p>
            </div>
          </aside>
          <button
            className="memory-refresh"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            {query.isFetching ? "正在更新…" : "刷新共同记忆"}
          </button>
          <p className="quiet-note">
            <Icon name="info" size={16} />
            <span>演示数据：刷新页面后会回到初始状态，操作不会保存。</span>
          </p>
        </>
      )}
    </div>
  );
}
