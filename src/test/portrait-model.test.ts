import { expect, it } from "vitest";
import {
  groupPortraits,
  portraitUpdatedDate,
} from "../features/memory/portrait-model";
import type { MemoryItem } from "../lib/memory/types";

function memory(id: string, tag: string, date: string): MemoryItem {
  return {
    id,
    context_tag: tag,
    updated_at: date,
    type: "preference",
    content: id,
    source_kind: "inferred",
    version: 1,
    relationship_id: null,
    confirmation_state: "candidate",
    lifecycle_state: "active",
    source_refs: [],
  };
}
it("portrait topics keep independent observations, order by update and exclude manual facts", () => {
  const older = memory("older", "tone", "2026-10-20T00:00:00Z");
  const newer = memory("newer", "communication", "2026-10-21T00:00:00Z");
  const care = memory("care", "care", "2026-10-22T00:00:00Z");
  const manual = {
    ...memory("manual", "care", "2026-10-23T00:00:00Z"),
    source_kind: "user_confirmed" as const,
  };
  const input = [older, care, newer, manual];
  const groups = groupPortraits(input);
  expect(groups.map((g) => g.label)).toEqual(["关心与支持", "沟通与相处"]);
  expect(groups[1].items.map((m) => m.id)).toEqual(["newer", "older"]);
  expect(input.map((m) => m.id)).toEqual(["older", "care", "newer", "manual"]);
});
it("older payloads without tags remain readable and updated dates use Beijing time", () => {
  const item = {
    ...memory("legacy", "", "2026-10-30T16:10:00Z"),
    type: "goal" as const,
  };
  expect(groupPortraits([item])[0].label).toBe("近期关注");
  expect(portraitUpdatedDate(item.updated_at)).toBe("2026/10/31");
  expect(portraitUpdatedDate("invalid")).toBe("日期待更新");
});
