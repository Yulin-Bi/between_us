import { z } from "zod";
import { serve, dbError } from "../_shared/http.ts";
import { createLLMProvider } from "../_shared/llm.ts";
const base = { negotiationId: z.uuid(), version: z.number().int().positive() };
const schema = z.discriminatedUnion("action", [
  z
    .object({
      action: z.literal("start"),
      relationshipId: z.uuid(),
      topic: z.string().trim().min(1).max(120),
      requestId: z.uuid(),
    })
    .strict(),
  z.object({ action: z.enum(["join", "revoke", "cancel"]), ...base }).strict(),
  z
    .object({
      action: z.literal("draft"),
      ...base,
      brief: z.string().trim().min(1).max(2000),
    })
    .strict(),
  z
    .object({
      action: z.literal("approve"),
      ...base,
      brief: z.string().trim().min(1).max(2000),
      consent: z.literal(true),
    })
    .strict(),
  z
    .object({ action: z.literal("generate"), ...base, requestId: z.uuid() })
    .strict(),
  z
    .object({
      action: z.literal("vote"),
      ...base,
      proposalId: z.uuid(),
      decision: z.enum(["accept", "reject", "revise"]),
      requestId: z.uuid(),
    })
    .strict(),
  z
    .object({
      action: z.literal("task"),
      taskId: z.uuid(),
      status: z.enum(["open", "done"]),
    })
    .strict(),
]);
serve(async (req, ctx) => {
  const input = schema.parse(await req.json());
  if (input.action !== "generate") {
    const { data, error } = await ctx.supabase.rpc("negotiation_action", {
      action: input.action,
      payload: input,
    });
    if (error) dbError(error.message);
    return Response.json(data);
  }
  const { error: budget } = await ctx.supabase.rpc("charge_ai");
  if (budget) dbError(budget.message);
  const params = {
    actor: ctx.userClaims!.id,
    nid: input.negotiationId,
    version: input.version,
    request_id: input.requestId,
  };
  const { data: claim, error } = await ctx.supabaseAdmin.rpc(
    "generation_action",
    { action: "claim", ...params },
  );
  if (error) dbError(error.message);
  if (claim.existing) return Response.json({ existing: true });
  try {
    const proposal = await createLLMProvider().proposal(claim.briefs);
    const { data, error: finish } = await ctx.supabaseAdmin.rpc(
      "generation_action",
      { action: "finish", ...params, result: proposal },
    );
    if (finish) dbError(finish.message);
    return Response.json(data);
  } catch (error) {
    await ctx.supabaseAdmin.rpc("generation_action", {
      action: "fail",
      ...params,
    });
    throw error;
  }
});
