import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { memoStorageKey } from "../memo/service";
import { dayKey } from "./dates";
import type { InsightScope } from "../insights/service";
import { promo, promoReviews } from "../demo/promo-data";
export const reviewSchema = z.object({
  id: z.uuid(),
  scope: z.enum(["memo", "emotion"]),
  title: z.string(),
  summary: z.string(),
  advice: z.string(),
  source_count: z.number(),
  period_start: z.string(),
  period_end: z.string(),
  created_at: z.string(),
});
export type Review = z.infer<typeof reviewSchema>;
export function useReviews(scope: InsightScope) {
  const { user } = useApp();
  return useInfiniteQuery({
    queryKey: ["personal-reviews", user, scope],
    initialPageParam: 0,
    queryFn: async () => {
      if (promo)
        return promoReviews.filter(
          (review) => review.scope === scope,
        ) as Review[];
      return [] as Review[];
    },
    getNextPageParam: (last, pages) =>
      last.length === 20 ? pages.length * 20 : undefined,
    refetchInterval: 30000,
  });
}
const memoSchema = z.object({
  id: z.string(),
  kind: z.enum(["memo", "todo"]),
  content: z.string(),
  due_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  created_at: z.string(),
});
const noteSchema = z.object({
  id: z.string(),
  content: z.string(),
  created_at: z.string(),
});
export type CalendarEvent = {
  id: string;
  rawId?: string;
  day: string;
  kind: "memo" | "todo" | "emotion" | "memo-review" | "emotion-review";
  title: string;
  detail?: string;
  done?: boolean;
  completed_at?: string | null;
  href?: string;
};

export function toggleCalendarTodo(rawId: string, nextDone: boolean) {
  try {
    const raw = JSON.parse(localStorage.getItem(memoStorageKey) ?? "[]");
    if (!Array.isArray(raw)) return;
    const now = new Date().toISOString();
    const updated = raw.map((item) =>
      item && typeof item === "object" && item.id === rawId
        ? { ...item, completed_at: nextDone ? now : null, updated_at: now }
        : item,
    );
    localStorage.setItem(memoStorageKey, JSON.stringify(updated));
  } catch {
    /* ignore storage failures in demo */
  }
}
export function useLifeCalendar(month: string) {
  const { user, data: app } = useApp();
  return useQuery({
    queryKey: ["life-calendar", user, month],
    queryFn: async () => {
      let memos: z.infer<typeof memoSchema>[],
        notes: z.infer<typeof noteSchema>[];
      {
        memos = z
          .array(memoSchema)
          .parse(JSON.parse(localStorage.getItem(memoStorageKey) ?? "[]"));
        notes = z.array(noteSchema).parse(app.notes);
      }
      const events: CalendarEvent[] = [
        ...memos.map((m) => ({
          id: "item-" + m.id,
          rawId: m.id,
          day: m.due_at ?? dayKey(m.created_at),
          kind: m.kind,
          title: m.content,
          done: !!m.completed_at,
          completed_at: m.completed_at,
        })),
        ...notes.map((n) => ({
          id: "note-" + n.id,
          day: dayKey(n.created_at),
          kind: "emotion" as const,
          title: n.content,
        })),
      ];
      return events
        .filter((e) => e.day.startsWith(month))
        .sort((a, b) => a.id.localeCompare(b.id));
    },
    refetchInterval: 30000,
  });
}
