import { z } from "zod";
import { ApiError } from "../errors.ts";
import type { RpcClient } from "./types.ts";
import {
  extractionContextSchema,
  validateExtraction,
  type ExtractionPlan,
} from "./extraction-contract.ts";
export async function runMemoryBatch(
  db: RpcClient,
  provider: () => { extractMemory(context: unknown): Promise<ExtractionPlan> },
) {
  let done = 0,
    failed = 0;
  await db.rpc("maintain_memory_batch", {});
  await db.rpc("purge_memory_batch", { p_limit: 100 });
  for (let index = 0; index < 2; index++) {
    const claimed = await db.rpc("claim_extraction_job", {});
    if (claimed.error) throw new ApiError("QUEUE_UNAVAILABLE", 503);
    if (!claimed.data) break;
    const job = z.object({ id: z.uuid(), token: z.uuid() }).parse(claimed.data);
    const params = { p_event: job.id, p_token: job.token };
    try {
      const read = await db.rpc("extraction_job_context", params);
      if (read.error)
        throw new ApiError(
          read.error.message.includes("RATE_LIMITED")
            ? "RATE_LIMITED"
            : "STALE_CONTEXT",
          409,
        );
      const context = extractionContextSchema.parse(read.data);
      let plan: ExtractionPlan;
      if (!context.can_extract) {
        plan = {
          operation: "NO_OP",
          type: "episode",
          concise_content: "证据不足",
          factual_basis: [],
          context_tag: "event",
          confidence: 0,
          potential_validity_days: 1,
        };
      } else if (context.scope === "shared" && context.job_kind === "extract") {
        const root = context.records.find(
          (r) => r.source_id === context.root_id,
        );
        if (!root) throw new ApiError("STALE_CONTEXT", 409);
        plan = {
          operation: "ADD",
          type: "shared_fact",
          concise_content: root.content,
          factual_basis: [
            { source_id: root.source_id, quote: root.content.slice(0, 160) },
          ],
          context_tag: "joint_fact",
          confidence: 1,
          potential_validity_days: 180,
        };
      } else
        plan = validateExtraction(
          await provider().extractMemory(context),
          context,
        );
      const saved = await db.rpc("finish_extraction_job", {
        ...params,
        p_plan: plan,
      });
      if (saved.error) throw new ApiError("STALE_CONTEXT", 409);
      done++;
    } catch (error) {
      await db.rpc("fail_extraction_job", {
        ...params,
        p_code: error instanceof ApiError ? error.code : "MODEL_UNAVAILABLE",
      });
      failed++;
    }
  }
  return { done, failed };
}
