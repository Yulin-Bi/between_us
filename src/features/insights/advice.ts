import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { forOwner } from "../../lib/session-boundary";
import { requireClient } from "../../lib/api";
import { beijingDateKey, beijingDayRangeUtc, beijingMonthRangeUtc } from "../../lib/date-groups";
const settingsSchema = z.array(
  z.object({
    relationship_id: z.string(),
    enabled: z.boolean(),
    version: z.number().int(),
  }),
);
export type AdviceSetting = z.infer<typeof settingsSchema>[number];
export function useAdviceSettings() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["advice-settings", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationship_advice_settings")
        .select("relationship_id,enabled,version")
        .eq("owner_id", user!);
      if (error) throw Error("设置读取失败");
      return settingsSchema.parse(data);
    },
  });
}
export async function saveAdviceSettings(
  owner: string | null,
  changes: { relationship_id: string; enabled: boolean; expected_version: number }[],
) {
  if (!changes.length) return;
  const db = requireClient();
  const { error } = await forOwner(db, owner, db.rpc("apply_advice_settings", {
    p_owner: owner,
    p_changes: changes,
  }));
  if (error) throw error;
}
const adviceSchema = z.array(
  z.object({
    id: z.string(),
    relationship_id: z.string(),
    title: z.string().catch(""),
    advice: z.string(),
    is_read: z.boolean().catch(false),
    accepted: z.boolean().catch(false),
    applied_rule_ids: z.array(z.string()).catch([]),
    created_at: z.string(),
  }),
);
export type AdviceItem = z.infer<typeof adviceSchema>[number];
const PAGE_SIZE = 20;
type Cursor = Pick<AdviceItem, "created_at" | "id">;

export function useAdvice(view: "unread" | "accepted", enabled = true, date?: string) {
  const { user } = useApp();
  return useInfiniteQuery({
    queryKey: ["relationship-advice", user, view, date ?? ""],
    enabled: !!user && enabled,
    staleTime: 3 * 60_000,
    initialPageParam: null as Cursor | null,
    queryFn: async ({ pageParam }) => {
      let request = requireClient()
        .from("relationship_advice")
        .select(
          "id,relationship_id,title,advice,is_read,accepted,applied_rule_ids,created_at",
        )
        .eq("target_user_id", user!)
        .eq("accepted", view === "accepted")
        .order("created_at", { ascending: false })
        .order("id", { ascending: false })
        .limit(PAGE_SIZE + 1);
      if (view === "unread") request = request.eq("is_read", false);
      if (date) {
        const { start, end } = beijingDayRangeUtc(date);
        request = request.gte("created_at", start).lt("created_at", end);
      }
      if (pageParam) {
        const { created_at, id } = pageParam;
        request = request.or(
          `created_at.lt.${created_at},and(created_at.eq.${created_at},id.lt.${id})`,
        );
      }
      const { data, error } = await request;
      if (error) throw Error("建议读取失败");
      const rows = adviceSchema.parse(data);
      const items = rows.slice(0, PAGE_SIZE);
      const last = items[items.length - 1];
      return {
        items,
        next: rows.length > PAGE_SIZE
          ? { created_at: last.created_at, id: last.id }
          : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
}

export function useAdviceActiveDays(month: string, enabled: boolean) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["relationship-advice", user, "days", month],
    enabled: !!user && enabled,
    staleTime: 3 * 60_000,
    queryFn: async () => {
      const { start, end } = beijingMonthRangeUtc(month);
      const days = new Set<string>();
      // Only timestamps are needed for the calendar, independently of loaded cards.
      for (let offset = 0; ; offset += 500) {
        const { data, error } = await requireClient()
          .from("relationship_advice")
          .select("created_at")
          .eq("target_user_id", user!)
          .eq("accepted", true)
          .gte("created_at", start)
          .lt("created_at", end)
          .order("created_at")
          .order("id")
          .range(offset, offset + 499);
        if (error) throw Error("建议日期读取失败");
        for (const row of data) days.add(beijingDateKey(row.created_at));
        if (data.length < 500) return days;
      }
    },
  });
}
export async function markAdviceRead(owner: string | null, adviceId: string) {
  const db = requireClient();
  const { error } = await forOwner(db, owner, db.rpc("mark_advice_read", { advice_id: adviceId }));
  if (error) throw Error("标记已读失败，请重试。");
}
/** 用户点「加入建议」：标记 accepted，出现在空间建议 tab。 */
export async function acceptAdvice(owner: string | null, adviceId: string) {
  const db = requireClient();
  const { error } = await forOwner(db, owner, db.rpc("accept_advice", { advice_id: adviceId }));
  if (error) throw Error("收入建议失败，请重试。");
}
