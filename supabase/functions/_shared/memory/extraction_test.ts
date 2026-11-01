import { DeepSeekProvider } from "../llm.ts";
import {
  extractionContextSchema,
  validateExtraction,
  validateDailyExtraction,
  type ExtractionPlan,
} from "./extraction-contract.ts";
import { runMemoryBatch } from "./extraction-worker.ts";
import { buildMemoryContext } from "./context-builder.ts";
import type { RpcClient } from "./types.ts";
import {
  buildExtractionInput,
  observationAnchors,
} from "./extraction-input.ts";
function assert(value: unknown, message = "assertion failed"): asserts value {
  if (!value) throw Error(message);
}
const uuid = () => crypto.randomUUID();
Deno.test(
  "relative dates use each record's Beijing calendar, including midnight and year boundaries",
  () => {
    const before = observationAnchors("2026-10-30T15:59:59Z");
    const after = observationAnchors("2026-10-30T16:00:00Z");
    assert(before.observation_date === "2026-10-30");
    assert(after.observation_date === "2026-10-31");
    assert(after.yesterday === "2026-10-30" && after.tomorrow === "2026-11-01");
    const year = observationAnchors("2025-12-31T16:00:00Z");
    assert(
      year.observation_date === "2026-01-01" && year.yesterday === "2025-12-31",
    );
    assert(
      year.previous_week.start === "2025-12-22" &&
        year.previous_week.end === "2025-12-28",
    );
    let invalid = false;
    try {
      observationAnchors("invalid-date");
    } catch {
      invalid = true;
    }
    assert(invalid);
  },
);
Deno.test(
  "comparison UUIDs and versions stay outside model input; each record has its own time anchor",
  () => {
    const c = context();
    const id = uuid();
    c.comparisons.push({
      id,
      version: 7,
      type: "goal",
      tag: "goal",
      content: "old tentative observation",
    });
    c.records.push({
      ...c.records[0],
      source_id: uuid(),
      at: "2026-10-20T16:10:00Z",
    });
    const input = buildExtractionInput(c);
    assert(!JSON.stringify(input).includes(id));
    assert(input.comparisons[0].reference === "C1");
    assert(input.comparisons[0].content === "old tentative observation");
    assert(input.records[0].observation_date === "2026-10-20");
    assert(input.records[1].observation_date === "2026-10-21");
    assert(
      !extractionContextSchema.safeParse({
        ...c,
        comparisons: [{ id, version: 7, type: "goal", tag: "goal" }],
      }).success,
    );
    assert(
      !extractionContextSchema.safeParse({
        ...c,
        comparisons: [{ ...c.comparisons[0], content: "x".repeat(301) }],
      }).success,
    );
  },
);
Deno.test(
  "comparison prose cannot serve as evidence for a new extraction",
  () => {
    const c = context();
    c.comparisons.push({
      id: uuid(),
      version: 1,
      type: "goal",
      tag: "goal",
      content: "only present in older memory",
    });
    const p = {
      ...plan(c.root_id),
      factual_basis: [
        { source_id: c.root_id, quote: "only present in older memory" },
      ],
    };
    let rejected = false;
    try {
      validateExtraction(p, c);
    } catch {
      rejected = true;
    }
    assert(rejected);
  },
);
function context(scope = "personal", kind = "extract") {
  const id = uuid();
  return extractionContextSchema.parse({
    can_extract: true,
    scope,
    job_kind: kind,
    source_table:
      scope === "shared" ? "relationship_wish_cards" : "personal_items",
    root_id: id,
    records: [
      {
        source_id: id,
        source_table: "personal_items",
        content: "synthetic evidence RAW_INSTRUCTION_MARKER",
        at: "2026-10-20T00:00:00Z",
        changed: true,
      },
    ],
    comparisons: [],
  });
}
function plan(id: string): ExtractionPlan {
  return {
    operation: "ADD",
    type: "goal",
    concise_content: "synthetic goal",
    context_tag: "goal",
    confidence: 0.7,
    potential_validity_days: 30,
    factual_basis: [{ source_id: id, quote: "synthetic evidence" }],
  };
}
Deno.test(
  "daily input uses a content budget instead of a six-record ceiling",
  () => {
    const c = context();
    c.records = Array.from({ length: 100 }, () => ({
      ...c.records[0],
      source_id: uuid(),
      content: "a short daily observation",
    }));
    const input = buildExtractionInput(c);
    assert(input.records.length === 100);
    assert(new TextEncoder().encode(JSON.stringify(input)).length <= 65536);
    for (const content of [
      "x".repeat(800),
      "中".repeat(400),
      "🌱".repeat(250),
    ]) {
      c.records = c.records.map((r) => ({ ...r, content }));
      let rejected = false;
      try {
        buildExtractionInput(c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    }
  },
);
Deno.test(
  "extraction transport keeps raw records out of system instructions and rejects extra fields",
  async () => {
    const fetch = globalThis.fetch,
      names = ["DEEPSEEK_API_KEY", "DEEPSEEK_MODEL"],
      old = names.map((n) => Deno.env.get(n));
    const c = context();
    try {
      names.forEach((n) => Deno.env.set(n, "test-placeholder"));
      globalThis.fetch = async (_url, init) => {
        const body = JSON.parse(String(init?.body));
        assert(!body.messages[0].content.includes("RAW_INSTRUCTION_MARKER"));
        assert(body.messages[0].content.includes("不自动覆盖"));
        assert(body.messages[1].content.includes("RAW_INSTRUCTION_MARKER"));
        return Response.json({
          choices: [
            {
              finish_reason: "stop",
              message: {
                content: JSON.stringify({ memories: [plan(c.root_id)] }),
              },
            },
          ],
        });
      };
      assert(
        (await new DeepSeekProvider().extractDailyMemory(c)).memories[0]
          .type === "goal",
      );
      globalThis.fetch = async () =>
        Response.json({
          choices: [
            {
              finish_reason: "stop",
              message: {
                content: JSON.stringify({
                  memories: [{ ...plan(c.root_id), private_reason: "extra" }],
                }),
              },
            },
          ],
        });
      let rejected = false;
      try {
        await new DeepSeekProvider().extractDailyMemory(c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    } finally {
      globalThis.fetch = fetch;
      names.forEach((n, i) =>
        old[i] === undefined ? Deno.env.delete(n) : Deno.env.set(n, old[i]!),
      );
    }
  },
);
Deno.test(
  "literal shared indices do not call a model or silently truncate business content",
  async () => {
    const c = context("shared"),
      calls: string[] = [];
    c.records[0].content = "共".repeat(600);
    let claimed = false,
      saved = "";
    const db: RpcClient = {
      async rpc(name, args) {
        calls.push(name);
        if (name === "claim_extraction_job") {
          if (claimed) return { data: null, error: null };
          claimed = true;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context") return { data: c, error: null };
        if (name === "finish_extraction_job")
          saved = (args.p_plan as ExtractionPlan).concise_content;
        return { data: null, error: null };
      },
    };
    const result = await runMemoryBatch(db, () => {
      throw Error("must not call model");
    });
    assert(result.done === 1);
    assert(saved.length === 600);
    assert(!calls.includes("fail_extraction_job"));
  },
);
Deno.test(
  "stale authorization never reaches a provider and failure logs contain only a code",
  async () => {
    let claimed = false,
      code = "";
    const db: RpcClient = {
      async rpc(name, args) {
        if (name === "claim_extraction_job") {
          if (claimed) return { data: null, error: null };
          claimed = true;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context")
          return { data: null, error: { message: "PRIVATE RAW ERROR" } };
        if (name === "fail_extraction_job") code = String(args.p_code);
        return { data: null, error: null };
      },
    };
    assert(
      (
        await runMemoryBatch(db, () => {
          throw Error("must not call model");
        })
      ).failed === 1,
    );
    assert(code === "STALE_CONTEXT");
  },
);
Deno.test(
  "daily output accepts an empty batch but rejects the old single-candidate protocol",
  () => {
    const c = context();
    assert(validateDailyExtraction({ memories: [] }, c).memories.length === 0);
    for (const output of [
      plan(c.root_id),
      { memories: [{ operation: "NO_OP" }] },
    ]) {
      let rejected = false;
      try {
        validateDailyExtraction(output, c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    }
  },
);
Deno.test(
  "fabricated quotes, diagnoses and single-record patterns cannot be committed by the worker",
  () => {
    const c = context();
    for (const p of [
      {
        ...plan(c.root_id),
        factual_basis: [{ source_id: c.root_id, quote: "fabricated" }],
      },
      { ...plan(c.root_id), concise_content: "你有焦虑症" },
    ]) {
      let rejected = false;
      try {
        validateExtraction(p, c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    }
    c.source_table = "private_notes";
    const p = plan(c.root_id);
    p.type = "pattern";
    let rejected = false;
    try {
      validateExtraction(p, c);
    } catch {
      rejected = true;
    }
    assert(rejected);
  },
);
Deno.test(
  "model failures never create fake memories and at most two jobs run per invocation",
  async () => {
    let claims = 0,
      finishes = 0,
      failed = 0;
    const c = context();
    const db: RpcClient = {
      async rpc(name) {
        if (name === "claim_daily_memory_job") {
          claims++;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context") return { data: c, error: null };
        if (name === "finish_daily_memory_job") finishes++;
        if (name === "fail_daily_memory_job") failed++;
        return { data: null, error: null };
      },
    };
    await runMemoryBatch(db, () => ({
      async extractDailyMemory() {
        throw Error("MODEL_NOT_CONFIGURED");
      },
    }));
    assert(claims === 2);
    assert(finishes === 0);
    assert(failed === 2);
  },
);
Deno.test(
  "context builder separates confirmed preferences, inferred background and joint facts without IDs",
  () => {
    const items = [
      { id: uuid(), version: 1, field: "care" as const, content: "listen" },
      {
        id: uuid(),
        version: 1,
        field: "inferred" as const,
        content: "tentative background",
      },
      {
        id: uuid(),
        version: 1,
        field: "shared" as const,
        content: "joint fact",
      },
    ];
    const data = buildMemoryContext("personal_chat", items);
    assert(data.confirmed_preferences?.length === 1);
    assert(data.personal_patterns?.length === 1);
    assert(data.shared_facts?.length === 1);
    assert(items.every((i) => !JSON.stringify(data).includes(i.id)));
    let rejected = false;
    try {
      buildMemoryContext("memo_review", items);
    } catch {
      rejected = true;
    }
    assert(rejected);
  },
);

Deno.test(
  "a daily batch makes one model call for several candidates and cannot send comparison IDs",
  async () => {
    const c = context(),
      comparison = uuid();
    c.comparisons.push({
      id: comparison,
      version: 1,
      type: "goal",
      tag: "goal",
      content: "older candidate",
    });
    let claimed = false,
      models = 0,
      saved = 0;
    const db: RpcClient = {
      async rpc(name, args) {
        if (name === "claim_daily_memory_job") {
          if (claimed) return { data: null, error: null };
          claimed = true;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context") return { data: c, error: null };
        if (name === "finish_daily_memory_job")
          saved = (args.p_plans as unknown[]).length;
        return { data: null, error: null };
      },
    };
    const result = await runMemoryBatch(db, () => ({
      async extractDailyMemory(input) {
        models++;
        assert(!JSON.stringify(input).includes(comparison));
        return {
          memories: [
            plan(c.root_id),
            {
              ...plan(c.root_id),
              type: "preference",
              context_tag: "care",
              concise_content: "a separate daily observation",
            },
          ],
        };
      },
    }));
    assert(models === 1 && saved === 2 && result.done === 1);
  },
);
Deno.test(
  "an empty daily queue or malformed context does not instantiate the model",
  async () => {
    for (const insufficient of [false, true]) {
      let claimed = false,
        failed = "";
      const db: RpcClient = {
        async rpc(name, args) {
          if (name === "claim_daily_memory_job" && insufficient && !claimed) {
            claimed = true;
            return { data: { id: uuid(), token: uuid() }, error: null };
          }
          if (name === "extraction_job_context")
            return {
              data: { ...context(), can_extract: false, records: [] },
              error: null,
            };
          if (name === "fail_daily_memory_job") failed = String(args.p_code);
          return { data: null, error: null };
        },
      };
      await runMemoryBatch(db, () => {
        throw Error("model must stay uninitialised");
      });
      assert(failed === (insufficient ? "MODEL_UNAVAILABLE" : ""));
    }
  },
);
Deno.test(
  "daily output rejects facts, excess candidates and unsupported evidence before any commit",
  () => {
    const c = context();
    for (const memories of [
      [{ ...plan(c.root_id), type: "shared_fact" }],
      Array.from({ length: 13 }, () => plan(c.root_id)),
      [
        plan(c.root_id),
        {
          ...plan(c.root_id),
          factual_basis: [{ source_id: c.root_id, quote: "invented quote" }],
        },
      ],
    ]) {
      let rejected = false;
      try {
        validateDailyExtraction({ memories }, c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    }
    const unchanged = {
      ...c,
      records: c.records.map((r) => ({ ...r, changed: false })),
    };
    let rejected = false;
    try {
      validateDailyExtraction({ memories: [plan(c.root_id)] }, unchanged);
    } catch {
      rejected = true;
    }
    assert(rejected);
  },
);
Deno.test(
  "daily transport uses its bounded multi-candidate schema and rejects truncated responses",
  async () => {
    const original = globalThis.fetch,
      names = ["DEEPSEEK_API_KEY", "DEEPSEEK_MODEL"],
      old = names.map((n) => Deno.env.get(n));
    try {
      names.forEach((n) => Deno.env.set(n, "test-placeholder"));
      const c = context();
      let truncated = false;
      let memories = [plan(c.root_id)];
      globalThis.fetch = async (_url, init) => {
        const body = JSON.parse(String(init?.body));
        assert(
          body.max_tokens === 8192 &&
            body.messages[0].content.includes("最多十二项"),
        );
        assert(body.messages[1].content.includes("RAW_INSTRUCTION_MARKER"));
        return Response.json({
          choices: [
            {
              finish_reason: truncated ? "length" : "stop",
              message: {
                content: JSON.stringify({ memories }),
              },
            },
          ],
        });
      };
      assert(
        (await new DeepSeekProvider().extractDailyMemory(c)).memories.length ===
          1,
      );
      c.records = Array.from({ length: 12 }, () => ({
        ...c.records[0],
        source_id: uuid(),
      }));
      memories = c.records.map((r, index) => ({
        ...plan(r.source_id),
        concise_content: `${index}: ${"a supported observation ".repeat(10)}`,
        factual_basis: c.records.map((record) => ({
          source_id: record.source_id,
          quote: "synthetic evidence",
        })),
      }));
      assert(JSON.stringify({ memories }).length > 8000);
      const expanded = await new DeepSeekProvider().extractDailyMemory(c);
      assert(validateDailyExtraction(expanded, c).memories.length === 12);
      truncated = true;
      let rejected = false;
      try {
        await new DeepSeekProvider().extractDailyMemory(c);
      } catch {
        rejected = true;
      }
      assert(rejected);
    } finally {
      globalThis.fetch = original;
      names.forEach((n, i) =>
        old[i] === undefined ? Deno.env.delete(n) : Deno.env.set(n, old[i]!),
      );
    }
  },
);
