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
/** 关系封面图的真实像素尺寸：写进 width/height，浏览器才能在图片到达前按正确比例占位。 */
const spaceScenes: Record<string, [number, number]> = {
  partner: [821, 640],
  friend: [850, 568],
  couple: [850, 638],
  family: [850, 487],
  roommate: [850, 460],
  custom: [850, 529],
};
export function RelationshipScene({ type }: { type: Space["type"] }) {
  const [width, height] = spaceScenes[type] ?? [850, 560];
  return (
    <img
      className="relationship-scene"
      src={`${root}dogcat-v15/spaces/dogcat-${type}.webp`}
      alt=""
      width={width}
      height={height}
      loading="lazy"
    />
  );
}
/** 每个场景的真实宽高比不一致（0.9–1.9），必须逐个声明，否则每张图挂载时都会抖动 40–60px。 */
const scenes = {
  emotion: { src: "scenes-new/dogcat-entry-emotion-light.webp", w: 1448, h: 1086 },
  life: { src: "scenes-new/dogcat-entry-life-light.webp", w: 722, h: 790 },
  calendar: { src: "scenes-new/dogcat-entry-calendar-light.webp", w: 790, h: 764 },
  letter: { src: "scenes/dogcat-night-letter-light.webp", w: 1448, h: 1086 },
  garden: { src: "scenes/dogcat-garden-light.webp", w: 670, h: 350 },
  meet: { src: "dogcat-v15/features/dogcat-invite-note.webp", w: 780, h: 482 },
  plan: { src: "scenes/dogcat-calendar-light.webp", w: 670, h: 350 },
  words: { src: "scenes/dogcat-heart-letter-light.webp", w: 790, h: 766 },
  decision: { src: "dogcat-v15/features/dogcat-decision-hero.webp", w: 780, h: 478 },
  agreements: { src: "scenes-new/dogcat-agreements-hero-light.webp", w: 480, h: 340 },
} as const;
export function DogcatScene({
  name,
  className = "",
}: {
  name: keyof typeof scenes;
  className?: string;
}) {
  const scene = scenes[name];
  return (
    <img
      className={`dogcat-scene ${className}`}
      src={root + scene.src}
      alt=""
      width={scene.w}
      height={scene.h}
      loading="eager"
      decoding="async"
    />
  );
}
