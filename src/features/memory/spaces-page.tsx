import { Link, Navigate, useParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { kinds } from "../../lib/domain";
import { useSpaces } from "../spaces/service";
import { useSharedMemoryOverview } from "./shared-service";
import { demo } from "../../lib/client";

export function SpaceMemoriesPage() {
  const { spaces, loading, error, refresh } = useSpaces();
  const overview = useSharedMemoryOverview();
  const states = new Map(overview.data?.map((s) => [s.relationship_id, s]));
  return (
    <div className="memory-page">
      <header className="memory-header">
        <Link className="back" to="/settings">
          <Icon name="back" size={16} /> 我的
        </Link>
        <small className="page-kicker">SHARED MEMORY</small>
        <h1>空间记忆</h1>
        <p className="memory-intro">每段关系，都有慢慢形成的相处方式。</p>
      </header>
      {loading ? (
        <p role="status">加载中…</p>
      ) : error ? (
        <div className="memory-error" role="alert">
          <p>空间读取失败，请重试。</p>
          <Button variant="ghost" onClick={() => void refresh()}>
            重新载入
          </Button>
        </div>
      ) : spaces.length ? (
        <div className="memory-space-list">
          {spaces.map((space) => {
            const state = states.get(space.id);
            const status = demo
              ? "演示模式"
              : !state
                ? overview.isError
                  ? "状态暂时不可用"
                  : "正在读取状态…"
                : state.member_count < 2
                  ? "等待对方加入"
                  : !state.enabled
                    ? "尚未开启"
                    : !state.peer_enabled
                      ? "等待对方开启"
                      : state.pattern_count
                        ? `${state.pattern_count} 条共同模式`
                        : "等待相处中的发现";
            return (
              <Link
                className="memory-space-card"
                key={space.id}
                to={`/settings/memory/spaces/${space.id}`}
              >
                <div className="memory-space-topline">
                  <span className="memory-category">
                    <Icon name="spaces" size={17} />
                    {kinds[space.type]}
                  </span>
                  <Icon name="next" size={18} />
                </div>
                <h2>{space.name}</h2>
                <div className="memory-space-summary">
                  <span>{status}</span>
                  {!!state?.pending_count && (
                    <span className="memory-pending-count">
                      {state.pending_count} 条待确认
                    </span>
                  )}
                </div>
                {state?.updated_at && (
                  <small>
                    最近整理于{" "}
                    {new Date(state.updated_at).toLocaleDateString("zh-CN", {
                      timeZone: "Asia/Shanghai",
                    })}
                  </small>
                )}
              </Link>
            );
          })}
        </div>
      ) : (
        <div className="empty">
          <p>还没有关系空间。</p>
          <Link to="/spaces">前往关系空间</Link>
        </div>
      )}
      {overview.isError && !demo && (
        <p className="memory-error" role="alert">
          记忆状态暂时未能读取。
          <button
            className="text-action"
            onClick={() => void overview.refetch()}
          >
            重试
          </button>
        </p>
      )}
      <aside className="memory-source-note">
        <Icon name="words" size={18} />
        <p>
          这里留下共同经历中的模式与默契。具体的心意、约定和协商，仍在各自的关系空间里。
        </p>
      </aside>
    </div>
  );
}

export function LegacySharedMemoryRedirect() {
  const { id } = useParams();
  return (
    <Navigate
      to={id ? `/settings/memory/spaces/${id}` : "/settings/memory/spaces"}
      replace
    />
  );
}
