import { z } from "zod";
import { serve, ApiError, dbError } from "../_shared/http.ts";
import { createLLMProvider } from "../_shared/llm.ts";
const schema = z
  .object({
    relationshipId: z.uuid(),
    threadId: z.uuid().optional(),
    message: z.string().trim().min(1).max(2000),
    consent: z.literal(true),
  })
  .strict();
serve(async (req, ctx) => {
  const input = schema.parse(await req.json());
  const uid = ctx.userClaims!.id;
  const { data: space, error: spaceError } = await ctx.supabase
    .from("relationships")
    .select("id")
    .eq("id", input.relationshipId)
    .single();
  if (spaceError || !space) throw new ApiError("FORBIDDEN", 403);
  if (input.threadId) {
    const { data } = await ctx.supabase
      .from("agent_threads")
      .select("id")
      .eq("id", input.threadId)
      .eq("owner_id", uid)
      .eq("relationship_id", input.relationshipId)
      .single();
    if (!data) throw new ApiError("FORBIDDEN", 403);
  }
  const { error: budget } = await ctx.supabase.rpc("charge_ai");
  if (budget) dbError(budget.message);
  const history = input.threadId
    ? await ctx.supabase
        .from("agent_messages")
        .select("role,content")
        .eq("thread_id", input.threadId)
        .eq("owner_id", uid)
        .eq("relationship_id", input.relationshipId)
        .order("created_at", { ascending: false })
        .limit(10)
    : { data: [], error: null };
  if (history.error) throw new ApiError("FORBIDDEN", 403);
  const answer = await createLLMProvider().personal({
    history: [...(history.data ?? [])].reverse(),
    message: input.message,
  });
  const { data: threadId, error } = await ctx.supabaseAdmin.rpc(
    "save_chat_admin",
    {
      actor: uid,
      rid: input.relationshipId,
      tid: input.threadId ?? null,
      user_text: input.message,
      assistant_text: answer,
    },
  );
  if (error) dbError(error.message);
  return Response.json({ threadId, answer });
});
