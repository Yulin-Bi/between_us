import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { dayKey, monthShift } from "./dates";
import type { InsightScope } from "../insights/service";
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
    queryFn: async ({ pageParam }) => {
      const { data, error } = await requireClient()
        .from("personal_reviews")
        .select(
          "id,scope,title,summary,advice,source_count,period_start,period_end,created_at",
        )
        .eq("scope", scope)
        .order("created_at", { ascending: false })
        .order("id", { ascending: false })
        .range(pageParam, pageParam + 19);
      if (error) throw Error("回顾暂时无法读取，请稍后重试。");
      return z.array(reviewSchema).parse(data);
    },
    getNextPageParam: (last, pages) =>
      last.length === 20 ? pages.length * 20 : undefined,
    staleTime: 5 * 60_000,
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
const legacySchema = z.object({
  id: z.string(),
  scope: z.enum(["memo", "emotion"]),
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

export async function toggleCalendarTodo(
  todoId: string,
  nextDone: boolean,
  ownerId: string,
) {
  const { error } = await requireClient()
    .from("personal_items")
    .update({
      completed_at: nextDone ? new Date().toISOString() : null,
      updated_at: new Date().toISOString(),
    })
    .eq("id", todoId)
    .eq("owner_id", ownerId);
  if (error) throw Error("待办状态更新失败，请重试。");
}
export function useLifeCalendar(month: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["life-calendar", user, month],
    queryFn: async () => {
      const first = month + "-01",
        next = monthShift(month, 1) + "-01";
      const start = new Date(first + "T00:00:00+08:00").toISOString(),
        end = new Date(next + "T00:00:00+08:00").toISOString();
      let memos: z.infer<typeof memoSchema>[],
        notes: z.infer<typeof noteSchema>[],
        reviews: Review[] = [],
        legacy: z.infer<typeof legacySchema>[] = [];
      {
        const db = requireClient();
        // Month queries paginate; calendar markers never silently drop after PostgREST's row limit.
        const collect = async <T>(
          fetchPage: (offset: number) => PromiseLike<{
            data: unknown;
            error: unknown;
          }>,
          schema: z.ZodType<T>,
        ) => {
          const all: T[] = [];
          for (let offset = 0; ; offset += 500) {
            const { data, error } = await fetchPage(offset);
            if (error) throw Error("日历读取失败，请重试。");
            const page = z.array(schema).parse(data);
            all.push(...page);
            if (page.length < 500) return all;
          }
        };
        [memos, notes, reviews, legacy] = await Promise.all([
          collect(
            (offset) =>
              db
                .from("personal_items")
                .select("id,kind,content,due_at,completed_at,created_at")
                .eq("owner_id", user!)
                .or(
                  `and(due_at.gte.${first},due_at.lt.${next}),and(due_at.is.null,created_at.gte.${start},created_at.lt.${end})`,
                )
                .order("id")
                .range(offset, offset + 499),
            memoSchema,
          ),
          collect(
            (offset) =>
              db
                .from("private_notes")
                .select("id,content,created_at")
                .eq("owner_id", user!)
                .gte("created_at", start)
                .lt("created_at", end)
                .order("id")
                .range(offset, offset + 499),
            noteSchema,
          ),
          collect(
            (offset) =>
              db
                .from("personal_reviews")
                .select(
                  "id,scope,title,summary,advice,source_count,period_start,period_end,created_at",
                )
                .eq("owner_id", user!)
                .gte("created_at", start)
                .lt("created_at", end)
                .order("id")
                .range(offset, offset + 499),
            reviewSchema,
          ),
          collect(
            (offset) =>
              db
                .from("private_insights")
                .select("id,scope,content,created_at")
                .eq("owner_id", user!)
                .gte("created_at", start)
                .lt("created_at", end)
                .order("id")
                .range(offset, offset + 499),
            legacySchema,
          ),
        ]);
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
        ...reviews.map((r) => ({
          id: r.id,
          day: dayKey(r.created_at),
          kind: (r.scope + "-review") as "memo-review" | "emotion-review",
          title: r.title,
          detail: r.advice,
          href: "/settings/reviews/" + r.scope + "?review=" + r.id,
        })),
        ...legacy.map((r) => ({
          id: "legacy-" + r.id,
          day: dayKey(r.created_at),
          kind: (r.scope + "-review") as "memo-review" | "emotion-review",
          title: "此前的私人整理",
          detail: r.content,
        })),
      ];
      return events
        .filter((e) => e.day.startsWith(month))
        .sort((a, b) => a.id.localeCompare(b.id));
    },
    staleTime: 5 * 60_000,
  });
}
