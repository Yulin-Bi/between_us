import { afterEach, expect, it, vi } from "vitest";
import {
  executeChatRequest,
  type ChatBackend,
} from "../features/assistant/chat/request-protocol";

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
});

it.each([
  ["new", "AI_BUSY", 0],
  ["new", "GATEWAY_ERROR", 1],
  ["resume", "AI_BUSY", 2],
] as const)("reconciles %s requests on %s only when needed", async (intent, code, calls) => {
  const status = vi.fn().mockResolvedValue({ status: "missing" });
  const send = vi.fn(async () => Response.json({ code }, { status: 503 }));
  const turn = executeChatRequest(
    { requestId: "r", relationshipId: "s", message: "fixture" },
    { status, send },
    new AbortController().signal,
    vi.fn(), vi.fn(), undefined, undefined, intent,
  );
  if (code === "AI_BUSY")
    await expect(turn).rejects.toMatchObject({ terminal: true, rejected: true });
  else await expect(turn).rejects.toThrow("发送失败");
  expect(status).toHaveBeenCalledTimes(calls);
  expect(send).toHaveBeenCalledOnce();
});

it("keeps the committed answer and later tool metadata in a single buffered response", async () => {
  const answer = "已校验的回复".repeat(200);
  const toolCalls = [{ tool: "read_my_memos", count: 1 }];
  const events = [
    { type: "mode", mode: "buffered" },
    { type: "status", text: "正在整理回复…" },
    { type: "delta", text: answer },
    { type: "insight", toolCalls },
    { type: "done", threadId: "t", answer },
  ];
  const onDelta = vi.fn();
  const onInsight = vi.fn();
  const result = await executeChatRequest(
    { requestId: "r", relationshipId: "s", message: "fixture" },
    {
      status: vi.fn(),
      send: async () =>
        new Response(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")),
    },
    new AbortController().signal,
    onDelta,
    vi.fn(),
    onInsight,
    undefined,
    "new",
  );
  expect(onDelta).toHaveBeenCalledExactlyOnceWith(answer);
  expect(onInsight).toHaveBeenCalledOnce();
  expect(result).toMatchObject({ answer, insight: { toolCalls } });
});

it.each([false, true])(
  "a late tool switches the UI to buffered delivery with partial text = %s",
  async (partial) => {
    vi.useFakeTimers();
    let text = "";
    const status = vi.fn();
    const backend: ChatBackend = {
      status,
      send: async () =>
        new Response(
          new ReadableStream({
            start(controller) {
              const frame = (event: object) =>
                controller.enqueue(
                  new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`),
                );
              frame({ type: "mode", mode: "stream" });
              if (partial) frame({ type: "delta", text: "draft" });
              setTimeout(() => {
                if (partial) frame({ type: "reset" });
                frame({ type: "mode", mode: "buffered" });
                frame({ type: "status", text: "reading" });
              }, 5000);
              setTimeout(() => {
                frame({ type: "delta", text: "confirmed" });
                frame({ type: "done", answer: "confirmed", threadId: "t" });
                controller.close();
              }, 30000);
            },
          }),
        ),
    };
    const request = executeChatRequest(
      { requestId: "r", relationshipId: "s", message: "fixture" },
      backend,
      new AbortController().signal,
      (value) => (text += value),
      (value) => (text = value),
      undefined,
      undefined,
      "new",
    );
    await vi.advanceTimersByTimeAsync(1000);
    expect(text).toBe(partial ? "draft" : "");
    await vi.advanceTimersByTimeAsync(22000);
    expect(text).toBe("");
    expect(status).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(7000);
    await expect(request).resolves.toMatchObject({ answer: "confirmed" });
    expect(text).toBe("confirmed");
  },
);
