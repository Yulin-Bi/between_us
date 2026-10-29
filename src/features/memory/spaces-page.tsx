import { Link, Navigate, useParams } from "react-router-dom";
import { FeatureRow } from "../../components/prototype";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { kinds } from "../../lib/domain";
import { useSpaces } from "../spaces/service";

export function SpaceMemoriesPage() {
  const { spaces, loading, error, refresh } = useSpaces();
  return (
    <div className="memory-page">
      <header className="memory-header">
        <Link className="back" to="/settings">
          <Icon name="back" size={16} /> 我的
        </Link>
        <h1>空间记忆</h1>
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
        <div className="memory-entry-list">
          {spaces.map((space) => (
            <FeatureRow
              key={space.id}
              to={`/settings/memory/spaces/${space.id}`}
              icon="spaces"
              title={space.name}
              description={kinds[space.type]}
            />
          ))}
        </div>
      ) : (
        <div className="empty">
          <p>还没有关系空间。</p>
          <Link to="/spaces">前往关系空间</Link>
        </div>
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
