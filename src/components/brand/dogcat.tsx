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
  partner: [420, 327],
  friend: [420, 281],
  couple: [420, 315],
  family: [420, 241],
  roommate: [420, 227],
  custom: [420, 261],
};
export function RelationshipScene({ type }: { type: Space["type"] }) {
  const [width, height] = spaceScenes[type] ?? [420, 280];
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

/** 趴边探头 Mango：双爪直接搭在卡片、按钮或聊天框上沿，实现画幅与控件融合。 */
export function MangoPeek({ className = "" }: { className?: string }) {
  return (
    <img
      className={`mango-peek ${className}`.trim()}
      src={`${root}scenes-new/mango-peek-edge.webp`}
      alt=""
      aria-hidden="true"
      width={440}
      height={313}
      loading="lazy"
    />
  );
}
/** 每个场景的真实宽高比不一致（0.9–1.9），必须逐个声明，否则每张图挂载时都会抖动 40–60px。 */
const scenes = {
  emotion: { src: "scenes-new/dogcat-entry-emotion-light.webp", w: 540, h: 405 },
  life: { src: "scenes-new/dogcat-entry-life-light.webp", w: 722, h: 790 },
  calendar: { src: "scenes-new/dogcat-entry-calendar-light.webp", w: 790, h: 764 },
  letter: { src: "scenes/dogcat-night-letter-light.webp", w: 540, h: 405 },
  garden: { src: "scenes/dogcat-garden-light.webp", w: 632, h: 639 },
  meet: { src: "dogcat-v15/features/dogcat-invite-note.webp", w: 780, h: 482 },
  plan: { src: "scenes/dogcat-calendar-light.webp", w: 670, h: 391 },
  words: { src: "scenes/dogcat-heart-letter-light.webp", w: 790, h: 766 },
  decision: { src: "dogcat-v15/features/dogcat-decision-hero.webp", w: 780, h: 478 },
  agreements: { src: "scenes-new/dogcat-agreements-hero-light.webp", w: 540, h: 501 },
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
