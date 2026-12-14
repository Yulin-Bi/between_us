/**
 * 四类轻量 WebP 头像库，保留 avatar 数字索引契约（0–18）：
 * - 0..7：粉彩绒感（第一套粉彩绒感狗猫精选 8 枚）
 * - 8..15：绘本小景（7 枚圆徽 + 1 枚星空露营夜）
 * - 16：限定（冬日初雪围巾雪人）
 * - 17..18：往期限定（早期专属收藏头像，新增用户不可选）
 */
export const avatarCatalog = [
  "/assets/avatars/demo1/pastel-01.webp",
  "/assets/avatars/demo1/pastel-02.webp",
  "/assets/avatars/demo1/pastel-03.webp",
  "/assets/avatars/demo1/pastel-04.webp",
  "/assets/avatars/demo1/pastel-05.webp",
  "/assets/avatars/demo1/pastel-06.webp",
  "/assets/avatars/demo1/pastel-07.webp",
  "/assets/avatars/demo1/pastel-08.webp",
  "/assets/avatars/demo1/badge-01.webp",
  "/assets/avatars/demo1/badge-02.webp",
  "/assets/avatars/demo1/badge-03.webp",
  "/assets/avatars/demo1/badge-04.webp",
  "/assets/avatars/demo1/badge-05.webp",
  "/assets/avatars/demo1/badge-06.webp",
  "/assets/avatars/demo1/badge-07.webp",
  "/assets/avatars/demo1/badge-08.webp",
  "/assets/avatars/demo1/limited-01.webp",
  "/assets/avatars/demo1/past-limited-01.webp",
  "/assets/avatars/demo1/past-limited-02.webp",
] as const;

export const PAST_LIMITED_AVATARS: readonly number[] = [17, 18];

export type AvatarCategoryId =
  | "pastel"
  | "storybook"
  | "limited"
  | "past-limited";

export interface AvatarCategory {
  id: AvatarCategoryId;
  label: string;
  indices: readonly number[];
  limited?: boolean;
  archived?: boolean;
}

export const avatarCategories: readonly AvatarCategory[] = [
  { id: "pastel", label: "粉彩绒感", indices: [0, 1, 2, 3, 4, 5, 6, 7] },
  { id: "storybook", label: "绘本小景", indices: [8, 9, 10, 11, 12, 13, 14, 15] },
  { id: "limited", label: "限定", indices: [16], limited: true },
  {
    id: "past-limited",
    label: "往期限定",
    indices: [17, 18],
    limited: true,
    archived: true,
  },
] as const;

export const limitedAvatarMeta: Readonly<
  Record<number, { title: string; subtitle: string; tag: string }>
> = {
  16: {
    title: "初雪",
    subtitle: "冬日粉彩限定 · 戴蓝围巾的小狗猫与雪人",
    tag: "限定",
  },
  17: {
    title: "小国王",
    subtitle: "往期限定 · 仅早期已获赠用户可佩戴",
    tag: "往期限定",
  },
  18: {
    title: "秋日柠檬",
    subtitle: "往期限定 · 仅早期已获赠用户可佩戴",
    tag: "往期限定",
  },
};

export function isPastLimitedAvatar(index: number): boolean {
  return PAST_LIMITED_AVATARS.includes(index);
}

export function categoryOfAvatar(index: number): AvatarCategoryId {
  return (
    avatarCategories.find((cat) => cat.indices.includes(index))?.id ?? "pastel"
  );
}
