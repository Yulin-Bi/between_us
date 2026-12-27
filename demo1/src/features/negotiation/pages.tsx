import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { BrandIllustration } from "../../components/brand/assets";
import { Icon } from "../../components/ui/icons";
import { NegotiationDetail } from "./detail";

export function Negotiations({ compose = false }: { compose?: boolean }) {
  const { id = "" } = useParams();
  const { data, update } = useApp();
  const [topic, setTopic] = useState("");
  const navigate = useNavigate();
  const topics = data.topics.filter((t) => t.relationship_id === id);
  const pendingTopic = topics[0];

  return (
    <div className="negotiation-page">
      <div className="prototype-top">
        <Link
          className="back"
          to={"/spaces/" + id + (compose ? "/negotiations" : "")}
        >
          <Icon name="back" size={17} /> {compose ? "全部商量" : "回到空间"}
        </Link>
      </div>
      <div className="d1-title-action-row">
        <h1>{compose ? "你想商量什么？" : "一起决定"}</h1>
        {!compose && (
          <Link
            className="d1-icon-circle"
            to={`/spaces/${id}/negotiations/new`}
            aria-label="发起商量"
            title="发起商量"
          >
            <svg
              width="19"
              height="19"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.05"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 5.25v13.5M5.25 12h13.5" />
            </svg>
          </Link>
        )}
      </div>
      {compose && (
        <>
          <form
            className="d1-journal-composer d1-topic-composer"
            onSubmit={(e) => {
              e.preventDefault();
              if (!topic.trim()) return;
              update({
                ...data,
                topics: [
                  ...data.topics,
                  {
                    id: crypto.randomUUID(),
                    relationship_id: id,
                    topic: topic.trim(),
                    brief: "",
                    approved: false,
                    status: "有一份建议等你决定",
                  },
                ],
              });
              setTopic("");
              navigate(`/spaces/${id}/negotiations`);
            }}
          >
            <label className="d1-journal-field">
              <span className="sr-only">商量的主题</span>
              <textarea
                aria-label="商量的主题"
                required
                rows={3}
                maxLength={120}
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="写一件想一起商量的事，例如：周末去哪里散步？"
              />
            </label>
            <div className="d1-journal-bar">
              <div className="d1-journal-bar-left">
                <small className="d1-journal-count">
                  {topic.length} / 120
                </small>
              </div>
              <div className="d1-journal-bar-right">
                <Button
                  className="d1-journal-save"
                  disabled={!topic.trim()}
                >
                  发起
                </Button>
              </div>
            </div>
          </form>

          <div className="d1-mini-flow" aria-label="商量流程">
            <div className="d1-mini-flow-steps">
              <span>
                <i>1</i>邀请对方
              </span>
              <em aria-hidden="true">→</em>
              <span>
                <i>2</i>各自整理
              </span>
              <em aria-hidden="true">→</em>
              <span>
                <i>3</i>共同决定
              </span>
            </div>
          </div>
        </>
      )}
      {!compose && (
        <>
          <div className="section-heading">
            <h2>现在需要你做的事</h2>
            <small>{pendingTopic ? "1 项待查看" : "目前没有待办"}</small>
          </div>
          {pendingTopic ? (
            <div className="d1-group">
              <Link
                className="prototype-feature"
                to={"/negotiations/" + pendingTopic.id}
              >
                <span className="feature-figure">
                  <Icon name="discuss" />
                </span>
                <span>
                  <strong>{pendingTopic.topic}</strong>
                  <small>有一份共同建议等你查看与确认</small>
                </span>
                <Icon name="next" size={18} />
              </Link>
            </div>
          ) : (
            <div className="d1-surface-card">
              <p className="card-caption" style={{ margin: 0 }}>
                没有需要你立即确认的议题。
              </p>
            </div>
          )}

          <div className="section-heading">
            <h2>全部商量</h2>
            <small>{topics.length} 个议题</small>
          </div>
          {!topics.length ? (
            <div className="empty">
              <BrandIllustration name="negotiation" />
              <h3>还没有议题</h3>
              <p>先写下想商量的事，再邀请对方自愿参与。</p>
            </div>
          ) : (
            <div className="d1-group">
              {topics.map((t) => (
                <Link
                  className="prototype-feature"
                  to={"/negotiations/" + t.id}
                  key={t.id}
                >
                  <span className="feature-figure">
                    <Icon name="discuss" />
                  </span>
                  <span>
                    <strong>{t.topic}</strong>
                    <small>{t.status}</small>
                  </span>
                  <Icon name="next" size={18} />
                </Link>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export function Negotiation() {
  const { id = "" } = useParams();
  return <NegotiationDetail topicId={id} />;
}

export function Tasks() {
  const { id } = useParams();
  return (
    <div className="negotiation-page">
      <Link className="back" to={"/spaces/" + id}>
        <Icon name="back" size={17} /> 回到空间
      </Link>
      <h1>我们的约定</h1>
      <p>只有两个人都认可同一版提案，约定才会出现在这里。</p>
      <div className="empty">
        暂时没有共同约定。<p>从一场愿意倾听彼此的商量开始。</p>
        <BrandIllustration name="shared-plans" />
        <Button asChild variant="outline">
          <Link to={"/spaces/" + id + "/negotiations"}>一起商量</Link>
        </Button>
      </div>
    </div>
  );
}
