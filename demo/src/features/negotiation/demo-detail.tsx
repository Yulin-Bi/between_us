import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useApp } from "../../app/provider";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { NegotiationProgress } from "./progress";

/** 仓库内 demo 的原始协商详情：e2e 依赖这里的「演示」文案与交互。 */export function DemoNegotiation() {
  const { id } = useParams();
  const { data, update } = useApp();
  const topic = data.topics.find((t) => t.id === id);
  const [brief, setBrief] = useState(topic?.brief ?? "");
  if (!topic) return <p role="alert">议题不存在或没有访问权限。</p>;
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
            <Button disabled={!brief.trim()} onClick={() => change(true)}>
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
