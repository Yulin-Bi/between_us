import type { ReactNode } from "react";
import type { LetterStampKind } from "./letter-stamp";
import { MoodSticker, type moods } from "./dogcat";

export type LetterTone = "life" | "emotion" | "notice";
export type LetterMood = keyof typeof moods;

function formatGentleDate(raw: string): string {
  const m = /^(\d{4})[-./\s·]+(\d{1,2})[-./\s·]+(\d{1,2})/.exec(raw.trim());
  if (!m) return raw;
  return `${Number(m[1])}年${Number(m[2])}月${Number(m[3])}日`;
}

export function LetterSheet({
  tone,
  eyebrow,
  date,
  dateTime,
  title,
  meta,
  signature = "你的狗猫",
  mood = "自豪",
  ariaLabel,
  children,
}: {
  tone: LetterTone;
  eyebrow: string;
  date: string;
  dateTime?: string;
  stampKind?: LetterStampKind;
  stampId?: string;
  title: string;
  meta?: string;
  signature?: string;
  mood?: LetterMood;
  ariaLabel: string;
  children: ReactNode;
}) {
  return (
    <div className={`d1-letter-wrap is-${tone}`}>
      <article className={`d1-letter-sheet is-${tone}`} aria-label={ariaLabel}>
        {/* 绘本蜡笔柔毛边外框 */}
        <svg className="d1-letter-crayon-border" aria-hidden="true">
          <rect
            x="0"
            y="0"
            width="100%"
            height="100%"
            rx="21"
            ry="21"
            fill="none"
            stroke="currentColor"
            strokeWidth="3.4"
            filter="url(#d1-crayon-border-fx)"
          />
        </svg>

        <header className="d1-letter-head">
          <div className="d1-letter-mast">
            <span className="d1-letter-eyebrow">{eyebrow}</span>
            <time className="d1-letter-date" dateTime={dateTime ?? date}>
              {formatGentleDate(date)}
            </time>
          </div>
        </header>

        {/* 手绘波浪蜡笔分隔线 */}
        <svg
          className="d1-letter-crayon-rule"
          viewBox="0 0 320 12"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path
            d="M3,6.4 C46,4.6 92,7.8 148,5.8 C202,4.2 256,7.4 317,5.6"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            filter="url(#d1-crayon-stroke)"
          />
        </svg>

        <div className="d1-letter-body">
          <h2 className="d1-letter-title">{title}</h2>
          <div className="d1-letter-prose">{children}</div>
        </div>

        {/* 尾注手绘蜡笔柔线 */}
        <svg
          className="d1-letter-crayon-rule is-foot"
          viewBox="0 0 320 12"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path
            d="M12,6.2 C72,7.6 134,4.8 198,6.5 C242,7.5 278,5.2 308,6.0"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.2"
            strokeLinecap="round"
            filter="url(#d1-crayon-stroke)"
          />
        </svg>

        <footer className="d1-letter-foot">
          {meta ? <span className="d1-letter-meta">{meta}</span> : <span />}
          <span className="d1-letter-sign">
            <span>{signature}</span>
            <MoodSticker mood={mood} decorative />
          </span>
        </footer>
      </article>
    </div>
  );
}
