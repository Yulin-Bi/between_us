import { z } from "zod";
import type { RpcClient } from "../memory/types.ts";
import { adviceSignalSchema, adviceContextSchema, type AdviceSignal } from "./contract.ts";

export async function runAdviceBatch(db: RpcClient, provider: () => { adviceSignal(input: unknown): Promise<AdviceSignal> }) {
  let published = 0, failed = 0;
  for (let i = 0; i < 2; i++) {
    const claim = await db.rpc("claim_advice_job", { p_limit: 50 });
    if (claim.error) throw Error("QUEUE_UNAVAILABLE");
    if (!claim.data) break;
    const job = z.object({ id: z.uuid(), token: z.uuid() }).strict().parse(claim.data);
    const params = { p_job: job.id, p_token: job.token };
    try {
      const read = await db.rpc("advice_job_context", params);
      if (read.error) throw Error("STALE_CONTEXT");
      const context = adviceContextSchema.parse(read.data);
      const signal = adviceSignalSchema.parse(await provider().adviceSignal(context));
      // Only three finite fields reach stage two. Rendering and checked commit are in SQL.
      const saved = await db.rpc("publish_relationship_advice", { ...params, p_signal: signal });
      if (saved.error) throw Error("STALE_CONTEXT");
      if (saved.data) published++;
    } catch {
      // Never fall back with a private-stage result or log raw model errors.
      await db.rpc("fail_advice_job", params);
      failed++;
    }
  }
  return { published, failed };
}
