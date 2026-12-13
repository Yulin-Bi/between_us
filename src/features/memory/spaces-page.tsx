import { Link, Navigate, useParams } from "react-router-dom";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import { kinds } from "../../lib/domain";
import { useSpaces } from "../spaces/service";
import { useSharedMemoryOverview } from "./shared-service";

const cardTones = ["tone-sage", "tone-rose", "tone-blue", "tone-oat"] as const;

export function SpaceMemoriesPage() {
  const { spaces, loading, error, refresh } = useSpaces();
  const relationshipSpaces = spaces.filter((s) => !s.is_companion);
  const overview = useSharedMemoryOverview();
  const states = new Map(overview.data?.map((s) => [s.relationship_id, s]));

  return (
    <div className="memory-page">
      <header className="memory-header d1-mem-header">
        <Link className="back" to="/settings">
          <Icon name="back" size={16} /> 我的
        </Link>
        <h1>空间记忆</h1>
      </header>

      {loading ? (
        <Loading label="正在读取空间记忆" />
      ) : error ? (
        <div className="memory-error" role="alert">
          <p>空间读取失败，请重试。</p>
          <Button variant="ghost" onClick={() => void refresh()}>
            重新载入
          </Button>
        </div>
      ) : relationshipSpaces.length ? (
        <div className="memory-overview">
          {relationshipSpaces.map((space, idx) => {
            const state = states.get(space.id);
            const tone = cardTones[idx % cardTones.length];
            const updatedStr = state?.updated_at
              ? new Date(state.updated_at).toLocaleDateString("zh-CN", {
                  month: "numeric",
                  day: "numeric",
                  timeZone: "Asia/Shanghai",
                })
              : "";
            const status = !state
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
            const rightText = state?.pending_count
              ? `${state.pending_count} 条待确认`
              : status;

            return (
              <Link
                className={`memory-overview-card d1-space-mem-card ${tone}`}
                key={space.id}
                to={`/settings/memory/spaces/${space.id}`}
              >
                <div className="memory-overview-topline">
                  <span>
                    <Icon name="spaces" size={17} />
                    {kinds[space.type]}
                  </span>
                  <span>{rightText}</span>
                </div>
                <h2>
                  {space.name} <Icon name="next" size={16} />
                </h2>
                <p>
                  {status}
                  {updatedStr ? ` · 最近整理于 ${updatedStr}` : ""}
                </p>
              </Link>
            );
          })}
        </div>
      ) : (
        <div className="portrait-empty d1-surface-card">
          <img
            className="d1-empty-art"
            src="/assets/dogcat/scenes-new/dogcat-empty-notes-light.webp"
            alt=""
            aria-hidden="true"
          />
          <p>还没有双人关系空间。</p>
          <Link className="button outline" to="/spaces">
            前往关系空间
          </Link>
        </div>
      )}
      {overview.isError && (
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
