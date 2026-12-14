import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { forOwner } from "../../lib/session-boundary";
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

const calendarKind = z.enum(["memo", "todo", "emotion", "memo-review", "emotion-review"]);
const markers = z.array(z.object({
  day: z.iso.date(),
  total: z.number().int().positive(),
  kinds: z.array(calendarKind),
})).max(31);

export function useLifeCalendar(month: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["life-calendar", user, "month", month],
    enabled: !!user,
    // A return visit must recheck membership and review permission.
    gcTime: 0,
    staleTime: 0,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("life_calendar_month", { p_month: month + "-01" }).abortSignal(signal),
      );
      const result = markers.safeParse(data);
      if (error || !result.success || result.data.some(({ day }) => !day.startsWith(month + "-")))
        throw Error("日历读取失败，请重试。");
      return Object.fromEntries(result.data.map((marker) => [marker.day, marker]));
    },
  });
}

const calendarEvent = z.object({
  id: z.uuid(),
  kind: calendarKind,
  title: z.string(),
  detail: z.string().nullable(),
  completed_at: z.string().nullable(),
});
export type CalendarEvent = z.infer<typeof calendarEvent>;
type DayCursor = Pick<CalendarEvent, "id" | "kind"> | null;
export type CalendarPage = { items: CalendarEvent[]; next: DayCursor };
const dayPageSize = 20;
const dayRows = z.array(calendarEvent).max(dayPageSize + 1);

export function useLifeCalendarDay(day: string) {
  const { user } = useApp();
  return useInfiniteQuery({
    queryKey: ["life-calendar", user, "day", day],
    enabled: !!user,
    gcTime: 0,
    staleTime: 0,
    initialPageParam: null as DayCursor,
    queryFn: async ({ pageParam, signal }): Promise<CalendarPage> => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("life_calendar_day", {
          p_day: day,
          p_after: pageParam,
          p_limit: dayPageSize + 1,
        }).abortSignal(signal),
      );
      const result = dayRows.safeParse(data);
      if (error || !result.success) throw Error("当天记录读取失败，请重试。");
      const items = result.data.slice(0, dayPageSize);
      const last = items[items.length - 1];
      return {
        items,
        next: result.data.length > dayPageSize
          ? { kind: last.kind, id: last.id }
          : null,
      };
    },
    getNextPageParam: (page) => page.next,
  });
}
