import { z } from "zod";
import { ApiError } from "../errors.ts";
import type { MemoryProvider } from "./provider.ts";
import {
  confirmedMemorySchema,
  type ChatLease,
  type ReviewLease,
  type RpcClient,
} from "./types.ts";

const memories = z.array(confirmedMemorySchema).max(11).default([]);
const chatSchema = z.object({
  mode: z.enum(["stream", "buffered"]),
  history: z
    .array(
      z.object({ role: z.enum(["user", "assistant"]), content: z.string() }),
    )
    .max(10),
  confirmed_memories: memories,
});
const reviewSchema = z.object({
  scope: z.enum(["memo", "emotion"]),
  records: z.array(z.record(z.string(), z.unknown())),
  previous_review: z.record(z.string(), z.unknown()).nullable(),
  relationship_ids: z.array(z.uuid()),
  period_start: z.string(),
  period_end: z.string(),
  confirmed_memories: memories,
});
export class SupabaseMemoryProvider implements MemoryProvider {
  constructor(private db: RpcClient) {}
  private async read(name: string, args: Record<string, unknown>) {
    const result = await this.db.rpc(name, args);
    if (result.error)
      throw new ApiError(
        result.error.message.includes("RATE_LIMITED")
          ? "RATE_LIMITED"
          : "STALE_CONTEXT",
        409,
      );
    return result.data;
  }
  async chat(lease: ChatLease) {
    return chatSchema.parse(
      await this.read("chat_request_context", {
        p_owner: lease.ownerId,
        p_request: lease.requestId,
        p_token: lease.token,
      }),
    );
  }
  async review(lease: ReviewLease) {
    return reviewSchema.parse(
      await this.read("review_job_context", {
        jid: lease.jobId,
        token: lease.token,
      }),
    );
  }
}
