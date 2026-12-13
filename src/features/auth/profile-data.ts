import { z } from "zod";
import { avatarCatalog } from "./avatar-catalog";

export const NICKNAME_MAX = 9;

export function nicknameCharCount(value: string) {
  return Array.from(value.trim()).length;
}

export const profileSchema = z.object({
  nickname: z
    .string()
    .trim()
    .min(1)
    .refine((v) => Array.from(v).length <= NICKNAME_MAX, {
      message: `昵称最多 ${NICKNAME_MAX} 个字`,
    }),
  avatar: z.number().int().min(0).max(avatarCatalog.length - 1),
});
export const fallbackProfile = { nickname: "知间朋友", avatar: 0 };

// Allow reading legacy pre-limit nicknames (<= 24 chars) without wiping them until user edits.
const readableNicknameSchema = z
  .string()
  .trim()
  .min(1)
  .refine((v) => Array.from(v).length <= 24);

// Recover fields independently so a stale avatar never discards a valid name.
export function readProfile(value: unknown) {
  const object = z
    .object({ nickname: z.unknown().optional(), avatar: z.unknown().optional() })
    .safeParse(value);
  const nickname = readableNicknameSchema.safeParse(
    object.success ? object.data.nickname : undefined,
  );
  const avatar = profileSchema.shape.avatar.safeParse(
    object.success ? object.data.avatar : undefined,
  );
  return {
    nickname: nickname.success ? nickname.data : fallbackProfile.nickname,
    avatar: avatar.success ? avatar.data : fallbackProfile.avatar,
  };
}
