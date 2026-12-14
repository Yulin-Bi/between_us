import { useEffect, useRef } from "react";
import { onRealtimeJoin, useRealtimeActive } from "../../lib/realtime-active";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { supabase } from "../../lib/client";
import { invoke, requireClient } from "../../lib/api";
import {
  beijingDateKey,
  beijingDayRangeUtc,
  beijingMonthRangeUtc,
} from "../../lib/date-groups";
export const wishSchema = z.object({
  id: z.string(),
  relationship_id: z.string(),
  sender_id: z.string(),
  recipient_id: z.string(),
  revision: z.number().int().positive(),
  public_content: z.string().min(1).max(600),
  updated_at: z.string().optional(),
  adjustment_round: z.string().nullable().optional(),
  status: z.enum(["sent", "accepted", "revise", "declined", "withdrawn"]),
  kind: z.enum(["invitation", "message"]).default("invitation"),
  created_at: z.string(),
});
export type Wish = z.infer<typeof wishSchema>;
/** 关系成员的显示名（profiles.display_name），用于卡片落款等展示层。 */
export function useMemberNames(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["member-names", user, id],
    enabled: !!user,
    staleTime: 10 * 60_000,
    queryFn: async (): Promise<Record<string, string>> => {
      const db = requireClient();
      const { data: members, error: memberError } = await db
        .from("relationship_members")
        .select("user_id")
        .eq("relationship_id", id);
      if (memberError || !members) throw Error("成员读取失败");
      const ids = members.map((m) => m.user_id);
      if (!ids.length) return {};
      const { data: profiles, error: profileError } = await db
        .from("profiles")
        .select("id,display_name")
        .in("id", ids);
      if (profileError) throw Error("资料读取失败");
      const map: Record<string, string> = {};
      for (const p of profiles ?? [])
        if (p.display_name) map[p.id] = p.display_name;
      return map;
    },
  });
}
export const wishContent = z.string().trim().min(1).max(600);
export type CardFilter = "received" | "sent" | "all";
type CardCursor = { created_at: string; id: string } | undefined;
const CARD_PAGE_SIZE = 15;
export function useCardActiveDays(
  id: string,
  filter: CardFilter,
  month: string,
  enabled: boolean,
) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["cards-days", user, id, filter, month],
    enabled: !!user && enabled && !!month,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { start, end } = beijingMonthRangeUtc(month);
      let req = requireClient()
        .from("relationship_wish_cards")
        .select("created_at")
        .eq("relationship_id", id)
        .gte("created_at", start)
        .lt("created_at", end);
      if (filter === "sent") req = req.eq("sender_id", user!);
      else if (filter === "received") req = req.eq("recipient_id", user!);
      const { data, error } = await req;
      if (error) throw Error("心意卡日期读取失败，请重试。");
      return new Set((data ?? []).map((r) => beijingDateKey(r.created_at)));
    },
  });
}

export function useCards(
  id: string,
  filter: CardFilter = "all",
  selectedDate?: string,
) {
  const { user } = useApp();
  const client = useQueryClient();
  const baseKey = ["cards", user, id];
  const active = useRealtimeActive();
  const paused = useRef(false);
  const queryKey = ["cards", user, id, filter, selectedDate ?? ""];
  const query = useInfiniteQuery({
    queryKey,
    enabled: !!user,
    initialPageParam: undefined as CardCursor,
    queryFn: async ({ pageParam }) => {
      let req = requireClient()
        .from("relationship_wish_cards")
        .select(
          "id,relationship_id,sender_id,recipient_id,public_content,revision,status,kind,created_at,updated_at,adjustment_round",
        )
        .eq("relationship_id", id)
        .order("created_at", { ascending: false })
        .order("id", { ascending: false })
        .limit(CARD_PAGE_SIZE + 1);
      if (filter === "sent") req = req.eq("sender_id", user!);
      else if (filter === "received") req = req.eq("recipient_id", user!);
      if (selectedDate) {
        const { start, end } = beijingDayRangeUtc(selectedDate);
        req = req.gte("created_at", start).lt("created_at", end);
      }
      if (pageParam) {
        req = req.or(
          `created_at.lt.${pageParam.created_at},and(created_at.eq.${pageParam.created_at},id.lt.${pageParam.id})`,
        );
      }
      const { data, error } = await req;
      if (error) throw Error("意愿卡读取失败");
      const rows = z.array(wishSchema).parse(data);
      const items = rows.slice(0, CARD_PAGE_SIZE);
      const last = items[items.length - 1];
      return {
        items,
        next:
          rows.length > CARD_PAGE_SIZE && last
            ? { created_at: last.created_at, id: last.id }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
  const waitingQuery = useQuery({
    queryKey: ["cards-waiting", user, id],
    enabled: !!user,
    queryFn: async () => {
      const { count, error } = await requireClient()
        .from("relationship_wish_cards")
        .select("id", { count: "exact", head: true })
        .eq("relationship_id", id)
        .eq("recipient_id", user!)
        .eq("status", "sent")
        .neq("kind", "message");
      if (error) throw Error("待回应邀请数量读取失败。");
      return count ?? 0;
    },
  });
  useEffect(() => {
    if (!supabase || !user) return;
    if (!active) {
      paused.current = true;
      return;
    }
    const resumed = paused.current;
    paused.current = false;
    let disposed = false;
    const refresh = () => {
      if (disposed) return;
      for (const key of ["cards", "cards-days", "cards-waiting", "agreements-page"]) {
        void client.invalidateQueries({ queryKey: [key, user, id] });
      }
      for (const key of ["space-summary", "shared-memory", "shared-memory-overview"]) {
        void client.invalidateQueries({ queryKey: [key, user] });
      }
      void client.invalidateQueries({ queryKey: ["light-agreements"] });
    };
    const onJoin = onRealtimeJoin(resumed, refresh);
    const channel = supabase
      .channel("wish-" + id)
      .on(
        "postgres_changes",
        {
          event: "*",
          schema: "public",
          table: "relationship_wish_cards",
          filter: `relationship_id=eq.${id}`,
        },
        refresh,
      )
      .subscribe(onJoin.status);
    return () => {
      disposed = true;
      onJoin.dispose();
      void supabase?.removeChannel(channel);
    };
  }, [active, id, user, client]);
  return {
    cards: query.data?.pages.flatMap((page) => page.items) ?? [],
    waitingCount: waitingQuery.data,
    waitingError: waitingQuery.error,
    retryWaitingCount: waitingQuery.refetch,
    loading: query.isLoading,
    error: query.error,
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: query.fetchNextPage,
    refresh: query.refetch,
    user: user ?? "",
    send: async (
      content: string,
      requestId: string,
      confirm: boolean,
      kind: "invitation" | "message" = "invitation",
      source?: { sourceMessageId: string; draftIndex: number },
    ) => {
      if (!confirm) throw Error("请先确认共享内容");
      const text = wishContent.parse(content);
      await invoke(
        "wish-cards",
        {
          action: "send",
          relationshipId: id,
          requestId,
          content: text,
          confirm: true,
          kind,
          ...source,
        },
        user,
      );
      void client.invalidateQueries({ queryKey: baseKey });
      void client.invalidateQueries({ queryKey: ["cards-days", user, id] });
      void client.invalidateQueries({ queryKey: ["cards-waiting", user, id] });
      void client.invalidateQueries({ queryKey: ["wish-replies"] });
      void client.invalidateQueries({ queryKey: ["agreements-page"] });
      void client.invalidateQueries({ queryKey: ["space-summary"] });
      void client.invalidateQueries({ queryKey: ["shared-memory"] });
      void client.invalidateQueries({ queryKey: ["shared-memory-overview"] });
    },
    action: async (
      cardId: string,
      expectedRevision: number,
      action: "reply" | "withdraw" | "respond" | "repropose" | "delete",
      decision?: string,
      content?: string,
    ) => {
      type CardPage = { items: Wish[]; next: CardCursor };
      const prevCards = client.getQueriesData<InfiniteData<CardPage>>({
        queryKey: baseKey,
      });
      const prevWaiting = client.getQueryData<number>([
        "cards-waiting",
        user,
        id,
      ]);

      // 0ms 乐观更新本地心意卡状态（接受/调整/拒绝/撤回/删除），避免等待 7 次串行刷新卡顿
      if (
        action === "delete" ||
        action === "withdraw" ||
        (action === "reply" &&
          (decision === "accepted" ||
            decision === "revise" ||
            decision === "declined"))
      ) {
        client.setQueriesData<InfiniteData<CardPage>>(
          { queryKey: baseKey },
          (old) =>
            old
              ? {
                  ...old,
                  pages: old.pages.map((p) => ({
                    ...p,
                    items:
                      action === "delete"
                        ? p.items.filter((c) => c.id !== cardId)
                        : p.items.map((c) =>
                            c.id === cardId
                              ? {
                                  ...c,
                                  status:
                                    action === "withdraw"
                                      ? "withdrawn"
                                      : (decision as Wish["status"]),
                                }
                              : c,
                          ),
                  })),
                }
              : old,
        );
        if (action === "reply" && typeof prevWaiting === "number") {
          client.setQueryData(
            ["cards-waiting", user, id],
            Math.max(0, prevWaiting - 1),
          );
        }
      }

      try {
        await invoke(
          "wish-cards",
          {
            action,
            cardId,
            expectedRevision,
            ...(decision ? { decision } : {}),
            ...(content
              ? action === "reply"
                ? { note: content }
                : { content }
              : {}),
          },
          user,
        );
      } catch (err) {
        for (const [k, data] of prevCards) client.setQueryData(k, data);
        if (prevWaiting !== undefined) {
          client.setQueryData(["cards-waiting", user, id], prevWaiting);
        }
        void client.invalidateQueries({ queryKey: baseKey });
        void client.invalidateQueries({
          queryKey: ["cards-waiting", user, id],
        });
        throw err;
      }
      void client.invalidateQueries({ queryKey: baseKey });
      void client.invalidateQueries({ queryKey: ["cards-days", user, id] });
      void client.invalidateQueries({ queryKey: ["cards-waiting", user, id] });
      void client.invalidateQueries({ queryKey: ["agreements-page"] });
      void client.invalidateQueries({ queryKey: ["light-agreements"] });
      void client.invalidateQueries({ queryKey: ["space-summary"] });
      void client.invalidateQueries({ queryKey: ["wish-replies"] });
      void client.invalidateQueries({ queryKey: ["shared-memory"] });
      void client.invalidateQueries({ queryKey: ["shared-memory-overview"] });
    },
  };
}
const replySchema = z.array(
  z.object({
    id: z.string(),
    card_id: z.string(),
    author_id: z.string(),
    content: z.string().min(1).max(600),
    created_at: z.string(),
  }),
);
export type WishReply = z.infer<typeof replySchema>;
/** 邀请只读本轮接收人的最新建议，心里话保留原有回复顺序。 */
export function useWishReplies(
  cardId: string,
  adjustment?: {
    recipientId: string;
    round?: string | null;
    updatedAt?: string;
  },
) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["wish-replies", user, cardId, adjustment],
    enabled: !!user && !!cardId,
    queryFn: async () => {
      let request = requireClient()
        .from("wish_card_replies")
        .select("id,card_id,author_id,content,created_at")
        .eq("card_id", cardId);
      if (adjustment) {
        request = request.eq("author_id", adjustment.recipientId);
        // Before migration 099 the status write and note shared one transaction timestamp.
        if (adjustment.round)
          request = request.eq("adjustment_round", adjustment.round);
        else if (adjustment.updatedAt)
          request = request.eq("created_at", adjustment.updatedAt);
        else return [];
      }
      const { data, error } = await request
        .order("created_at", { ascending: !adjustment })
        .order("id", { ascending: !adjustment })
        .limit(adjustment ? 1 : 50);
      if (error) throw Error("回复读取失败");
      return replySchema.parse(data);
    },
  });
}
