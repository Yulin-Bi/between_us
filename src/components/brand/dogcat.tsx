import type { Space } from "../../lib/domain";

const root = "/assets/dogcat/";
export const moods = {
  平静: "calm",
  开心: "happy",
  兴奋: "excited",
  期待: "expectant",
  有点累: "tired",
  难过: "sad",
  想念: "missing",
  纠结: "confused",
  生气: "angry",
  委屈: "hurt",
  害羞: "shy",
  自豪: "proud",
  惊喜: "surprised",
} as const;
export function MoodSticker({
  mood,
  decorative = false,
}: {
  mood: string;
  decorative?: boolean;
}) {
  const name = moods[mood as keyof typeof moods];
  // Older or custom mood values remain readable rather than being relabelled.
  return name ? (
    <img
      className="mood-sticker"
      src={`${root}dogcat-v15/moods/dogcat-${name}.webp`}
      alt={decorative ? "" : mood}
      title={mood}
      width={80}
      height={80}
      loading="lazy"
    />
  ) : (
    <span>{mood}</span>
  );
}
export function RelationshipScene({ type }: { type: Space["type"] }) {
  return (
    <img
      className="relationship-scene"
      src={`${root}dogcat-v15/spaces/dogcat-${type}.webp`}
      alt=""
      width={240}
      height={160}
      loading="lazy"
    />
  );
}
const scenes = {
  login: "scenes/dogcat-login-window-light.webp",
  register: "scenes/dogcat-register-mail-light.webp",
  emotion: "scenes-new/dogcat-entry-emotion-light.webp",
  life: "scenes-new/dogcat-entry-life-light.webp",
  calendar: "scenes-new/dogcat-entry-calendar-light.webp",
  letter: "scenes/dogcat-night-letter-light.webp",
  garden: "scenes/dogcat-garden-light.webp",
  meet: "dogcat-v15/features/dogcat-invite-note.webp",
  plan: "scenes/dogcat-calendar-light.webp",
  words: "scenes/dogcat-heart-letter-light.webp",
  decision: "dogcat-v15/features/dogcat-decision-hero.webp",
  agreements: "scenes-new/dogcat-agreements-hero-light.webp",
} as const;
export function DogcatScene({
  name,
  className = "",
}: {
  name: keyof typeof scenes;
  className?: string;
}) {
  return (
    <img
      className={`dogcat-scene ${className}`}
      src={root + scenes[name]}
      alt=""
      width={240}
      height={180}
      loading="lazy"
    />
  );
}
