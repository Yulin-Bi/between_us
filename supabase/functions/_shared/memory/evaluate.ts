import { buildPreferences } from "./context-builder.ts";
import type { ConfirmedMemory, MemoryScene } from "./types.ts";

// Synthetic, deterministic input-contract benchmark. It does not call a model or
// claim to measure generated answer quality. Optional real-model comparisons can
// use the emitted paired prompts with a separately authorized test account.
const fields = ["care", "conflict", "tone", "avoid", "focus"] as const;
const items: ConfirmedMemory[] = fields.map((field, index) => ({
  id: `10000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
  version: 1,
  field,
  content: {
    care: "先倾听",
    conflict: "暂停后再聊",
    tone: "简短温和",
    avoid: "避免说教",
    focus: "规律休息",
  }[field],
}));
const fixtures: { scene: MemoryScene; relevant: string[]; task: string }[] = [
  {
    scene: "memo_review",
    relevant: ["focus", "tone", "avoid"],
    task: "回顾完整生活周期，给一条建议",
  },
  {
    scene: "emotion_review",
    relevant: ["care", "tone", "avoid"],
    task: "回顾完整情绪周期，给一条建议",
  },
  {
    scene: "personal_chat",
    relevant: ["care", "conflict", "tone", "avoid", "focus"],
    task: "根据我的偏好，帮我想想如何更舒服地沟通和休息",
  },
  // Narrow questions document current static routing's irrelevance overhead.
  {
    scene: "personal_chat",
    relevant: ["tone"],
    task: "请简短解释如何使用待办",
  },
];
const paired = fixtures.map(({ scene, relevant, task }) => {
  const allowed =
    scene === "personal_chat"
      ? items
      : items.filter((x) =>
          (scene === "memo_review"
            ? ["focus", "tone", "avoid"]
            : ["care", "tone", "avoid"]
          ).includes(x.field),
        );
  const before = performance.now();
  let selected: ReturnType<typeof buildPreferences> = [];
  for (let n = 0; n < 1000; n++) selected = buildPreferences(scene, allowed);
  const averageMs = (performance.now() - before) / 1000;
  const useful = selected.filter((x) => relevant.includes(x.field)).length;
  const base = {
    scene,
    task,
    current_records: [{ content: "虚构周期记录，非真实用户数据" }],
  };
  const withMemory = { ...base, confirmed_preferences: selected };
  return {
    scene,
    task,
    without_memory: base,
    with_memory: withMemory,
    relevant_recall: {
      without_memory: 0,
      with_memory: useful / relevant.length,
    },
    irrelevant_fraction: (selected.length - useful) / selected.length,
    additional_json_characters:
      JSON.stringify(withMemory).length - JSON.stringify(base).length,
    assembly_average_ms: Number(averageMs.toFixed(4)),
    internal_reference_leaks: items.filter((x) =>
      JSON.stringify(withMemory).includes(x.id),
    ).length,
  };
});
const report = {
  benchmark: "P2 synthetic input contract",
  model_calls: 0,
  measured: [
    "scene field routing",
    "relevant field coverage",
    "irrelevant input fraction",
    "additional JSON characters",
    "local assembly time",
    "internal reference leaks",
  ],
  not_measured: [
    "generated answer accuracy",
    "tone adherence",
    "model hallucinations",
    "real token usage or price",
    "end-to-end or first-body model latency",
  ],
  pairs: paired,
};
const target = Deno.args[0] ?? "docs/evaluations/P2_离线输入评测_2026-10-28.json";
await Deno.writeTextFile(target, JSON.stringify(report, null, 2) + "\n");
console.log(
  `Wrote ${paired.length} paired synthetic inputs to ${target}; no model calls.`,
);
