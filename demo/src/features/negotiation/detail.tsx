import { useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { NegotiationProgress } from "./progress";

/** 演示用的共同建议：结构照线上「共同建议」卡片，内容按议题给一份示例。 */
const proposals: Record<
  string,
  { title: string; description: string; rationale: string; brief: string }
> = {
  "demo-topic-move": {
    title: "先各自想清楚，再用三个月做准备",
    description:
      "这个月各自把顾虑写下来；下个月一起去看一次城市和住处；三个月内做决定，期间谁都可以随时喊停。",
    rationale:
      "搬家不是非黑即白的选择。先把「不确定」说出来，再决定要不要一起承担；期间保留退出的余地，反而更容易说出真实想法。",
    brief:
      "我最近在认真考虑换一份工作。如果去杭州，我希望我们能一起过去；但我不想让你因为我的选择而勉强自己。",
  },
};

const fallback = {
  title: "先定一个双方都方便的时间",
  description: "各自说一个方便的时间段，取交集；如果没有交集，再各让一步。",
  rationale: "先确认时间，再讨论细节，通常比一上来就谈方案更容易推进。",
  brief: "我这边工作日的晚上都可以，周末需要提前约。",
};

export function NegotiationDetail({ topicId }: { topicId: string }) {
  const { data } = useApp();
  const topic = data.topics.find((t) => t.id === topicId);
  const proposal = proposals[topicId] ?? fallback;
  const [status, setStatus] = useState<"pending" | "mine" | "agreed">(
    "pending",
  );
  const [showHistory, setShowHistory] = useState(false);
  if (!topic)
    return (
      <div className="negotiation-page">
        <p role="alert">议题不存在或没有访问权限。</p>
      </div>
    );
  return (
    <div className="negotiation-page">
      <div className="prototype-top">
        <Link
          className="back"
          to={"/spaces/" + topic.relationship_id + "/negotiations"}
        >
          <Icon name="back" size={17} /> 全部商量
        </Link>
        <span className={"pill" + (status === "agreed" ? "" : " warm")}>
          {status === "agreed" ? "双方已确认" : "有一份建议等你决定"}
        </span>
      </div>
      <small className="page-kicker">OUR CONVERSATION</small>
      <h1>{topic.topic}</h1>
      <p className="page-intro">
        不需要学习协商术语，当前需要你完成的事情会直接出现在这里。
      </p>
      <NegotiationProgress status={status === "agreed" ? "AGREED" : "PROPOSAL_PENDING"} />
      <div className="section-heading">
        <h2>协商进行到哪一步</h2>
        <small>第 1 版</small>
      </div>
      <ol className="demo-steps">
        {["邀请参与", "整理想法", "共同建议", "双方决定"].map(
          (stage) => (
            <li
              key={stage}
              className={
                stage === "双方决定" ? "is-current" : "is-done"
              }
            >
              {stage === "双方决定" ? "● " : "✓ "}
              {stage}
            </li>
          ),
        )}
      </ol>
      <div className="section-heading">
        <h2>当前这一步</h2>
        <small>第 1 版</small>
      </div>
      <div className="timeline-card">
        <span className={"pill" + (status === "agreed" ? "" : " warm")}>
          {status === "agreed"
            ? "双方已确认 · 第 1 版"
            : "共同建议 · 第 1 版"}
        </span>
        <h3>{proposal.title}</h3>
        <p>{proposal.description}</p>
        {status === "agreed" && (
          <p className="card-caption">
            这份共同建议已经得到双方认可，实际安排可以在「我们的约定」中查看。
          </p>
        )}
        <p className="card-caption">{proposal.rationale}</p>
        {status !== "agreed" && (
          <>
            <div className="line" />
            <div className="row between">
              <span className="source">
                已同意：{status === "mine" ? 1 : 0} / 2
              </span>
              <span className="pill">只有双方同意才成为约定</span>
            </div>
          </>
        )}
      </div>
      {status === "agreed" ? (
        <>
          <Link
            className="accepted-agreement-link"
            to={"/spaces/" + topic.relationship_id + "/tasks"}
          >
            <Icon name="check" size={17} /> 查看我们的约定{" "}
            <Icon name="next" size={17} />
          </Link>
          <details
            className="negotiation-history"
            open={showHistory}
            onToggle={(event) => setShowHistory(event.currentTarget.open)}
          >
            <summary>
              回看这次协商
              <Icon name="next" size={16} />
            </summary>
            <div className="history-panel">
              <p className="tiny-label">
                经过 1 版讨论，双方在这一版达成一致；双方的想法互相不可见。
              </p>
              <div className="history-versions">
                <div className="history-version">
                  <span className="pill muted">第 1 版 · 我的想法</span>
                  <p className="history-brief">{proposal.brief}</p>
                </div>
              </div>
            </div>
          </details>
        </>
      ) : status === "mine" ? (
        <p className="privacy-footnote">
          <Icon name="check" size={16} />
          你已同意这一版，等待对方独立确认。
        </p>
      ) : (
        <>
          <div className="section-heading">
            <h2>你觉得这个安排怎么样？</h2>
          </div>
          <div className="row">
            <Button className="grow" onClick={() => setStatus("mine")}>
              愿意
            </Button>
            <Button
              className="grow"
              variant="outline"
              onClick={() => setStatus("mine")}
            >
              想调整
            </Button>
          </div>
        </>
      )}
      {status === "mine" && (
        <div className="row">
          <Button variant="outline" onClick={() => setStatus("agreed")}>
            演示：对方也确认了
          </Button>
        </div>
      )}
      <p className="quiet-note">
        <Icon name="info" size={16} />
        <span>演示数据：刷新页面后会回到初始状态，操作不会保存。</span>
      </p>
    </div>
  );
}
