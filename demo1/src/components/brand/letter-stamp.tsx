/**
 * 狗猫邮政局：前端装饰层。素材只根据类型与稳定内容键选择，
 * 不会每次渲染随机变化，也不影响发送、授权或数据库模型。
 * 后续后端只需保存 selectedStampId（可选），让发送时永久固定。
 */
export type LetterStampKind =
  "welcome" | "life" | "emotion" | "invitation" | "note";
export type LetterStampId =
  | "welcome-envelope"
  | "welcome-heart"
  | "life-calendar"
  | "life-note"
  | "emotion-heart"
  | "emotion-moon"
  | "invitation-coffee"
  | "invitation-calendar"
  | "note-letter"
  | "note-brand";
const groups: Record<LetterStampKind, readonly LetterStampId[]> = {
  welcome: ["welcome-envelope", "welcome-heart"],
  life: ["life-calendar", "life-note"],
  emotion: ["emotion-heart", "emotion-moon"],
  invitation: ["invitation-coffee", "invitation-calendar"],
  note: ["note-letter", "note-brand"],
};
/** 与 JS 运行平台无关的稳定选择；相同信件刷新后不会改变邮票。 */
export function chooseLetterStamp(
  kind: LetterStampKind,
  stableId: string,
): LetterStampId {
  let hash = 2166136261;
  for (let i = 0; i < stableId.length; i++) {
    hash ^= stableId.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  const options = groups[kind];
  return options[(hash >>> 0) % options.length];
}
export function LetterStamp({
  kind,
  stableId,
  selectedId,
  compact = false,
}: {
  kind: LetterStampKind;
  stableId: string;
  selectedId?: LetterStampId;
  compact?: boolean;
}) {
  const options = groups[kind];
  // Do not trust ids read from future backend unless valid for this letter type.
  const id =
    selectedId && options.includes(selectedId)
      ? selectedId
      : chooseLetterStamp(kind, stableId);
  return (
    <span
      className={`dogcat-letter-stamp${compact ? " is-compact" : ""}`}
      aria-hidden="true"
    >
      <img
        src={`/assets/dogcat/stamps/${id}.webp`}
        alt=""
        loading="lazy"
        decoding="async"
      />
    </span>
  );
}
