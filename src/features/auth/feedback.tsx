import { BackLink, PageHeader } from "../../components/page-primitives";
import { LetterStamp } from "../../components/brand/letter-stamp";
import { MoodSticker } from "../../components/brand/dogcat";
import { Loading } from "../../components/ui/loading";
import { dayKey } from "../reviews/dates";
import { useLetterFontReady } from "../reviews/letter-font";

/**
 * 反馈与说明：固定的产品说明信（非 AI 生成），
 * 复用情绪回顾「初次见面」来信的卡片样式（.review-postcard.first-letter）。
 */
export function FeedbackPage() {
  const today = dayKey(new Date().toISOString());
  const letterFontReady = useLetterFontReady();
  return (
    <div className="reviews-page feedback-page">
      <BackLink to="/settings" label="我的" />
      <PageHeader
        kicker="NOTES & FEEDBACK"
        title="反馈与说明"
        actionPlacement="heading"
        intro="关于知间现阶段的一些说明。"
      />
      {letterFontReady ? (
        <article
          className="review-postcard review-postcard-emotion first-letter"
          aria-label="来自知间的说明信"
        >
          <header className="first-letter-letterhead">
            <span>A LETTER FROM DOGCAT</span>
            <time dateTime={today}>{today.replaceAll("-", " / ")}</time>
          </header>
          <LetterStamp kind="welcome" stableId="feedback-notes-letter" />
          <div className="first-letter-body">
            <h2>谢谢你陪知间慢慢长大</h2>
            <p className="review-summary">
              知间目前还处于开发阶段，功能与体验都会不断完善和优化。
            </p>
            <p className="first-letter-note">
              知间已部署在独立香港服务器（zhijianapp.online），你的私人记录与长期记忆均由你自主授权与管理，并支持随时导出或注销。
              如果你有功能反馈或想法，欢迎写信给{" "}
              <a href="mailto:biyulin@njust.edu.cn">biyulin@njust.edu.cn</a>
              ，每一条都会被认真读到。
            </p>
          </div>
          <footer className="first-letter-ending">
            <span className="dc-review-sign">
              <span>你的狗猫</span>
              <MoodSticker mood="开心" decorative />
            </span>
          </footer>
        </article>
      ) : (
        <Loading label="正在展开信纸" />
      )}
    </div>
  );
}
