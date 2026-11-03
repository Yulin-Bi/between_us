import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { DecisionHero } from "../../components/prototype";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { demo } from "../../lib/client";
import { BrandIllustration } from "../../components/brand/assets";
import { Icon } from "../../components/ui/icons";
import { NegotiationProgress } from "./progress";
export function Negotiations({ compose = false }: { compose?: boolean }) {
  const { id = "" } = useParams();
  const { data, update } = useApp();
  const [topic, setTopic] = useState("");
  const navigate = useNavigate();
  const topics = data.topics.filter((t) => t.relationship_id === id);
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
      {!compose && <small className="page-kicker">TOGETHER · DISCUSS</small>}
      <h1>{compose ? "你想商量什么？" : "一起决定"}</h1>
      <p className="page-intro">
        {compose
          ? "用一句话描述这次需要一起解决的事，之后可以各自补充想法。"
          : "把重要的事说清楚，不需要在同一刻就做出决定。"}
      </p>
      {!compose && <DecisionHero />}
      {compose && (
        <form
          className="topic-composer form"
          onSubmit={(e) => {
            e.preventDefault();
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
                  status: "等待对方参与",
                },
              ],
            });
            setTopic("");
            navigate(`/spaces/${id}/negotiations`);
          }}
        >
          <label>
            商量的主题
            <input
              required
              maxLength={120}
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="例如：周末一起做点什么？"
            />
          </label>
          <p className="help">
            发起议题不等于对方已经同意，对方可以自由选择是否参与。
          </p>
          <Button disabled={!demo || !topic.trim()}>发起议题</Button>
        </form>
      )}
      {compose && (
        <div className="card step-card">
          <h2>接下来会发生什么？</h2>
          <div className="step-row">
            <span className="step-index active">1</span>
            <div>
              <strong>对方选择是否参与</strong>
              <p>通知对方有一件想商量的事，不展示你的私人记录。</p>
            </div>
          </div>
          <div className="step-row">
            <span className="step-index">2</span>
            <div>
              <strong>各自整理想法</strong>
              <p>按个人预设权限决定 Mango 可以使用哪些内容。</p>
            </div>
          </div>
          <div className="step-row">
            <span className="step-index">3</span>
            <div>
              <strong>查看建议，双方决定</strong>
              <p>双方确认同一方案后才生成共同约定。</p>
            </div>
          </div>
        </div>
      )}
      {!compose && (
        <>
          <div className="section-heading">
            <h2>现在需要你做的事</h2>
            <small>目前没有待办</small>
          </div>
          <div className="card">
            <p className="card-caption">没有需要你立即确认的议题。</p>
          </div>
          <div className="section-heading">
            <h2>全部商量</h2>
            <Link to={`/spaces/${id}/negotiations/new`}>
              <Icon name="plus" size={15} /> 发起
            </Link>
          </div>
          {!topics.length && (
            <div className="empty">
              <h3>还没有议题</h3>
              <p>先写下想商量的事，再邀请对方自愿参与。</p>
            </div>
          )}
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
          <div className="floating">
            <Button asChild>
              <Link to={`/spaces/${id}/negotiations/new`}>
                <Icon name="plus" size={17} />
                发起一件想商量的事
              </Link>
            </Button>
          </div>
          <p className="privacy-footnote">
            <Icon name="lock" size={16} />
            私人记录不会直接展示给对方；共享建议需要双方确认。
          </p>
        </>
      )}
    </div>
  );
}
export function Negotiation() {
  const { id } = useParams();
  const { data, update } = useApp();
  const topic = data.topics.find((t) => t.id === id);
  const [brief, setBrief] = useState(topic?.brief ?? "");
  if (!demo || !topic) return <p role="alert">议题不存在或没有访问权限。</p>;
  const change = (approved: boolean) =>
    update({
      ...data,
      topics: data.topics.map((t) =>
        t.id === id
          ? {
              ...t,
              brief,
              approved,
              status: approved ? "等待对方参与" : "等待对方参与",
            }
          : t,
      ),
    });
  return (
    <div className="negotiation-page">
      <Link
        className="back"
        to={"/spaces/" + topic.relationship_id + "/negotiations"}
      >
        <Icon name="back" size={17} /> 全部议题
      </Link>
      <h1>{topic.topic}</h1>
      <span className="pill">{topic.status}</span>
      <NegotiationProgress status="INVITED" />
      <section className="negotiation-stage form">
        <h2>我对这件事的看法</h2>
        <p>先写下自己的想法。只有明确提交后，才会进入双方协调的流程。</p>
        <label>
          我对这件事的看法
          <textarea
            maxLength={2000}
            value={brief}
            disabled={topic.approved}
            onChange={(e) => setBrief(e.target.value)}
            placeholder="我希望……我愿意……"
          />
        </label>
        {!topic.approved ? (
          <>
            <Button
              disabled={!brief.trim()}
              onClick={() => change(true)}
            >
              提交我的想法（演示）
            </Button>
          </>
        ) : (
          <Button
            variant="outline"
            onClick={() => {
              change(false);
            }}
          >
            撤回我的想法
          </Button>
        )}
      </section>
      <div className="empty">
        {topic.approved
          ? "等待另一方明确授权。Demo 不会代替对方同意。"
          : "双方均可自由选择是否参与。"}
        <p>未获得双方授权，不生成提案、不创建任务。</p>
      </div>
    </div>
  );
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
