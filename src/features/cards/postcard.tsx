import { Icon } from "../../components/ui/icons";
import { MoodSticker } from "../../components/brand/dogcat";
export const cardTemplates = {
  meet: {
    title: "一起见面",
    hint: "咖啡 · 散步 · 一顿饭",
    text: "这周找个时间一起喝杯咖啡吧，时间由你来定。",
    icon: "meet",
  },
  plan: {
    title: "一起计划",
    hint: "旅行 · 活动 · 新安排",
    text: "有个想一起去的地方，找时间商量一下行程好吗？",
    icon: "plan",
  },
  words: {
    title: "想说的话",
    hint: "关心 · 感谢 · 一句邀请",
    text: "谢谢你最近的照顾。想找个时间，好好和你聊聊。",
    icon: "words",
  },
} as const;
export type CardTemplate = keyof typeof cardTemplates;
/**
 * 邀请的时间和地点由发送方写在正文里（后端只保存一段共享正文）。
 * 这里只在展示层把它们拆出来，方便接收方一眼看到关键信息；存储内容不变。
 */
/** ISO 日期（2026-10-25）→ 友好中文（10月25日 周六）；非 ISO 原样返回。 */
export function formatWhen(when: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(when)) {
    const d = new Date(when + "T00:00:00");
    const weekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
    return `${d.getMonth() + 1}月${d.getDate()}日 ${weekdays[d.getDay()]}`;
  }
  return when;
}

export function splitInviteMeta(content: string) {
  const when: string[] = [];
  const where: string[] = [];
  const rest: string[] = [];
  for (const line of content.split("\n")) {
    const trimmed = line.trim();
    if (/^(时间|when)\s*[:：]/i.test(trimmed))
      when.push(trimmed.replace(/^(时间|when)\s*[:：]\s*/i, ""));
    else if (/^(地点|where)\s*[:：]/i.test(trimmed))
      where.push(trimmed.replace(/^(地点|where)\s*[:：]\s*/i, ""));
    else rest.push(line);
  }
  return {
    text: rest.join("\n").trim(),
    when: when.filter(Boolean).join(" · "),
    where: where.filter(Boolean).join(" · "),
  };
}
export function Postcard({
  content,
  template = "words",
  date,
  preview = false,
  signer,
  status,
}: {
  content: string;
  template?: CardTemplate;
  date?: string;
  preview?: boolean;
  signer?: string;
  status?: string;
}) {
  const invite = template !== "words";
  const meta = invite ? splitInviteMeta(content) : { text: content, when: "", where: "" };
  const sample = invite
    ? "这周找个下午，一起喝杯咖啡好吗？"
    : "最近想起你，想问问你的近况。";
  const message = meta.text || sample;
  const inviteState =
    status === "accepted"
      ? "已接受"
      : status === "declined"
        ? "已婉拒"
        : status === "revise"
          ? "需调整"
          : status === "withdrawn"
            ? "已撤回"
            : "需要回应";
  return (
    <div
      className={`postcard postcard-${template}${preview ? " live-postcard" : ""}`}
      aria-label={preview ? "卡片实时预览" : "卡片内容"}
    >
      <div className="postcard-top">
        <span className="letter-cap">
          {invite ? "A LITTLE INVITATION" : "A NOTE FOR YOU"}
        </span>
        {date && (
          <time dateTime={date} className="letter-cap postcard-date">
            {new Date(date).toLocaleDateString("zh-CN")}
          </time>
        )}
      </div>
      <p className="postcard-message">{message}</p>
      {invite && (meta.when || meta.where) && (
        <div className="invite-meta">
          {meta.when && (
            <div>
              <Icon name="calendar" size={17} />
              <span>{formatWhen(meta.when)}</span>
            </div>
          )}
          {meta.where && (
            <div>
              <Icon name="home" size={17} />
              <span>{meta.where}</span>
            </div>
          )}
        </div>
      )}
      <footer>
        <span className="postcard-kind">
          {invite ? `小邀请 · ${inviteState}` : "心意卡 · 无需确认"}
        </span>
        <div className="letter-sign">
          <span>{signer || "知间朋友"}</span>
          <MoodSticker mood={invite ? "期待" : "开心"} decorative />
        </div>
      </footer>
    </div>
  );
}
