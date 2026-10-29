import { z } from "zod";

export type MemoryScene = "personal_chat" | "memo_review" | "emotion_review";
// References stay on the server; the model receives field/content only.
export const confirmedMemorySchema = z.object({
  id: z.uuid(),
  version: z.number().int().positive(),
  field: z.enum(["care", "conflict", "tone", "avoid", "focus", "inferred", "shared"]),
  content: z.string().min(1).max(1200),
});
export type ConfirmedMemory = z.infer<typeof confirmedMemorySchema>;
export type ChatLease = { ownerId: string; requestId: string; token: string };
export type ReviewLease = { jobId: string; token: string };
export type ChatMemoryContext = {
  mode: "stream" | "buffered";
  history: { role: "user" | "assistant"; content: string }[];
  confirmed_memories: ConfirmedMemory[];
};
export type ReviewMemoryContext = {
  scope: "memo" | "emotion";
  records: Record<string, unknown>[];
  previous_review: Record<string, unknown> | null;
  relationship_ids: string[];
  period_start: string;
  period_end: string;
  confirmed_memories: ConfirmedMemory[];
};
export type RpcClient = {
  rpc(
    name: string,
    args: Record<string, unknown>,
  ): PromiseLike<{
    data: unknown;
    error: { message: string } | null;
  }>;
};
