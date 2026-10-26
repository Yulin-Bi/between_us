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
// SSE 事件协议（下行）：
//   data: {"type":"delta","text":"…"}      增量文本
//   data: {"type":"done","threadId":"…"}   完成且已落库
//   data: {"type":"error","code":"…"}      中途失败（未落库，可重试）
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
  const context = {
    history: [...(history.data ?? [])].reverse(),
    message: input.message,
  };
  const provider = createLLMProvider();
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      // 客户端断开（用户点停止 / 离开页面）后：停止上游模型、丢弃这一轮，不落库。
      // 注意：charge_ai 已在进入流之前扣费，这里不做退还（额度与调用次数绑定）。
      let cancelled = req.signal.aborted;
      const onAbort = () => {
        cancelled = true;
      };
      req.signal.addEventListener("abort", onAbort, { once: true });
      const send = (payload: unknown): boolean => {
        if (cancelled) return false;
        try {
          controller.enqueue(
            encoder.encode(`data: ${JSON.stringify(payload)}\n\n`),
          );
          return true;
        } catch {
          cancelled = true;
          return false;
        }
      };
      // 心跳注释帧：让代理/移动网络知道连接还活着，客户端解析器会忽略。
      const heartbeat = setInterval(() => {
        if (cancelled) return;
        try {
          controller.enqueue(encoder.encode(": ping\n\n"));
        } catch {
          cancelled = true;
        }
      }, 15000);
      let full = "";
      try {
        for await (const delta of provider.personalStream(
          context,
          "chat",
          req.signal,
        )) {
          if (cancelled) return;
          full += delta;
          if (!send({ type: "delta", text: delta })) return;
        }
        if (cancelled) return;
        // 流结束后落库（与旧 JSON 协议同一 RPC），成功才算 done。
        const { data: threadId, error } = await ctx.supabaseAdmin.rpc(
          "save_chat_admin",
          {
            actor: uid,
            rid: input.relationshipId,
            tid: input.threadId ?? null,
            user_text: input.message,
            assistant_text: full,
          },
        );
        if (error) throw new ApiError("CONFLICT", 409);
        send({ type: "done", threadId });
      } catch (error) {
        if (!cancelled)
          send({
            type: "error",
            code:
              error instanceof ApiError ? error.code : "MODEL_UNAVAILABLE",
          });
      } finally {
        clearInterval(heartbeat);
        req.signal.removeEventListener("abort", onAbort);
        try {
          controller.close();
        } catch {
          /* 已关闭 */
        }
      }
    },
  });
  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
      "X-Content-Type-Options": "nosniff",
    },
  });
});
