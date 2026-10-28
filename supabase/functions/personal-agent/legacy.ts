import { z } from "zod";
import { ApiError } from "../_shared/errors.ts";
import type { LLMProvider } from "../_shared/llm.ts";
import type { RpcClient } from "../_shared/memory/types.ts";
import { validatePersonalOutput } from "../_shared/memory/context-builder.ts";

// Older installed clients cannot supply an idempotency key. Keep their original
// non-memory SSE contract; never silently upgrade them to buffered memory use.
export async function legacyChat(
  req: Request,
  input: { relationshipId: string; threadId?: string; message: string },
  deps: {
    user: RpcClient;
    admin: RpcClient;
    provider: () => Pick<LLMProvider, "personalStream">;
  },
) {
  const history = await deps.user.rpc("legacy_chat_context_history", {
    p_relationship: input.relationshipId,
    p_thread: input.threadId ?? null,
  });
  if (history.error) throw new ApiError("FORBIDDEN", 403);
  const snapshot = z
    .object({
      snapshot_id: z.uuid(),
      messages: z.array(z.object({ role: z.string(), content: z.string() })),
    })
    .parse(history.data);
  const budget = await deps.user.rpc("charge_ai", {});
  if (budget.error) throw new ApiError("RATE_LIMITED", 429);
  const abort = new AbortController(),
    signal = AbortSignal.any([req.signal, abort.signal]),
    encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      const send = (value: unknown) => {
        if (signal.aborted) return;
        controller.enqueue(
          encoder.encode(`data: ${JSON.stringify(value)}\n\n`),
        );
      };
      const heartbeat = setInterval(() => {
        if (!signal.aborted)
          try {
            controller.enqueue(encoder.encode(": ping\n\n"));
          } catch {
            abort.abort();
          }
      }, 15000);
      try {
        let full = "";
        for await (const piece of deps
          .provider()
          .personalStream(
            { history: snapshot.messages, message: input.message },
            "chat",
            signal,
          )) {
          if (signal.aborted) return;
          full += piece;
          if (full.length > 8000) throw new ApiError("MODEL_UNAVAILABLE", 502);
          send({ type: "delta", text: piece });
        }
        if (signal.aborted) return;
        validatePersonalOutput(full, []);
        const saved = await deps.admin.rpc("save_chat_with_context", {
          p_snapshot: snapshot.snapshot_id,
          p_user_text: input.message,
          p_assistant_text: full,
        });
        if (saved.error) throw new ApiError("STALE_CONTEXT", 409);
        send({ type: "done", threadId: saved.data });
      } catch (error) {
        if (!signal.aborted)
          try {
            send({
              type: "error",
              code:
                error instanceof ApiError ? error.code : "MODEL_UNAVAILABLE",
            });
          } catch {
            /* closed */
          }
      } finally {
        clearInterval(heartbeat);
        try {
          controller.close();
        } catch {
          /* closed */
        }
      }
    },
    cancel() {
      abort.abort();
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
}
