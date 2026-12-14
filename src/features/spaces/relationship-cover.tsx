import { Link } from "react-router-dom";
import { Icon, type IconName } from "../../components/ui/icons";
import { kinds, type Space } from "../../lib/domain";
import { useRelationshipTheme } from "./theme";
import { useProfile } from "../auth/profile";
import { avatarCatalog } from "../auth/avatar-catalog";
import { AvatarImage } from "../../components/avatar-image";
import type { SpaceBadge } from "./summary";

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
  card,
  loading = false,
  failed = false,
  detail = false,
}: {
  space: Space;
  card?: SpaceBadge | null;
  loading?: boolean;
  failed?: boolean;
  detail?: boolean;
  variant?: "featured" | "compact";
}) {
  const isCompanion = !!space.is_companion;
  const { theme } = useRelationshipTheme(space.id, space.type);
  const profile = useProfile().data;
  const needsInvite = !space.pairing_locked && !isCompanion && card?.members === 1;
  const waitingCards = card?.received ?? 0;
  const openAgreements = card?.open ?? 0;
  const alertCount = isCompanion ? 0 : (card?.alerts ?? 0);
  const basePath = `/spaces/${space.id}`;

  const notice: {
    icon: IconName;
    label: string;
    to: string;
    alert?: boolean;
  } = failed || (!loading && !card)
    ? {
        icon: "info",
        label: "进入空间查看最新动态",
        to: basePath,
      }
    : loading
      ? {
          icon: "waves",
          label: "读取中…",
          to: basePath,
        }
      : space.pairing_locked
        ? { icon: "info", label: "原关系已结束 · 查看记录", to: basePath }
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
  const peerAvatar = card?.peerAvatar != null
    ? (avatarCatalog[card.peerAvatar] ?? avatarCatalog[0])
    : null;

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
            <AvatarImage src={myAvatar} size={24} />
            {peerAvatar && <AvatarImage src={peerAvatar} size={24} />}
          </span>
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
