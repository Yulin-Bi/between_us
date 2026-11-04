import type { Space } from "../../lib/domain";
const relationships = {
  couple: "couple",
  friend: "friends",
  roommate: "roommates",
  family: "family",
  partner: "partners",
  custom: "custom",
} as const;
export function RelationshipIcon({ type }: { type: Space["type"] }) {
  return (
    <img
      className="relationship-asset"
      src={`/assets/brand/icons/relationships/${relationships[type]}.svg`}
      alt=""
      width={32}
      height={32}
    />
  );
}
export function FeatureIcon({
  name,
}: {
  name:
    | "journal"
    | "decide"
    | "wish-card"
    | "promise"
    | "agent"
    | "private"
    | "invite"
    | "space";
}) {
  return (
    <img
      className="feature-asset"
      src={`/assets/brand/icons/features/${name}.svg`}
      alt=""
      width={44}
      height={44}
    />
  );
}
const illustrationSizes = {
  "empty-notes": [240, 180],
  "empty-space": [260, 177],
  "wish-card": [223, 177],
  "private-writing": [257, 177],
  negotiation: [230, 177],
  "shared-plans": [237, 177],
  invitation: [225, 177],
} as const;
const illustrations = {
  "empty-notes": "scenes-new/dogcat-empty-notes-light.webp",
  "empty-space": "scenes-new/dogcat-empty-spaces-light.webp",
  "wish-card": "scenes-new/dogcat-empty-cards-light.webp",
  "private-writing": "scenes-new/dogcat-emotion-empty-light.webp",
  negotiation: "dogcat-v15/features/dogcat-decision-hero.webp",
  "shared-plans": "scenes-new/dogcat-empty-agreement-light.webp",
  invitation: "dogcat-v15/features/dogcat-space-invite.webp",
} as const;
export function BrandIllustration({
  name,
}: {
  name: keyof typeof illustrationSizes;
}) {
  const [width, height] = illustrationSizes[name];
  return (
    <img
      className="brand-illustration"
      src={`/assets/dogcat/${illustrations[name]}`}
      alt=""
      loading="lazy"
      width={width}
      height={height}
    />
  );
}
