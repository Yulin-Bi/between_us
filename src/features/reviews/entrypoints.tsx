import { Link } from "react-router-dom";
import {
  CrayonSnowScene,
  CrayonSunMoonScene,
  CrayonCloudStarScene,
} from "../../components/brand/crayon-fx";
import { Icon } from "../../components/ui/icons";

const titles = { memo: "最近生活", emotion: "情绪回顾" };

export function ReviewEntrypoints() {
  return (
    <section className="review-entrypoints" aria-label="我的生活">
      <div className="d1-fused-grid">
        <Link
          className="d1-fused-card tone-blue is-minimal d1-sky-card d1-winter-sky-card"
          to="/settings/reviews/memo"
        >
          <CrayonSunMoonScene variant="fresh" ambient="snow" />
          <span className="d1-fused-copy">
            <strong className="d1-fused-title">{titles.memo}</strong>
          </span>
          <span className="d1-fused-cta">
            查看回顾 <Icon name="next" size={14} />
          </span>
        </Link>
        <Link
          className="d1-fused-card tone-blue is-minimal d1-sky-card d1-winter-sky-card"
          to="/settings/reviews/emotion"
        >
          <CrayonCloudStarScene variant="rose" ambient="snow" />
          <span className="d1-fused-copy">
            <strong className="d1-fused-title">{titles.emotion}</strong>
          </span>
          <span className="d1-fused-cta">
            回看心情 <Icon name="next" size={14} />
          </span>
        </Link>
      </div>
      <Link
        className="d1-fused-card tone-blue is-wide is-minimal d1-snow-card"
        to="/settings/calendar"
      >
        <CrayonSnowScene />
        <span className="d1-fused-copy">
          <strong className="d1-fused-title">生活日历</strong>
          <span className="d1-fused-cta" style={{ marginTop: 8 }}>
            打开日历 <Icon name="next" size={14} />
          </span>
        </span>
      </Link>
    </section>
  );
}
