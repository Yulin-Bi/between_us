export const preferenceFields = [
  {
    key: "care",
    title: "情绪低落时，你希望怎样被关心？",
    options: [
      "先陪着我，不急着给建议",
      "听我说完，再一起想办法",
      "给我一点独处的时间",
    ],
  },
  {
    key: "conflict",
    title: "发生分歧时，什么节奏更舒服？",
    options: [
      "先冷静一下，再回来聊",
      "尽量当面把话说清楚",
      "先写下来，整理好再交流",
    ],
  },
  {
    key: "tone",
    title: "你喜欢怎样的建议语气？",
    options: [
      "温柔一点，给我鼓励",
      "直接清楚，帮我理顺",
      "轻松自然，像朋友聊天",
    ],
  },
  {
    key: "avoid",
    title: "有什么提醒方式让你不舒服？",
    options: ["反复催促", "替我下结论", "拿我和别人比较"],
  },
  {
    key: "focus",
    title: "最近，有什么你想慢慢做好的事？",
    options: [
      "照顾好自己的状态",
      "留些时间给重要的人",
      "推进学习或工作中的目标",
    ],
  },
] as const;
export type PreferenceKey = (typeof preferenceFields)[number]["key"];
export type PreferenceAnswers = Partial<Record<PreferenceKey, string>>;
export type MemoryConflictKind =
  | "temporal_correction"
  | "factual_conflict"
  | "both_valid_different_scope"
  | "complementary";

export type MemoryTier = "core" | "episodic" | "semantic" | "procedural";
export type ImportanceCategory =
  | "identity"
  | "rule"
  | "preference"
  | "knowledge"
  | "relation"
  | "default"
  | "transient";

export type MemoryItem = {
  id: string;
  content: string;
  type: "preference" | "goal" | "episode" | "pattern" | "shared_fact";
  version: number;
  relationship_id: string | null;
  confirmation_state: "candidate" | "confirmed";
  lifecycle_state: string;
  updated_at: string;
  event_at?: string | null;
  valid_from?: string | null;
  supersedes_id?: string | null;
  memory_tier?: MemoryTier | null;
  importance_category?: ImportanceCategory | null;
  source_kind: "user_confirmed" | "inferred";
  factual_basis?: { source_id: string; quote: string }[];
  operation?: string;
  related_memory?: string | null;
  related_memory_version?: number | null;
  conflict_kind?: MemoryConflictKind | null;
  conflict_reason?: string | null;
  user_authored?: boolean;
  related_user_authored?: boolean | null;
  context_tag?: string | null;
  chat_space?: string | null;
  source_refs: { table: string; id: string; version: number }[];
};
export type PersonalMemory = {
  version: number;
  onboarding_status: "pending" | "completed" | "skipped" | "existing";
  analysis_enabled: boolean;
  paused: boolean;
  entries: {
    id: string;
    field: PreferenceKey;
    value: string;
    version: number;
    suppressed: boolean;
  }[];
  memories: MemoryItem[];
  pending_portrait_count?: number | null;
};
export interface MemoryProvider {
  saveAnswers(
    answers: PreferenceAnswers,
    version: number,
    complete?: boolean,
  ): Promise<PersonalMemory>;
  setAnalysis(enabled: boolean): Promise<PersonalMemory>;
  skipOnboarding(): Promise<void>;
  manage(
    id: string,
    action: "confirm" | "archive" | "forget" | "replace" | "restore",
  ): Promise<void>;
  restore(sourceTable: string, sourceId: string): Promise<void>;
}
