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

/** 心意卡 / 小邀请实时预览：与列表页 .d1-heart-card 保持完全统一的现代纸卡外观 */
export function Postcard({
  content,
  template = "words",
  date,
  preview = false,
  signer,
  mood,
}: {
  content: string;
  template?: CardTemplate;
  date?: string;
  preview?: boolean;
  signer?: string;
  mood?: "肯定" | "平静" | "期待" | "想念";
}) {
  const invite = template !== "words";
  const meta = invite
    ? splitInviteMeta(content)
    : { text: content, when: "", where: "" };
  const sample = invite
    ? "这周找个下午，一起喝杯咖啡好吗？"
    : "最近想起你，想问问你的近况。";
  const isPlaceholder = !meta.text;
  const message = meta.text || sample;

  return (
    <article
      className={`d1-heart-card ${invite ? "is-invite" : "is-message"} d1-heart-preview-card`}
      aria-label={preview ? "卡片实时预览" : "卡片内容"}
    >
      <header className="d1-heart-head">
        <span className="d1-heart-from">
          <Icon name="cards" size={13} />
          <span>
            {signer || "知间朋友"} · {invite ? "小邀请" : "心里话"}
          </span>
        </span>
        <div className="d1-heart-head-right">
          {date ? (
            <time dateTime={date} className="d1-heart-preview-date">
              {new Date(date).toLocaleDateString("zh-CN")}
            </time>
          ) : (
            <span className={`d1-heart-status${invite ? " is-waiting" : ""}`}>
              {invite ? "待你回应" : "已送达"}
            </span>
          )}
        </div>
      </header>

      <div className="d1-heart-main">
        <div className="d1-heart-copy">
          <p
            className={`d1-heart-text${isPlaceholder ? " is-placeholder" : ""}`}
          >
            {message}
          </p>
          {invite && (meta.when || meta.where) && (
            <div className="d1-heart-meta-tags">
              {meta.when && (
                <span className="d1-heart-meta-tag">
                  <Icon name="calendar" size={12} />
                  {formatWhen(meta.when)}
                </span>
              )}
              {meta.where && (
                <span className="d1-heart-meta-tag">
                  <svg
                    width="12"
                    height="12"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M12 21s-6-5.6-6-10.5a6 6 0 1 1 12 0C18 15.4 12 21 12 21Z" />
                    <circle cx="12" cy="10.5" r="2.2" />
                  </svg>
                  {meta.where}
                </span>
              )}
            </div>
          )}
        </div>
        <span className="d1-heart-stamp" aria-hidden="true">
          <MoodSticker mood={mood ?? (invite ? "期待" : "肯定")} decorative />
        </span>
      </div>
    </article>
  );
}
