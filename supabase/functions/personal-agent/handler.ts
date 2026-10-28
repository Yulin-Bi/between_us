import { z } from "zod";
import { ApiError } from "../_shared/errors.ts";
import type { LLMProvider } from "../_shared/llm.ts";
import { SupabaseMemoryProvider } from "../_shared/memory/supabase-provider.ts";
import {
  buildPreferences,
  validatePersonalOutput,
} from "../_shared/memory/context-builder.ts";
import type { RpcClient } from "../_shared/memory/types.ts";
import { legacyChat } from "./legacy.ts";

const schema = z
  .object({
    requestId: z.uuid().optional(),
    relationshipId: z.uuid(),
    threadId: z.uuid().optional(),
    message: z.string().trim().min(1).max(2000),
    consent: z.literal(true),
  })
  .strict();
const claimSchema = z.object({
  claimed: z.boolean(),
  status: z.string(),
  mode: z.enum(["stream", "buffered"]).optional(),
  token: z.uuid().optional(),
  code: z.string().nullable().optional(),
  threadId: z.uuid().optional(),
  answer: z.string().optional(),
  userMessageId: z.uuid().optional(),
  assistantMessageId: z.uuid().optional(),
});
const completedSchema = z.object({
  status: z.literal("completed"),
  threadId: z.uuid(),
  answer: z.string().min(1),
  userMessageId: z.uuid(),
  assistantMessageId: z.uuid(),
});
export async function handlePersonalChat(
  req: Request,
  deps: {
    ownerId: string;
    user: RpcClient;
    admin: RpcClient;
    provider: () => Pick<LLMProvider, "personalStream">;
  },
) {
  const input = schema.parse(await req.json());
  const requestId = input.requestId;
  if (!requestId) return legacyChat(req, input, deps);
  const claimed = await deps.user.rpc("begin_chat_request", {
    p_request: requestId,
    p_relationship: input.relationshipId,
    p_thread: input.threadId ?? null,
    p_message: input.message,
  });
  if (claimed.error) {
    const code = ["RATE_LIMITED", "FORBIDDEN", "REQUEST_MISMATCH"].find((x) =>
      claimed.error!.message.includes(x),
    );
    throw new ApiError(code ?? "CONFLICT", code === "RATE_LIMITED" ? 429 : 409);
  }
  const claim = claimSchema.parse(claimed.data);
  const encoder = new TextEncoder();
  const abort = new AbortController();
  const signal = AbortSignal.any([req.signal, abort.signal]);
  const lease = {
    p_owner: deps.ownerId,
    p_request: requestId,
    p_token: claim.token,
  };
  const cancel = () => {
    abort.abort();
    // Cancellation and commit race under the same database gate. A commit that
    // already won remains completed and recoverable.
    void Promise.resolve(
      deps.user.rpc("cancel_chat_request", {
        p_request: requestId,
        p_relationship: input.relationshipId,
      }),
    ).catch(() => {});
  };
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      let closed = false;
      const send = (payload: unknown) => {
        if (signal.aborted || closed) return false;
        try {
          controller.enqueue(
            encoder.encode(`data: ${JSON.stringify(payload)}\n\n`),
          );
          return true;
        } catch {
          cancel();
          return false;
        }
      };
      const onAbort = () => cancel();
      req.signal.addEventListener("abort", onAbort, { once: true });
      const heartbeat = setInterval(() => {
        if (signal.aborted || closed) return;
        try {
          controller.enqueue(encoder.encode(": ping\n\n"));
        } catch {
          cancel();
        }
      }, 15000);
      try {
        if (signal.aborted) {
          cancel();
          return;
        }
        send({ type: "mode", mode: claim.mode ?? "stream" });
        if (!claim.claimed) {
          if (claim.status === "completed") {
            const result = completedSchema.parse(claim);
            send({ type: "delta", text: result.answer });
            send({ type: "done", ...result, requestId });
          } else if (claim.status === "running") send({ type: "pending" });
          else
            send({ type: "error", code: claim.code ?? "REQUEST_UNAVAILABLE" });
          return;
        }
        if (!claim.token) throw new ApiError("CONFLICT", 409);
        const context = await new SupabaseMemoryProvider(deps.admin).chat({
          ownerId: deps.ownerId,
          requestId,
          token: claim.token,
        });
        if (
          context.mode !== claim.mode ||
          (context.mode === "stream" && context.confirmed_memories.length)
        )
          throw new ApiError("STALE_CONTEXT", 409);
        const preferences = buildPreferences(
          "personal_chat",
          context.confirmed_memories,
        );
        const prompt = {
          history: context.history,
          message: input.message,
          ...(preferences.length ? { confirmed_preferences: preferences } : {}),
        };
        let full = "";
        for await (const delta of deps
          .provider()
          .personalStream(prompt, "chat", signal)) {
          if (signal.aborted) return;
          full += delta;
          if (full.length > 8000) throw new ApiError("MODEL_UNAVAILABLE", 502);
          if (
            context.mode === "stream" &&
            !send({ type: "delta", text: delta })
          )
            return;
        }
        if (signal.aborted) return;
        validatePersonalOutput(full, context.confirmed_memories);
        const saved = await deps.admin.rpc("finish_chat_request", {
          ...lease,
          p_message: input.message,
          p_answer: full,
        });
        if (saved.error) throw new ApiError("STALE_CONTEXT", 409);
        const result = completedSchema.parse(saved.data);
        // Buffered memory output is disclosed only AFTER atomic commit.
        if (context.mode === "buffered")
          send({ type: "delta", text: result.answer });
        send({ type: "done", ...result, requestId });
      } catch (error) {
        const code = signal.aborted
          ? "CANCELLED"
          : error instanceof ApiError
            ? error.code
            : "MODEL_UNAVAILABLE";
        if (claim.claimed && claim.token) {
          await Promise.resolve(
            deps.admin.rpc("fail_chat_request", { ...lease, p_code: code }),
          ).catch(() => {});
        }
        send({ type: "error", code });
      } finally {
        clearInterval(heartbeat);
        req.signal.removeEventListener("abort", onAbort);
        closed = true;
        try {
          controller.close();
        } catch {
          /* reader closed */
        }
      }
    },
    cancel,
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
