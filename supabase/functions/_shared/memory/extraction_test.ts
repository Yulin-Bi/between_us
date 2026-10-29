import { DeepSeekProvider } from "../llm.ts";
import {
  extractionContextSchema,
  validateExtraction,
  type ExtractionPlan,
} from "./extraction-contract.ts";
import { runMemoryBatch } from "./extraction-worker.ts";
import { buildMemoryContext } from "./context-builder.ts";
import type { RpcClient } from "./types.ts";
function assert(value: unknown, message = "assertion failed"): asserts value {
  if (!value) throw Error(message);
}
const uuid = () => crypto.randomUUID();
function context(scope = "personal", kind = "extract") {
  const id = uuid();
  return extractionContextSchema.parse({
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
              message: { content: JSON.stringify(plan(c.root_id)) },
            },
          ],
        });
      };
      assert((await new DeepSeekProvider().extractMemory(c)).type === "goal");
      globalThis.fetch = async () =>
        Response.json({
          choices: [
            {
              finish_reason: "stop",
              message: {
                content: JSON.stringify({
                  ...plan(c.root_id),
                  private_reason: "extra",
                }),
              },
            },
          ],
        });
      let rejected = false;
      try {
        await new DeepSeekProvider().extractMemory(c);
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
  "insufficient metadata evidence completes without reading bodies or calling a provider",
  async () => {
    const c = { ...context(), can_extract: false, records: [] };
    let claimed = false,
      operation = "";
    const db: RpcClient = {
      async rpc(name, args) {
        if (name === "claim_extraction_job") {
          if (claimed) return { data: null, error: null };
          claimed = true;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context") return { data: c, error: null };
        if (name === "finish_extraction_job")
          operation = (args.p_plan as ExtractionPlan).operation;
        return { data: null, error: null };
      },
    };
    assert(
      (
        await runMemoryBatch(db, () => {
          throw Error("must not call provider");
        })
      ).done === 1,
    );
    assert(operation === "NO_OP");
    assert(
      !extractionContextSchema.safeParse({ ...c, can_extract: true }).success,
    );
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
        if (name === "claim_extraction_job") {
          claims++;
          return { data: { id: uuid(), token: uuid() }, error: null };
        }
        if (name === "extraction_job_context") return { data: c, error: null };
        if (name === "finish_extraction_job") finishes++;
        if (name === "fail_extraction_job") failed++;
        return { data: null, error: null };
      },
    };
    await runMemoryBatch(db, () => ({
      async extractMemory() {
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
