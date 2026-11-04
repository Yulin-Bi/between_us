import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";
export function SharedMemoryPage() {
  const { id = "" } = useParams();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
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

      {
        <div className="memory-empty-panel">
          <Icon name="agent" size={28} />
          <h2>共同记忆，来自真实的相处</h2>
          <p>演示模式不生成共同记忆。</p>
        </div>
      }
    </div>
  );
}
