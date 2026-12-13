import { z } from "zod";
import { avatarCatalog } from "./avatar-catalog";
export const profileSchema = z.object({
  nickname: z.string().trim().min(1).max(24),
  avatar: z
    .number()
    .int()
    .min(0)
    .max(avatarCatalog.length - 1),
});
export const fallbackProfile = { nickname: "知间朋友", avatar: 0 };
// Recover fields independently so a stale avatar never discards a valid name.
export function readProfile(value: unknown) {
  const object = z
    .object({
      nickname: z.unknown().optional(),
      avatar: z.unknown().optional(),
    })
    .safeParse(value);
  const nickname = profileSchema.shape.nickname.safeParse(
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
