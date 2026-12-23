import type { MemoryItem } from "../../lib/memory/types";

const topics = [
  { key: "chat", label: "聊天记忆", tags: ["chat"] },
  { key: "care", label: "关心与支持", tags: ["care"] },
  {
    key: "communication",
    label: "沟通与相处",
    tags: ["communication", "tone", "avoid"],
  },
  { key: "goal", label: "近期关注", tags: ["goal"] },
  { key: "emotion", label: "情绪与习惯", tags: ["emotion_pattern"] },
  { key: "life", label: "生活中的发现", tags: ["event"] },
];
export function groupPortraits(memories: MemoryItem[]) {
  const groups = topics.map((topic) => ({
    ...topic,
    items: [] as MemoryItem[],
  }));
  for (const memory of memories) {
    if (memory.source_kind !== "inferred") continue;
    const key =
      groups.find((topic) => topic.tags.includes(memory.context_tag ?? ""))
        ?.key ??
      (memory.type === "goal"
        ? "goal"
        : memory.type === "pattern"
          ? "emotion"
          : "life");
    groups.find((topic) => topic.key === key)!.items.push(memory);
  }
  return groups
    .filter((topic) => topic.items.length)
    .map((topic) => ({
      ...topic,
      items: topic.items.sort((a, b) => {
        const first = Date.parse(a.updated_at),
          second = Date.parse(b.updated_at);
        return (
          (Number.isFinite(second) ? second : 0) -
          (Number.isFinite(first) ? first : 0)
        );
      }),
    }));
}
export function portraitUpdatedDate(value: string) {
  const date = new Date(value);
  return Number.isFinite(date.getTime())
    ? date.toLocaleDateString("zh-CN", { timeZone: "Asia/Shanghai" })
    : "日期待更新";
}
