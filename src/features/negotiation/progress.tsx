const stages = ["邀请参与", "整理双方想法", "生成建议", "双方决定"];
const positions: Record<string, number> = {
  INVITED: 0,
  COLLECTING: 1,
  READY: 2,
  GENERATING: 2,
  PROPOSAL_PENDING: 3,
  AGREED: 3,
};
export function NegotiationProgress({ status }: { status: string }) {
  const current = positions[status];
  if (current === undefined)
    return (
      <p className="progress-ended">
        本轮已结束，不再推进。历史内容不代表新的授权。
      </p>
    );
  return (
    <div className="decision-progress">
      <progress max={4} value={current + 1} aria-label="协商进度" />
      <div className="row">
        <small>当前第 {current + 1} / 4 阶段</small>
        <span aria-current="step">
          {status === "AGREED" ? "双方已确认" : stages[current]}
        </span>
      </div>
    </div>
  );
}
