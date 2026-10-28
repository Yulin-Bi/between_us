import { handlePersonalChat } from "./handler.ts";
import type { RpcClient } from "../_shared/memory/types.ts";
import type { LLMProvider } from "../_shared/llm.ts";
type ChatModel = Pick<LLMProvider, "personalStream">;
import { buildPreferences } from "../_shared/memory/context-builder.ts";
import { generateContinuousReview } from "../_shared/review-context.ts";
function assert(value: unknown, message = "assertion failed"): asserts value {
  if (!value) throw Error(message);
}
const uuid = () => crypto.randomUUID();
function gate() {
  let open!: () => void;
  const promise = new Promise<void>((r) => (open = r));
  return { promise, open };
}
function setup(mode = "buffered") {
  const ownerId = uuid(),
    requestId = uuid(),
    relationshipId = uuid();
  const memory = {
    id: uuid(),
    version: 1,
    field: "tone" as const,
    content: "简洁",
  };
  const answer = {
    status: "completed",
    threadId: uuid(),
    answer: "一段回复",
    message: "synthetic",
    userMessageId: uuid(),
    assistantMessageId: uuid(),
  };
  const calls: string[] = [];
  let saved = false,
    stale = false,
    claim = true,
    completed = false;
  const user: RpcClient = {
    async rpc(name) {
      calls.push(name);
      return {
        data:
          name === "begin_chat_request"
            ? {
                claimed: claim,
                status: completed ? "completed" : "running",
                mode,
                token: uuid(),
                ...(completed ? answer : {}),
              }
            : { status: "cancelled" },
        error: null,
      };
    },
  };
  const admin: RpcClient = {
    async rpc(name) {
      calls.push(name);
      if (name === "chat_request_context")
        return {
          data: {
            mode,
            history: [],
            confirmed_memories: mode === "buffered" ? [memory] : [],
          },
          error: null,
        };
      if (name === "finish_chat_request") {
        if (stale) return { data: null, error: { message: "STALE_CONTEXT" } };
        saved = true;
        return { data: answer, error: null };
      }
      return { data: null, error: null };
    },
  };
  const abort = new AbortController();
  const req = new Request("http://test/chat", {
    method: "POST",
    body: JSON.stringify({
      requestId,
      relationshipId,
      message: "synthetic",
      consent: true,
    }),
    signal: abort.signal,
  });
  return {
    req,
    abort,
    ownerId,
    user,
    admin,
    answer,
    memory,
    calls,
    get saved() {
      return saved;
    },
    stale() {
      stale = true;
    },
    replay(done = false) {
      claim = false;
      completed = done;
    },
  };
}
async function collect(response: Response) {
  return await response.text();
}
Deno.test(
  "buffered chat discloses no body until generation and checked commit finish",
  async () => {
    const fixture = setup(),
      model = gate(),
      commit = gate();
    const rpc = fixture.admin.rpc;
    fixture.admin.rpc = async (name, args) => {
      if (name === "finish_chat_request") await commit.promise;
      return rpc(name, args);
    };
    const provider = {
      async *personalStream(context: unknown) {
        assert(!JSON.stringify(context).includes(fixture.memory.id));
        yield "一段";
        await model.promise;
        yield "回复";
      },
    } as ChatModel;
    const response = await handlePersonalChat(fixture.req, {
      ...fixture,
      provider: () => provider,
    });
    const reader = response.body!.getReader(),
      decoder = new TextDecoder();
    assert(
      decoder.decode((await reader.read()).value).includes('"type":"mode"'),
    );
    let leaked = false;
    const next = reader.read().then((r) => {
      leaked = true;
      return r;
    });
    await Promise.resolve();
    assert(!leaked);
    model.open();
    for (let i = 0; i < 10; i++) await Promise.resolve();
    assert(!leaked);
    assert(!fixture.saved);
    commit.open();
    const body = decoder.decode((await next).value);
    assert(fixture.saved);
    assert(body.includes('"type":"delta"'));
    assert(body.includes("一段回复"));
    const done = decoder.decode((await reader.read()).value);
    assert(done.includes('"type":"done"'));
    await reader.cancel();
  },
);
Deno.test(
  "stale memory commit and rejected output send no buffered正文",
  async () => {
    for (const invalid of [false, true]) {
      const fixture = setup();
      if (!invalid) fixture.stale();
      const provider = {
        async *personalStream() {
          yield invalid ? fixture.memory.id : "一段回复";
        },
      } as ChatModel;
      const text = await collect(
        await handlePersonalChat(fixture.req, {
          ...fixture,
          provider: () => provider,
        }),
      );
      assert(text.includes('"type":"error"'));
      assert(!text.includes('"type":"delta"'));
      assert(!fixture.saved);
    }
  },
);
Deno.test(
  "cancellation before commit aborts generation and never publishes buffered body",
  async () => {
    const fixture = setup(),
      wait = gate();
    const provider = {
      async *personalStream() {
        yield "一段";
        await wait.promise;
        yield "回复";
      },
    } as ChatModel;
    const response = await handlePersonalChat(fixture.req, {
      ...fixture,
      provider: () => provider,
    });
    const text = collect(response);
    fixture.abort.abort();
    wait.open();
    assert(!(await text).includes('"type":"delta"'));
    assert(!fixture.saved);
    assert(fixture.calls.includes("cancel_chat_request"));
  },
);
Deno.test(
  "completed replay and duplicate running request never call the model or context RPC",
  async () => {
    for (const done of [false, true]) {
      const fixture = setup();
      fixture.replay(done);
      const text = await collect(
        await handlePersonalChat(fixture.req, {
          ...fixture,
          provider: () => {
            throw Error("must not generate");
          },
        }),
      );
      assert(!fixture.calls.includes("chat_request_context"));
      assert(text.includes(done ? '"type":"done"' : '"type":"pending"'));
    }
  },
);
Deno.test(
  "non-memory chat retains per-delta output before commit",
  async () => {
    const fixture = setup("stream"),
      wait = gate();
    const provider = {
      async *personalStream(context: unknown) {
        assert(!JSON.stringify(context).includes("confirmed_preferences"));
        yield "一段";
        await wait.promise;
        yield "回复";
      },
    } as ChatModel;
    const response = await handlePersonalChat(fixture.req, {
      ...fixture,
      provider: () => provider,
    });
    const reader = response.body!.getReader(),
      decoder = new TextDecoder();
    await reader.read();
    assert(decoder.decode((await reader.read()).value).includes("一段"));
    assert(!fixture.saved);
    wait.open();
    let rest = "";
    for (;;) {
      const part = await reader.read();
      if (part.done) break;
      rest += decoder.decode(part.value);
    }
    assert(rest.includes("回复"));
    assert(rest.includes('"type":"done"'));
    assert(fixture.saved);
  },
);
Deno.test(
  "older clients without requestId keep the checked non-memory SSE path",
  async () => {
    const fixture = setup(),
      wait = gate();
    const body = await fixture.req.json();
    delete body.requestId;
    const calls: string[] = [];
    const user: RpcClient = {
      async rpc(name) {
        calls.push(name);
        return {
          data:
        name === "legacy_chat_context_history"
              ? { snapshot_id: uuid(), messages: [] }
              : null,
          error: null,
        };
      },
    };
    const admin: RpcClient = {
      async rpc(name) {
        calls.push(name);
        return { data: fixture.answer.threadId, error: null };
      },
    };
    const provider: ChatModel = {
      async *personalStream(context) {
        assert(!JSON.stringify(context).includes("confirmed_preferences"));
        yield "一段";
        await wait.promise;
        yield "回复";
      },
    };
    const req = new Request("http://test/chat", {
      method: "POST",
      body: JSON.stringify(body),
    });
    const response = await handlePersonalChat(req, {
      ownerId: fixture.ownerId,
      user,
      admin,
      provider: () => provider,
    });
    const reader = response.body!.getReader(),
      decoder = new TextDecoder();
    assert(
      decoder.decode((await reader.read()).value).includes('"type":"delta"'),
    );
    assert(!calls.includes("save_chat_with_context"));
    wait.open();
    let rest = "";
    for (;;) {
      const part = await reader.read();
      if (part.done) break;
      rest += decoder.decode(part.value);
    }
    assert(rest.includes('"type":"done"'));
    assert(!calls.includes("begin_chat_request"));
    assert(!calls.includes("chat_request_context"));
  },
);
Deno.test(
  "full review cycle is batched without preferences as facts; final synthesis has preferences",
  async () => {
    const inputs: Record<string, unknown>[] = [];
    const records = Array.from({ length: 60 }, (_, id) => ({
      id,
      content: "x".repeat(520),
    }));
    await generateContinuousReview(
      {
        scope: "memo",
        records,
        previous_review: { title: "last valid" },
        period_start: "start",
        period_end: "end",
        confirmed_preferences: [{ field: "focus", content: "rest" }],
      },
      {
        async review(input: unknown) {
          inputs.push(input as Record<string, unknown>);
          return {
            title: "synthetic",
            summary: "synthetic summary",
            advice: "synthetic",
          };
        },
      },
    );
    const parts = inputs.filter((x) => x.stage === "partial_summary");
    assert(parts.flatMap((x) => x.records as unknown[]).length === 60);
    assert(parts.every((x) => !x.confirmed_preferences && !x.previous_review));
    assert(JSON.stringify(inputs.at(-1)).includes("confirmed_preferences"));
    assert(JSON.stringify(inputs.at(-1)).includes("last valid"));
    let rejected = false;
    try {
      buildPreferences("memo_review", [
        { id: uuid(), version: 1, field: "care", content: "wrong scene" },
      ]);
    } catch {
      rejected = true;
    }
    assert(rejected);
  },
);
