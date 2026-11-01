import { z } from "zod";
import { ApiError } from "../errors.ts";
import type { RpcClient } from "./types.ts";
import { buildExtractionInput } from "./extraction-input.ts";
import {
  extractionContextSchema,
  validateDailyExtraction,
  type DailyExtractionPlan,
} from "./extraction-contract.ts";
export async function runMemoryBatch(
  db: RpcClient,
  provider: () => {
    extractDailyMemory(context: unknown): Promise<DailyExtractionPlan>;
  },
) {
  let done = 0,
    failed = 0;
  await db.rpc("maintain_memory_batch", {});
  await db.rpc("purge_memory_batch", { p_limit: 100 });
  for (let index = 0; index < 2; index++) {
    // Both kinds share the same worker. Alternate preference so deterministic
    // facts and the daily inference backlog cannot starve each other.
    const first =
      index === 0 ? "claim_daily_memory_job" : "claim_extraction_job";
    let daily = first === "claim_daily_memory_job";
    let claimed = await db.rpc(first, {});
    if (claimed.error) throw new ApiError("QUEUE_UNAVAILABLE", 503);
    if (!claimed.data) {
      daily = !daily;
      claimed = await db.rpc(
        daily ? "claim_daily_memory_job" : "claim_extraction_job",
        {},
      );
      if (claimed.error) throw new ApiError("QUEUE_UNAVAILABLE", 503);
    }
    if (!claimed.data) break;
    const job = z.object({ id: z.uuid(), token: z.uuid() }).parse(claimed.data);
    const params = { p_event: job.id, p_token: job.token };
    try {
      const read = await db.rpc("extraction_job_context", params);
      if (read.error) throw new ApiError("STALE_CONTEXT", 409);
      const context = extractionContextSchema.parse(read.data);
      if (daily) {
        const plan = validateDailyExtraction(
          await provider().extractDailyMemory(buildExtractionInput(context)),
          context,
        );
        const saved = await db.rpc("finish_daily_memory_job", {
          ...params,
          p_plans: plan.memories,
        });
        if (saved.error) throw new ApiError("STALE_CONTEXT", 409);
        done++;
        continue;
      }
      if (context.scope === "shared" && context.job_kind === "extract") {
        const root = context.records.find(
          (r) => r.source_id === context.root_id,
        );
        if (!root) throw new ApiError("STALE_CONTEXT", 409);
        const plan = {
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
        const saved = await db.rpc("finish_extraction_job", {
          ...params,
          p_plan: plan,
        });
        if (saved.error) throw new ApiError("STALE_CONTEXT", 409);
        done++;
      } else throw new ApiError("DAILY_JOB_REQUIRED", 409);
    } catch (error) {
      const marked = await db.rpc(
        daily ? "fail_daily_memory_job" : "fail_extraction_job",
        {
          ...params,
          p_code: error instanceof ApiError ? error.code : "MODEL_UNAVAILABLE",
        },
      );
      if (marked.error) throw new ApiError("QUEUE_UNAVAILABLE", 503);
      failed++;
    }
  }
  return { done, failed };
}
