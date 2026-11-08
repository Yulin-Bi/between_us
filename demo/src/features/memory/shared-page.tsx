import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";

/** 演示用的共同模式：不来自任何后端，刷新即恢复。 */
const demoPatterns = [
  {
    id: "demo-pattern-1",
    content: "你们习惯把散步当作忙碌之后重新靠近彼此的方式。",
    quote: "晚饭后一起去散步，慢慢聊今天的小事。",
    source: "心意卡",
  },
  {
    id: "demo-pattern-2",
    content: "对方忙的时候不追问，晚一点再聊，是你们默认的默契。",
    quote: "这周各自都很忙，说话变少了。想找个晚上一起吃顿饭。",
    source: "情绪海",
  },
  {
    id: "demo-pattern-3",
    content: "纪念日不必大费周章，一起做顿饭就算庆祝。",
    quote: "买菜回来我来做午饭。",
    source: "一起决定",
  },
];

/** 宣传演示（独立副本）才展示种子数据；仓库内 demo 保持空态供 e2e 使用。 */
const promo = import.meta.env.VITE_PROMO === "1";

export function SharedMemoryPage() {
  const { id = "" } = useParams();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const [confirmed, setConfirmed] = useState<string[]>([]);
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

      {!promo ? (
        <div className="memory-empty-panel">
          <Icon name="agent" size={28} />
          <h2>共同记忆，来自真实的相处</h2>
          <p>演示模式不生成共同记忆。</p>
        </div>
      ) : (
        <>
          <div className="section-heading">
            <h2>共同模式</h2>
            <small>{demoPatterns.length} 条</small>
          </div>

      {demoPatterns.map((pattern) => {
        const done = confirmed.includes(pattern.id);
        return (
          <article className="portrait-card memory-entry-card" key={pattern.id}>
            <div className="memory-entry-meta">
              <span>相处模式</span>
              <span className={done ? "is-confirmed" : ""}>
                {done ? "双方已确认" : "待双方确认"}
              </span>
            </div>
            <div className="memory-entry-body">
              <p>{pattern.content}</p>
            </div>
            <p className="memory-evidence">
              来自{pattern.source}：「{pattern.quote}」
            </p>
            <div className="memory-card-actions">
              <button
                type="button"
                className={done ? "" : "memory-primary-action"}
                disabled={done}
                onClick={() =>
                  setConfirmed((current) =>
                    current.includes(pattern.id)
                      ? current
                      : [...current, pattern.id],
                  )
                }
              >
                {done ? "已确认" : "符合我们的情况"}
              </button>
              <button
                type="button"
                onClick={() =>
                  setConfirmed((current) =>
                    current.filter((item) => item !== pattern.id),
                  )
                }
              >
                留待以后
              </button>
            </div>
          </article>
        );
      })}

      <p className="quiet-note">
        <Icon name="info" size={16} />
        <span>
          演示数据：这些模式来自本地示例，刷新页面后会回到初始状态；双方都允许时才会出现在这里。
        </span>
      </p>
      <Link className="text-action" to={"/spaces/" + id}>
        回到关系空间
        <Icon name="arrow" size={16} />
      </Link>
        </>
      )}
    </div>
  );
}
