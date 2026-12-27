import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import { LetterSheet } from "../../components/brand/letter-sheet";
import { useLetterFontReady } from "../reviews/letter-font";
import {
  APP_CLIENT_VERSION,
  isNoticeUnread,
  isUpdateNoticeRequired,
  markNoticeRead,
  useAppNotices,
} from "./notices-data";

/**
 * 紧凑型通知横幅：置于「我的」页面个人资料卡正下方。
 * 支持后台 `app_notices` 实时热更新，若存在新版本客户端提醒会优先置顶提示。
 */
export function NoticeBannerCard() {
  const notices = useAppNotices();
  const updateNotice = notices.find((item) => isUpdateNoticeRequired(item));
  const latest = updateNotice ?? notices[0];
  if (!latest) return null;
  const unread = isNoticeUnread(latest.id) || !!updateNotice;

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
      <span className="d1-notice-banner-tag">
        {updateNotice ? "新版本" : latest.tag}
      </span>
      <span className="d1-notice-banner-text">{latest.bannerText}</span>
      <Icon name="next" size={14} />
    </Link>
  );
}

/**
 * 官方通知与说明页：
 * 复用统一蜡笔纸本信纸组件，按需加载文楷字体，下方附带往期通知列表。
 */
export function FeedbackPage() {
  const [params, setParams] = useSearchParams();
  const activeId = params.get("notice");
  const letterFontReady = useLetterFontReady();
  const notices = useAppNotices();
  const current =
    notices.find((item) => item.id === activeId) ?? notices[0];
  const needsUpdate = current ? isUpdateNoticeRequired(current) : false;

  useEffect(() => {
    if (current) markNoticeRead(current.id);
  }, [current]);

  if (!current) return null;

  return (
    <div className="reviews-page feedback-page d1-notices-page">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <header className="page-heading">
        <h1>知间通知</h1>
      </header>

      {needsUpdate && current.minAppVersion && (
        <section className="d1-notice-update-card" role="status">
          <div className="d1-notice-update-copy">
            <strong>发现新版本 v{current.minAppVersion}</strong>
            <span>当前客户端 v{APP_CLIENT_VERSION}，更新后可体验最新功能。</span>
          </div>
          {current.downloadUrl && (
            <a
              className="d1-notice-update-link"
              href={current.downloadUrl}
              target="_blank"
              rel="noopener noreferrer"
            >
              前往更新
            </a>
          )}
        </section>
      )}

      {letterFontReady ? (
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
          {!needsUpdate && current.downloadUrl && (
            <div className="d1-notice-download-row" aria-label="Android 客户端下载">
              <span className="d1-notice-download-label">
                Android 官方安装包（APK · 约 8.3 MB）
              </span>
              <a
                className="d1-notice-download-btn"
                href={current.downloadUrl}
                download="zhijian-android.apk"
                target="_blank"
                rel="noopener noreferrer"
              >
                下载 APK
              </a>
            </div>
          )}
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
      ) : (
        <Loading variant="detail" label="正在展开信纸" />
      )}

      {notices.length > 1 && (
        <section className="review-history" aria-label="往期通知">
          <div className="section-heading">
            <h2>全部通知</h2>
            <small>{notices.length} 条</small>
          </div>
          <div className="d1-group">
            {notices.map((item) => (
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
