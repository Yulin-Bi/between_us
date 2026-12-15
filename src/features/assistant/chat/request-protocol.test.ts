import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  executeChatRequest,
  ChatRequestError,
  pendingKey,
  readPending,
  savePending,
  type ChatBackend,
  type RequestState,
} from "./request-protocol";
const request = {
  requestId: "request",
  relationshipId: "space",
  message: "synthetic message",
};
const result: RequestState = {
  status: "completed",
  threadId: "new-thread",
  answer: "saved answer",
  message: request.message,
  userMessageId: "u",
  assistantMessageId: "a",
};
const frame = (data: object) => `data: ${JSON.stringify(data)}\n\n`;
function response(frames: string[]) {
  return new Response(
    new ReadableStream({
      start(c) {
        for (const f of frames) c.enqueue(new TextEncoder().encode(f));
        c.close();
      },
    }),
  );
}
const backend = (
  send: ChatBackend["send"],
  states: RequestState[] = [{ status: "missing" }],
): ChatBackend => ({
  send: vi.fn(send),
  status: vi.fn(async () => (states.length > 1 ? states.shift()! : states[0])),
});
beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
});
it("skips the status round trip only on a fresh send and recovers a lost done", async () => {
  const db = backend(async () => response([frame({ type: "done", ...result })]));
  const fresh = (api: ChatBackend) => executeChatRequest(
    request, api, new AbortController().signal, () => {}, () => {}, undefined, undefined, "new",
  );
  await expect(fresh(db)).resolves.toMatchObject({ answer: result.answer });
  expect(db.status).not.toHaveBeenCalled();
  const interrupted = backend(async () => response([]), [result]);
  await expect(fresh(interrupted)).resolves.toMatchObject({ answer: result.answer });
  expect(interrupted.send).toHaveBeenCalledTimes(1);
  expect(interrupted.status).toHaveBeenCalledTimes(1);
});
it("never puts a model ticket in recovery data or retries an expired ticket", async () => {
  const personal = { ...request, personalTicket: "synthetic-ticket" };
  const setItem = vi.fn();
  savePending({ setItem }, "owner", personal);
  expect(setItem.mock.calls[0][1]).not.toContain("synthetic-ticket");
  const db = backend(async () => Response.json({ detail: "KEY_EXPIRED" }, { status: 409 }));
  await expect(executeChatRequest(
    personal, db, new AbortController().signal, () => {}, () => {}, undefined, undefined, "new",
  )).rejects.toMatchObject({ terminal: true, rejected: true, message: expect.stringContaining("重新连接") });
  expect(db.send).toHaveBeenCalledTimes(1);
  expect(db.status).not.toHaveBeenCalled();
});

it("a fresh explicit 429 releases the request even when the status endpoint is down", async () => {
  const db = backend(async () => new Response(null, { status: 429 }));
  await expect(executeChatRequest(
    request, db, new AbortController().signal, () => {}, () => {}, undefined, undefined, "new",
  )).rejects.toMatchObject({ terminal: true, rejected: true });
  expect(db.status).not.toHaveBeenCalled();
});
it("a refusal on replay cannot discard the result of an earlier delivery", async () => {
  const db = backend(async () => new Response(null, { status: 429 }), [{status: "missing"}, result]);
  await expect(executeChatRequest(
    request, db, new AbortController().signal, () => {}, () => {},
  )).resolves.toMatchObject({ answer: result.answer });
  expect(db.send).toHaveBeenCalledTimes(1);
});
it("streams on WebViews without AbortSignal.any", async () => {
  vi.spyOn(AbortSignal, "any").mockImplementation(() => {
    throw new Error("AbortSignal.any is unavailable in this WebView");
  });
  const db = backend(async () => response([frame({ type: "done", ...result })]));
  await expect(executeChatRequest(
    request, db, new AbortController().signal, () => {}, () => {},
  )).resolves.toMatchObject({ answer: result.answer });
});
it("buffered body can arrive after 22 seconds; heartbeat does not count as body", async () => {
  let output = "",
    aborted = false;
  const db = backend(async (_r, signal) => {
    signal.addEventListener("abort", () => {
      aborted = true;
    });
    return new Response(
      new ReadableStream({
        start(c) {
          c.enqueue(
            new TextEncoder().encode(
              frame({ type: "mode", mode: "buffered" }) + ": ping\n\n",
            ),
          );
          setTimeout(() => {
            c.enqueue(
              new TextEncoder().encode(
                frame({ type: "delta", text: "saved answer" }) +
                  frame({ type: "done", ...result }),
              ),
            );
            c.close();
          }, 30000);
        },
      }),
    );
  });
  const run = executeChatRequest(
    request,
    db,
    new AbortController().signal,
    (t) => (output += t),
    (t) => (output = t),
  );
  await vi.advanceTimersByTimeAsync(23000);
  expect(aborted).toBe(false);
  expect(output).toBe("");
  await vi.advanceTimersByTimeAsync(7000);
  expect(await run).toMatchObject({
    answer: "saved answer",
    threadId: "new-thread",
  });
});
it("stream mode delivers multiple deltas before done", async () => {
  const pieces: string[] = [];
  const db = backend(async () =>
    response([
      frame({ type: "mode", mode: "stream" }),
      frame({ type: "delta", text: "saved " }),
      frame({ type: "delta", text: "answer" }),
      frame({ type: "done", ...result }),
    ]),
  );
  await executeChatRequest(
    request,
    db,
    new AbortController().signal,
    (t) => pieces.push(t),
    () => {},
  );
  expect(pieces).toEqual(["saved ", "answer"]);
});
it("stream mode first-body deadline stays 22 seconds even with heartbeat", async () => {
  const db = backend(
    async () =>
      new Response(
        new ReadableStream({
          start(c) {
            c.enqueue(
              new TextEncoder().encode(
                frame({ type: "mode", mode: "stream" }) + ": ping\n\n",
              ),
            );
          },
        }),
      ),
    [{ status: "missing" }, result],
  );
  const run = executeChatRequest(
    request,
    db,
    new AbortController().signal,
    () => {},
    () => {},
  );
  await vi.advanceTimersByTimeAsync(22001);
  expect(await run).toMatchObject({ threadId: "new-thread" });
  expect(db.status).toHaveBeenCalledTimes(2);
});
it("lost done recovers saved new-thread IDs and replaces partial text without another POST", async () => {
  let text = "";
  const db = backend(
    async () => response([frame({ type: "delta", text: "saved " })]),
    [{ status: "missing" }, result],
  );
  const finished = await executeChatRequest(
    request,
    db,
    new AbortController().signal,
    (t) => (text += t),
    (t) => (text = t),
  );
  expect(text).toBe("saved answer");
  expect(finished).toMatchObject({
    threadId: "new-thread",
    assistantMessageId: "a",
  });
  expect(db.send).toHaveBeenCalledTimes(1);
});
it("reload recovery needs only request ID and never regenerates a running request", async () => {
  const db = backend(async () => {
    throw Error("must not post");
  }, [{ status: "running" }, result]);
  const run = executeChatRequest(
    { ...request, message: undefined },
    db,
    new AbortController().signal,
    () => {},
    () => {},
  );
  await vi.advanceTimersByTimeAsync(1000);
  expect(await run).toMatchObject({ threadId: "new-thread" });
  expect(db.send).not.toHaveBeenCalled();
});
it("total deadline bounds a hung status query independently of stream heartbeats", async () => {
  const db: ChatBackend = {
    status: () => new Promise(() => {}),
    send: vi.fn(),
  };
  const run = executeChatRequest(
    request,
    db,
    new AbortController().signal,
    () => {},
    () => {},
  );
  const assertion = expect(run).rejects.toThrow("请求超时");
  await vi.advanceTimersByTimeAsync(90001);
  await assertion;
});
it("explicit cancellation aborts both pending stream and recovery polling", async () => {
  const db = backend(async () => {
    throw Error("must not post");
  }, [{ status: "running" }]);
  const stop = new AbortController();
  const run = executeChatRequest(
    request,
    db,
    stop.signal,
    () => {},
    () => {},
  );
  const assertion = expect(run).rejects.toBeDefined();
  stop.abort();
  await assertion;
  expect(db.send).not.toHaveBeenCalled();
});
it.each(["failed", "cancelled", "unavailable"] as const)(
  "%s is terminal and never causes automatic regeneration",
  async (status) => {
    const db = backend(async () => response([]), [{ status }]);
    const error = await executeChatRequest(
      request,
      db,
      new AbortController().signal,
      () => {},
      () => {},
    ).catch((e) => e);
    expect(error).toBeInstanceOf(ChatRequestError);
    expect(error.terminal).toBe(true);
    expect(db.send).not.toHaveBeenCalled();
  },
);
it("pending storage is owner/space isolated and contains no message or answer body", () => {
  const values = new Map<string, string>();
  const storage = {
    getItem: (k: string) => values.get(k) ?? null,
    setItem: (k: string, v: string) => {
      values.set(k, v);
    },
  };
  savePending(storage, "A", request);
  expect(readPending(storage, "A", "space")).toEqual({
    requestId: "request",
    relationshipId: "space",
  });
  expect(readPending(storage, "B", "space")).toBeNull();
  expect(readPending(storage, "A", "other")).toBeNull();
  expect(values.get(pendingKey("A", "space"))).not.toContain(
    "synthetic message",
  );
  values.set(pendingKey("A", "space"), JSON.stringify({ ...request, threadId: "t", answer: "old" }));
  expect(readPending(storage, "A", "space")).toEqual({
    requestId: "request", relationshipId: "space", threadId: "t",
  });
});
it("handles live status, pre-tool reset, streaming deltas, and insight frames", async () => {
  let output = "";
  const statuses: string[] = [];
  const db = backend(async () =>
    response([
      frame({ type: "mode", mode: "buffered" }),
      frame({ type: "delta", text: "我先看看" }),
      frame({ type: "reset" }),
      frame({ type: "status", text: "正在查阅近期备忘…" }),
      frame({ type: "delta", text: "saved " }),
      frame({ type: "delta", text: "answer" }),
      frame({
        type: "insight",
        recalledMemories: [],
        toolCalls: [{ tool: "read_my_memos", count: 1 }],
        draftActions: [],
      }),
      frame({ type: "done", ...result }),
    ]),
  );
  const finished = await executeChatRequest(
    request,
    db,
    new AbortController().signal,
    (t) => (output += t),
    (t) => (output = t),
    undefined,
    (s) => statuses.push(s),
  );
  expect(output).toBe("saved answer");
  expect(statuses).toEqual(["", "正在查阅近期备忘…", "", ""]);
  expect(finished.insight?.toolCalls).toEqual([
    { tool: "read_my_memos", count: 1 },
  ]);
});

it.each([
  ["stream", 22000, 30000],
  ["buffered", 65000, 70000],
] as const)(
  "keeps a running %s turn alive past the first-body probe",
  async (mode, probeAt, finishAt) => {
    let earlyAbort = false;
    const db = backend(
      async (_request, signal) =>
        new Response(
          new ReadableStream({
            start(c) {
              const encode = (event: object) =>
                new TextEncoder().encode(frame(event));
              c.enqueue(encode({ type: "mode", mode }));
              setTimeout(() => {
                earlyAbort = signal.aborted;
                if (!earlyAbort) {
                  c.enqueue(encode({ type: "done", ...result }));
                  c.close();
                }
              }, finishAt);
            },
          }),
        ),
      [{ status: "running" }],
    );
    const run = executeChatRequest(
      request,
      db,
      new AbortController().signal,
      () => {},
      () => {},
      undefined,
      undefined,
      "new",
    );
    await vi.advanceTimersByTimeAsync(probeAt + 1);
    expect(db.status).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(finishAt - probeAt);
    expect(earlyAbort).toBe(false);
    await expect(run).resolves.toMatchObject({ answer: result.answer });
    expect(db.send).toHaveBeenCalledTimes(1);
  },
);
