import { z } from "zod";
import { recordContent } from "./record-content";
/** 关系类型文案与 v15 原型一致：一个词，能在空间卡片和关系标题里直接读。 */
export const kinds = {
  couple: "伴侣",
  friend: "好友",
  roommate: "室友",
  family: "家人",
  partner: "搭档",
  custom: "其他",
};
export const spaceInput = z.object({
  name: z.string().trim().min(1).max(40),
  type: z.enum(["couple", "friend", "roommate", "family", "partner", "custom"]),
});
export const noteInput = z.object({
  content: recordContent,
  mood: z.string().max(20),
});
export type Space = z.infer<typeof spaceInput> & {
  id: string;
  is_companion?: boolean;
  pairing_locked?: boolean;
};
export type Note = z.infer<typeof noteInput> & {
  id: string;
  relationship_id: string;
  created_at: string;
};
export type Topic = {
  id: string;
  relationship_id: string;
  topic: string;
  status: string;
  brief: string;
  approved: boolean;
};
export type Data = { spaces: Space[]; notes: Note[]; topics: Topic[] };
export const dataSchema: z.ZodType<Data> = z.object({
  spaces: z.array(spaceInput.extend({ id: z.string() })),
  notes: z.array(
    noteInput.extend({
      content: z.string(),
      id: z.string(),
      relationship_id: z.string(),
      created_at: z.string(),
    }),
  ),
  topics: z.array(
    z.object({
      id: z.string(),
      relationship_id: z.string(),
      topic: z.string(),
      status: z.string(),
      brief: z.string(),
      approved: z.boolean(),
    }),
  ),
});
