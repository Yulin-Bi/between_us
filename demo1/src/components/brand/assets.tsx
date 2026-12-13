import type { Space } from "../../lib/domain";

const relationships = { couple: "couple", friend: "friends", roommate: "roommates", family: "family", partner: "partners", custom: "custom" } as const;
export function RelationshipIcon({ type }: { type: Space["type"] }) {
  return <img className="relationship-asset" src={`/assets/brand/icons/relationships/${relationships[type]}.svg`} alt="" width={32} height={32} />;
}
export function FeatureIcon({ name }: { name: "journal" | "decide" | "wish-card" | "promise" | "agent" | "private" | "invite" | "space" }) {
  return <img className="feature-asset" src={`/assets/brand/icons/features/${name}.svg`} alt="" width={44} height={44} />;
}
/** 邀请与空状态场景插画（透明底轻量 WebP）。 */
const illustrationSizes = {
  "empty-notes": [790, 585],
  "empty-space": [790, 585],
  "wish-card": [790, 585],
  "private-writing": [790, 585],
  negotiation: [790, 585],
  "shared-plans": [790, 585],
  invitation: [780, 482],
} as const;
const illustrations = {
  "empty-notes": "scenes-new/dogcat-empty-notes-light.webp",
  "empty-space": "scenes-new/dogcat-empty-notes-light.webp",
  "wish-card": "scenes-new/dogcat-empty-notes-light.webp",
  "private-writing": "scenes-new/dogcat-empty-notes-light.webp",
  negotiation: "scenes-new/dogcat-empty-notes-light.webp",
  "shared-plans": "scenes-new/dogcat-empty-notes-light.webp",
  invitation: "dogcat-v15/features/dogcat-invite-note.webp",
} as const;
export function BrandIllustration({ name }: { name: keyof typeof illustrationSizes }) {
  const [width, height] = illustrationSizes[name];
  return <img className="brand-illustration" src={`/assets/dogcat/${illustrations[name]}`} alt="" loading="eager" decoding="async" width={width} height={height} />;
}
