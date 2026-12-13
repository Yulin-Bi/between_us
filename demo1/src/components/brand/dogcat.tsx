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
      src={`${root}demo1-doodle/mood-${name}.webp`}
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

/** 关系封面图的真实像素尺寸：保留双人与关系类型辨识度。 */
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

/** 场景小图（统一透明底轻量 WebP）。 */
const scenes = {
  emotion: { src: "scenes-new/dogcat-entry-emotion-light.webp", w: 540, h: 405 },
  life: { src: "scenes-new/dogcat-entry-life-light.webp", w: 722, h: 790 },
  calendar: { src: "scenes-new/dogcat-entry-calendar-light.webp", w: 790, h: 764 },
  letter: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
  garden: { src: "demo1-pastel/guide-03.webp", w: 440, h: 440 },
  meet: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
  plan: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
  words: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
  decision: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
  agreements: { src: "scenes-new/dogcat-empty-notes-light.webp", w: 790, h: 585 },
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
