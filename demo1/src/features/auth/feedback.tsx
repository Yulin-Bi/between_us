import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { LetterSheet } from "../../components/brand/letter-sheet";
import {
  appNotices,
  isNoticeUnread,
  markNoticeRead,
} from "./notices-data";

/**
 * 紧凑型通知横幅：置于「我的」页面个人资料卡正下方。
 * 后续热更新推送新公告时，只需新增一条不同 id 的通知数据即可自动点亮未读提示。
 */
export function NoticeBannerCard() {
  const latest = appNotices[0];
  if (!latest) return null;
  const unread = isNoticeUnread(latest.id);

  return (
    <Link
      to={`/settings/feedback?notice=${latest.id}`}
      className={`d1-notice-banner${unread ? " is-unread" : ""}`}
      aria-label={`${latest.tag}：${latest.bannerText}`}
    >
      <span className="d1-notice-banner-icon" aria-hidden="true">
        <svg
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
          <path d="M13.73 21a2 2 0 0 1-3.46 0" />
        </svg>
        {unread && <i className="d1-notice-unread-dot" />}
      </span>
      <span className="d1-notice-banner-tag">{latest.tag}</span>
      <span className="d1-notice-banner-text">{latest.bannerText}</span>
      <Icon name="next" size={14} />
    </Link>
  );
}

/**
 * 官方通知与说明页（原开发阶段说明）：
 * 复用统一纸本信纸组件，下方附带往期通知列表，便于后续热更新持续推送公告。
 */
export function FeedbackPage() {
  const [params, setParams] = useSearchParams();
  const activeId = params.get("notice");
  const current =
    appNotices.find((item) => item.id === activeId) ?? appNotices[0];

  useEffect(() => {
    if (current) markNoticeRead(current.id);
  }, [current]);

  return (
    <div className="reviews-page feedback-page d1-notices-page">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <header className="page-heading">
        <h1>知间通知</h1>
      </header>

      <LetterSheet
        tone="notice"
        eyebrow={current.eyebrow}
        date={current.date.replaceAll("-", " · ")}
        dateTime={current.date}
        stampKind={current.stampKind}
        stampId={`notice-stamp-${current.id}`}
        title={current.title}
        meta={current.meta}
        signature={current.signature}
        mood="自豪"
        ariaLabel={`知间通知 · ${current.title}`}
      >
        {current.paragraphs.map((text, index) => (
          <p key={index}>{text}</p>
        ))}
        {current.email && (
          <p>
            {current.emailOutro ?? "如果你有反馈或想法，欢迎写信给"}{" "}
            <a className="d1-letter-link" href={`mailto:${current.email}`}>
              {current.email}
            </a>
            ，每一条都会被认真读到。
          </p>
        )}
      </LetterSheet>

      {appNotices.length > 1 && (
        <section className="review-history" aria-label="往期通知">
          <div className="section-heading">
            <h2>全部通知</h2>
            <small>{appNotices.length} 条</small>
          </div>
          <div className="d1-group">
            {appNotices.map((item) => (
              <button
                key={item.id}
                type="button"
                className="review-history-row"
                aria-current={item.id === current.id ? "true" : undefined}
                onClick={() => {
                  markNoticeRead(item.id);
                  setParams({ notice: item.id }, { replace: true });
                  window.scrollTo({ top: 0, behavior: "smooth" });
                }}
              >
                <time>{item.date}</time>
                <span>{item.title}</span>
                <Icon name="next" size={18} />
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
