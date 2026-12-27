import { describe, expect, it } from "vitest";
import {
  beijingDateKey,
  beijingDayRangeUtc,
  beijingMonthRangeUtc,
  friendlyDateLabel,
  groupByDate,
} from "../lib/date-groups";
import { hasVisibleThought } from "../features/assistant/chat/insight-panel";

describe("date-groups", () => {
  it("groups records by Beijing calendar date with friendly labels", () => {
    const now = Date.parse("2026-12-10T14:00:00Z"); // 2026-12-10 22:00 CST
    expect(beijingDateKey("2026-12-10T16:30:00Z")).toBe("2026-12-11");
    expect(friendlyDateLabel("2026-12-10", now)).toBe("今天");
    expect(friendlyDateLabel("2026-12-09", now)).toBe("昨天");
    expect(friendlyDateLabel("2026-12-01", now)).toBe("12月1日");
    expect(friendlyDateLabel("2025-11-20", now)).toBe("2025年11月20日");

    const groups = groupByDate([
      { id: "1", created_at: "2026-12-10T10:00:00Z" },
      { id: "2", created_at: "2026-12-10T02:00:00Z" },
      { id: "3", created_at: "2026-12-09T12:00:00Z" },
    ]);
    expect(groups.map((g) => [g.key, g.items.length])).toEqual([
      ["2026-12-10", 2],
      ["2026-12-09", 1],
    ]);
  });

  it("computes exact Beijing UTC ranges for day and month filters", () => {
    expect(beijingDayRangeUtc("2026-12-10")).toEqual({
      start: "2026-12-09T16:00:00.000Z",
      end: "2026-12-10T16:00:00.000Z",
    });
    expect(beijingMonthRangeUtc("2026-12")).toEqual({
      start: "2026-11-30T16:00:00.000Z",
      end: "2026-12-31T16:00:00.000Z",
    });
  });
});

describe("assistant thought visibility", () => {
  it("hides memory badge unless recall_my_memories was actively invoked", () => {
    expect(
      hasVisibleThought({
        recalledMemories: [
          {
            id: "m1",
            domain: "personal_inferred",
            content: "喜欢安静散步",
            score: 0.4,
            type: "semantic",
            source: "supabase_ledger",
          },
        ],
        toolCalls: [],
        draftActions: [],
      }),
    ).toBe(false);

    expect(
      hasVisibleThought({
        recalledMemories: [
          {
            id: "m1",
            domain: "personal_inferred",
            content: "喜欢安静散步",
            score: 0.82,
            type: "semantic",
            source: "supabase_ledger",
          },
        ],
        toolCalls: [{ tool: "recall_my_memories", count: 1 }],
        draftActions: [],
      }),
    ).toBe(true);

    expect(
      hasVisibleThought({
        recalledMemories: [],
        toolCalls: [{ tool: "read_my_memos", count: 3 }],
        draftActions: [],
      }),
    ).toBe(true);
  });
});
