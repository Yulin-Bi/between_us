import { z } from "zod";
export const RECORD_LIMIT = 520;
export const recordLength = (content: string) =>
  Array.from(content.trim()).length;
export const recordContent = z
  .string()
  .trim()
  .min(1, "写一点再保存吧")
  .refine(
    (content) => recordLength(content) <= RECORD_LIMIT,
    "每条记录最多 520 字，请精简后保存。",
  );
