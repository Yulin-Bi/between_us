import { Link } from "react-router-dom";
import { DogcatScene } from "../../components/brand/dogcat";
import { Icon } from "../../components/ui/icons";
const titles = { memo: "最近生活", emotion: "情绪回顾" };
export function ReviewEntrypoints() {
  return (
    <section className="review-entrypoints" aria-label="我的生活">
      <div className="review-entry-pair">
        {(["memo", "emotion"] as const).map((scope) => (
          <Link
            className={"review-door review-door-" + scope}
            key={scope}
            to={"/settings/reviews/" + scope}
          >
            <small className="review-eyebrow">
              {scope === "memo" ? "LIFE NOTES" : "FEELINGS"}
            </small>
            <strong>{titles[scope]}</strong>
            <small>
              {scope === "memo"
                ? "这一周，留下了哪些小事？"
                : "听听这段时间的自己。"}
            </small>
            <DogcatScene name={scope === "emotion" ? "emotion" : "life"} />
            <span className="entry-action">
              {scope === "memo" ? "查看回顾" : "回看心情"}{" "}
              <Icon name="next" size={16} />
            </span>
          </Link>
        ))}
      </div>
      <Link className="calendar-door" to="/settings/calendar">
        <span>
          <small className="review-eyebrow">MY LITTLE DAYS</small>
          <strong>生活日历</strong>
          <small>收藏每一个平常的日子。</small>
          <span className="entry-action">
            打开日历 <Icon name="next" size={16} />
          </span>
        </span>
        <DogcatScene name="calendar" />
      </Link>
    </section>
  );
}
