import { Link } from "react-router-dom";
import { Icon, type IconName } from "../../components/ui/icons";
import { kinds, type Space } from "../../lib/domain";
import { useApp } from "../../app/provider";
import { useRelationshipTheme } from "./theme";
import { useProfile } from "../auth/profile";
import { avatarCatalog } from "../auth/avatar-catalog";
import { useCards } from "../cards/service";
import { useDemoAgreements } from "../cards/agreements-store";

const sceneFile: Record<Space["type"], string> = {
  partner: "/assets/dogcat/dogcat-v15/spaces/dogcat-partner.webp",
  friend: "/assets/dogcat/dogcat-v15/spaces/dogcat-friend.webp",
  couple: "/assets/dogcat/dogcat-v15/spaces/dogcat-couple.webp",
  family: "/assets/dogcat/dogcat-v15/spaces/dogcat-family.webp",
  roommate: "/assets/dogcat/dogcat-v15/spaces/dogcat-roommate.webp",
  custom: "/assets/dogcat/dogcat-v15/spaces/dogcat-custom.webp",
};

export function spacePeer(id: string) {
  if (id === "garden") return { name: "阿白", avatar: 2 };
  if (id === "home") return { name: "小夏", avatar: 4 };
  return null;
}

export function RelationshipCover({
  space,
  detail = false,
}: {
  space: Space;
  detail?: boolean;
  variant?: "featured" | "compact";
}) {
  const { theme } = useRelationshipTheme(space.id, space.type);
  const { data } = useApp();
  const profile = useProfile().data;
  const peer = spacePeer(space.id);
  const { cards, user } = useCards(space.id);

  const waitingCards = cards.filter(
    (c) =>
      c.recipient_id === user && c.status === "sent" && c.kind !== "message",
  ).length;
  const { ongoing } = useDemoAgreements(space.id);
  const openAgreements = ongoing.length;
  const topic = data.topics.find((t) => t.relationship_id === space.id);
  const basePath = `/spaces/${space.id}`;

  const notice: {
    icon: IconName;
    label: string;
    to: string;
    alert?: boolean;
  } = !peer
    ? {
        icon: "plus",
        label: "等待对方加入 · 生成邀请链接",
        to: `${basePath}/invite`,
      }
    : waitingCards > 0
      ? {
          icon: "cards",
          label: `${waitingCards} 张心意卡等你回应`,
          to: `${basePath}/cards`,
          alert: true,
        }
      : topic
        ? {
            icon: "discuss",
            label: `一起商量 · ${topic.topic}`,
            to: `${basePath}/negotiations`,
          }
        : openAgreements > 0
          ? {
              icon: "calendar",
              label: `${openAgreements} 件共同约定进行中`,
              to: `${basePath}/tasks`,
            }
          : {
              icon: "pencil",
              label: "写一段今天的心情",
              to: `${basePath}/emotions`,
            };

  const hero = (
    <div className={`d1-space-hero theme-${theme}`}>
      <div className="d1-space-copy">
        <div className="d1-space-kind">{kinds[space.type]}</div>
        {detail ? (
          <h1 className="d1-space-name">{space.name}</h1>
        ) : (
          <h2 className="d1-space-name">{space.name}</h2>
        )}
        <div className="d1-space-members">
          <span className="d1-avatar-stack" aria-hidden="true">
            <img src={avatarCatalog[profile?.avatar ?? 0]} alt="" />
            {peer && <img src={avatarCatalog[peer.avatar]} alt="" />}
          </span>
          <span>{peer ? `我和${peer.name}` : "等待另一方加入"}</span>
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
