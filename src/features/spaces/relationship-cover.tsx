import { Link } from "react-router-dom";
import { RelationshipScene } from "../../components/brand/dogcat";
import { Icon } from "../../components/ui/icons";
import { kinds, type Space } from "../../lib/domain";
import { demo } from "../../lib/client";
import { useRelationshipTheme } from "./theme";
import { useSpaceSummary } from "./summary";
import { useNegotiationAlerts } from "./negotiation-alerts";
import { RelationshipIcon } from "../../components/brand/assets";
import { Loading } from "../../components/ui/loading";
export function MemberStatus({
  members,
  loading,
  failed,
}: {
  members?: number;
  loading: boolean;
  failed: boolean;
}) {
  // 原型这一行是“关系类型 · N 位成员”，比“只有我 · 可邀请一人”更短、更像信息而不是提示。
  const text = demo
    ? "演示空间"
    : failed
      ? "成员状态暂不可用"
      : members === 2
        ? "2 位成员"
        : members === 1
          ? "1 位成员 · 待邀请"
          : "成员状态未知";
  return (
    <div className="member-status">
      <div className="member-portraits" aria-hidden="true">
        <span>
          <Icon name="user" size={25} />
        </span>
        <span className={members === 2 ? "" : "unfilled"}>
          <Icon name={members === 2 ? "user" : "plus"} size={22} />
        </span>
      </div>
      {loading && !demo ? (
        <Loading compact label="正在读取成员" />
      ) : (
        <span>{text}</span>
      )}
    </div>
  );
}
export function RelationshipCover({
  space,
  detail = false,
  variant = "compact",
}: {
  space: Space;
  detail?: boolean;
  variant?: "featured" | "compact";
}) {
  const { theme } = useRelationshipTheme(space.id, space.type);
  const summary = useSpaceSummary(space.id);
  const alerts = useNegotiationAlerts(space.id);
  const alertCount = alerts.data?.length ?? 0;
  const content = (
    <>
      <div className="cover-copy">
        <span className="relation-type">
          <RelationshipIcon type={space.type} />
          {kinds[space.type]}
        </span>
        {detail ? <h1>{space.name}</h1> : <h2>{space.name}</h2>}
        <MemberStatus
          members={summary.data?.members}
          loading={summary.isLoading}
          failed={!!summary.error}
        />
        {/* 原型把这段说明放在标题下方，而不是整个封面的下方 */}
        {detail && (
          <p className="cover-description">
            属于你们的共同日常，也给自己留一点空间。
          </p>
        )}
      </div>
      <RelationshipScene type={space.type} />
    </>
  );
  return (
    <section
      className={`relationship-cover theme-${theme} ${detail ? "cover-detail" : `cover-tile cover-${variant}`}`}
      data-lg-role={detail ? "focus" : undefined}
    >
      {detail ? (
        <div className="cover-content">{content}</div>
      ) : (
        <Link to={`/spaces/${space.id}`} className="cover-content">
          {content}
        </Link>
      )}
      {!detail && (
        <Link to={`/spaces/${space.id}`} className="cover-footer">
          {summary.error
            ? "概览暂不可用"
            : demo
              ? "仅本机演示"
              : summary.isLoading
                ? "读取中…"
                : alertCount > 0
                  ? `${alertCount} 项协商等你`
                  : summary.data?.received
                    ? `${summary.data.received} 张卡片待回应`
                    : summary.data?.open
                      ? `${summary.data.open} 件约定进行中`
                      : "暂无新动态"}
          {alertCount > 0 && !!summary.data?.received && (
            <span>{summary.data.received} 张卡片</span>
          )}
          {alertCount === 0 &&
            !!summary.data?.received &&
            !!summary.data?.open && (
              <span>{summary.data.received} 张卡片待回应</span>
            )}
          <Icon name="next" size={16} />
        </Link>
      )}
    </section>
  );
}
