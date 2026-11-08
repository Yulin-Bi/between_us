import { useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";

/** 对方已经写好的想法：演示里按主题给一段固定内容。 */
const partnerThoughts: Record<string, string> = {
  "demo-topic-weekend":
    "我周六上午也可以，不过想睡到自然醒，九点半出发可以吗？买菜回来我来做午饭。",
};
const fallbackThought = "我看了你的想法，基本都同意，细节可以再聊。";

const plan = {
  title: "周六上午，一起去菜市场",
  summary:
    "把时间定在九点半，既不用太早起，也赶得上人少的时候。买完菜回家做午饭，把这半天留给两个人。",
  points: [
    "九点半在小区门口碰面，逛一小时左右",
    "买菜不设预算上限，看到想吃的就买",
    "回家一起做午饭，谁先到家谁先洗菜",
  ],
};

export function NegotiationDetail({ topicId }: { topicId: string }) {
  const { data, update } = useApp();
  const topic = data.topics.find((t) => t.id === topicId);
  const [brief, setBrief] = useState(topic?.brief ?? "");
  const [confirmed, setConfirmed] = useState(false);
  const [adjusting, setAdjusting] = useState(false);
  const [adjustment, setAdjustment] = useState("");
  if (!topic)
    return (
      <div className="negotiation-page">
        <p role="alert">议题不存在或没有访问权限。</p>
      </div>
    );
  const submitted = topic.approved;
  const partnerThought = partnerThoughts[topic.id] ?? fallbackThought;
  const saveBrief = () =>
    update({
      ...data,
      topics: data.topics.map((t) =>
        t.id === topic.id ? { ...t, brief, approved: true } : t,
      ),
    });
  return (
    <div className="negotiation-page demo-negotiation">
      <Link
        className="back"
        to={"/spaces/" + topic.relationship_id + "/negotiations"}
      >
        <Icon name="back" size={17} /> 全部商量
      </Link>
      <small className="page-kicker">TOGETHER · DISCUSS</small>
      <h1>{topic.topic}</h1>
      <p className="page-intro">
        {confirmed
          ? "方案已确认，共同约定已经生成。"
          : submitted
            ? "两个人都写下了想法，可以看看整理好的方案。"
            : "先写下你的想法，对方稍后也会参与。"}
      </p>

      <ol className="demo-steps">
        <li className={submitted ? "is-done" : "is-current"}>
          <Icon name="check" size={14} /> 写下我的想法
        </li>
        <li className={submitted ? "is-done" : ""}>
          <Icon name="user" size={14} /> 对方参与
        </li>
        <li className={confirmed ? "is-done" : submitted ? "is-current" : ""}>
          <Icon name="check" size={14} /> 确认方案
        </li>
      </ol>

      <div className="section-heading">
        <h2>现在需要你做的事</h2>
      </div>
      {confirmed ? (
        <div className="card demo-confirmed">
          <span className="feature-figure">
            <Icon name="check" size={20} />
          </span>
          <div>
            <span className="pill">已生成共同约定</span>
            <h2>{plan.title}</h2>
            <p className="card-caption">
              约定已出现在「我们的约定」里，双方都可以随时回看。
            </p>
            <Button asChild variant="outline">
              <Link to={"/spaces/" + topic.relationship_id + "/tasks"}>
                查看这项共同约定
              </Link>
            </Button>
          </div>
        </div>
      ) : !submitted ? (
        <form
          className="card form"
          onSubmit={(event) => {
            event.preventDefault();
            saveBrief();
          }}
        >
          <h2>先写下你的想法</h2>
          <p className="card-caption">
            不需要写得很完整，对方看到的是整理后的版本。
          </p>
          <label>
            我对这件事的看法
            <textarea
              maxLength={2000}
              value={brief}
              onChange={(event) => setBrief(event.target.value)}
              placeholder="我希望……我愿意……"
            />
          </label>
          <Button disabled={!brief.trim()}>提交我的想法</Button>
        </form>
      ) : (
        <div className="card">
          <h2>对方也写完了</h2>
          <p className="card-caption">
            两个人的想法都到齐了，可以确认下方整理好的方案，也可以再调整一次。
          </p>
          <Button onClick={() => setConfirmed(true)}>确认这个方案</Button>
        </div>
      )}

      <div className="section-heading">
        <h2>两个人的想法</h2>
      </div>
      <div className="demo-thoughts">
        <article className="card demo-thought">
          <div className="demo-thought-head">
            <span className="demo-avatar">
              <Icon name="user" size={15} />
            </span>
            <b>我</b>
            <span>{submitted ? "已提交" : "草稿"}</span>
          </div>
          <p>{brief.trim() || "还没有写下想法。"}</p>
        </article>
        <article className="card demo-thought is-peer">
          <div className="demo-thought-head">
            <span className="demo-avatar">
              <Icon name="words" size={15} />
            </span>
            <b>对方</b>
            <span>{submitted ? "已参与" : "等待参与"}</span>
          </div>
          <p>{submitted ? partnerThought : "对方还没有写下想法。"}</p>
        </article>
      </div>

      <div className="section-heading">
        <h2>整理好的方案</h2>
        <small>来自双方已授权的想法</small>
      </div>
      <article className="card demo-plan">
        <span className="pill">Mango 整理</span>
        <h2>{plan.title}</h2>
        <p className="card-caption">{plan.summary}</p>
        <ol className="demo-plan-points">
          {plan.points.map((point, index) => (
            <li key={point}>
              <span className="step-index">{index + 1}</span>
              <span>{point}</span>
            </li>
          ))}
        </ol>
        {adjusting && (
          <label>
            还想怎么调整？
            <textarea
              maxLength={500}
              value={adjustment}
              onChange={(event) => setAdjustment(event.target.value)}
              placeholder="例如：把时间改到十点"
            />
          </label>
        )}
        <div className="demo-plan-actions">
          <Button
            variant="outline"
            onClick={() => setAdjusting((value) => !value)}
          >
            <Icon name="pencil" size={16} />
            {adjusting ? "收起" : "还想调整"}
          </Button>
          <Button disabled={confirmed} onClick={() => setConfirmed(true)}>
            {confirmed ? "已确认" : "接受并生成约定"}
          </Button>
        </div>
      </article>

      <p className="quiet-note">
        <Icon name="info" size={16} />
        <span>演示数据：刷新页面后会回到初始状态，操作不会保存。</span>
      </p>
    </div>
  );
}
