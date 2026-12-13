import { Link } from "react-router-dom";
import { Icon, type IconName } from "../../components/ui/icons";
import { kinds, type Space } from "../../lib/domain";
import { useApp } from "../../app/provider";
import { useRelationshipTheme } from "./theme";
import { useProfile } from "../auth/profile";
import { avatarCatalog } from "../auth/avatar-catalog";
import { useSpaceMembers } from "./service";
import { useSpaceSummary } from "./summary";
import { useNegotiationAlerts } from "./negotiation-alerts";

const sceneFile: Record<Space["type"], string> = {
  partner: "/assets/dogcat/dogcat-v15/spaces/dogcat-partner.webp",
  friend: "/assets/dogcat/dogcat-v15/spaces/dogcat-friend.webp",
  couple: "/assets/dogcat/dogcat-v15/spaces/dogcat-couple.webp",
  family: "/assets/dogcat/dogcat-v15/spaces/dogcat-family.webp",
  roommate: "/assets/dogcat/dogcat-v15/spaces/dogcat-roommate.webp",
  custom: "/assets/dogcat/dogcat-v15/spaces/dogcat-custom.webp",
};

export function RelationshipCover({
  space,
  detail = false,
}: {
  space: Space;
  detail?: boolean;
  variant?: "featured" | "compact";
}) {
  const isCompanion = !!space.is_companion;
  const { user } = useApp();
  const { theme } = useRelationshipTheme(space.id, space.type);
  const profile = useProfile().data;
  const members = useSpaceMembers(space.id);
  const summary = useSpaceSummary(space.id);
  const alerts = useNegotiationAlerts(space.id);

  const peer = (members.data ?? []).find((m) => m.user_id !== user) ?? null;
  const memberCount = summary.data?.members ?? members.data?.length ?? 1;
  const needsInvite = !isCompanion && !peer && memberCount < 2;
  const waitingCards = summary.data?.received ?? 0;
  const openAgreements = summary.data?.open ?? 0;
  const alertCount = isCompanion ? 0 : (alerts.data?.length ?? 0);
  const basePath = `/spaces/${space.id}`;

  const notice: {
    icon: IconName;
    label: string;
    to: string;
    alert?: boolean;
  } = summary.error
    ? {
        icon: "info",
        label: "进入空间查看最新动态",
        to: basePath,
      }
    : summary.isLoading
      ? {
          icon: "waves",
          label: "读取中…",
          to: basePath,
        }
      : needsInvite
        ? {
            icon: "plus",
            label: "等待对方加入 · 生成邀请链接",
            to: `${basePath}/invite`,
          }
        : waitingCards > 0
          ? {
              icon: "cards",
              label: isCompanion
                ? waitingCards === 1
                  ? "Mango 给你留了一张小卡片"
                  : `Mango 给你留了 ${waitingCards} 张小卡片`
                : `${waitingCards} 张心意卡等你回应`,
              to: `${basePath}/cards`,
              alert: true,
            }
          : alertCount > 0
            ? {
                icon: "discuss",
                label: `${alertCount} 项协商等你`,
                to: `${basePath}/negotiations`,
                alert: true,
              }
            : openAgreements > 0
              ? {
                  icon: "calendar",
                  label: `${openAgreements} 件共同约定进行中`,
                  to: `${basePath}/tasks`,
                }
              : isCompanion
                ? {
                    icon: "agent",
                    label: "随时和 Mango 聊聊",
                    to: `${basePath}/assistant`,
                  }
                : {
                    icon: "pencil",
                    label: "写一段今天的心情",
                    to: `${basePath}/emotions`,
                  };

  const myAvatar = avatarCatalog[profile?.avatar ?? 0] ?? avatarCatalog[0];
  const peerAvatar = peer
    ? (avatarCatalog[peer.avatar] ?? avatarCatalog[0])
    : null;

  const memberLabel = isCompanion
    ? "我和 Mango"
    : peer
      ? `我和${peer.name}`
      : memberCount >= 2
        ? "2 位成员"
        : "等待另一方加入";

  const hero = (
    <div className={`d1-space-hero theme-${theme}`}>
      <div className="d1-space-copy">
        <div className="d1-space-kind">
          {isCompanion ? "陪伴" : kinds[space.type]}
        </div>
        {detail ? (
          <h1 className="d1-space-name">{space.name}</h1>
        ) : (
          <h2 className="d1-space-name">{space.name}</h2>
        )}
        <div className="d1-space-members">
          <span className="d1-avatar-stack" aria-hidden="true">
            <img src={myAvatar} alt="" />
            {peerAvatar && <img src={peerAvatar} alt="" />}
          </span>
          <span>{memberLabel}</span>
          {detail && (
            <Icon
              name="next"
              size={14}
              className="d1-space-card-chevron"
              aria-hidden="true"
            />
          )}
        </div>
      </div>
      <img
        className="d1-space-art"
        src={sceneFile[space.type]}
        alt=""
        aria-hidden="true"
      />
    </div>
  );

  if (detail) {
    return (
      <section className="d1-space-card" data-lg-role="focus">
        <Link
          to={`${basePath}/manage`}
          className="d1-space-card-link"
          aria-label={`进入${space.name}空间设置`}
        >
          {hero}
        </Link>
      </section>
    );
  }

  return (
    <article className="d1-space-card">
      <Link
        to={basePath}
        style={{ display: "block", textDecoration: "none", color: "inherit" }}
        aria-label={`进入${space.name}`}
      >
        {hero}
      </Link>
      <Link
        to={notice.to}
        className={`d1-space-foot${notice.alert ? " is-alert" : ""}`}
      >
        <span className="d1-space-foot-main">
          <Icon name={notice.icon} size={16} />
          <span>{notice.label}</span>
        </span>
        <Icon name="next" size={15} />
      </Link>
    </article>
  );
}
