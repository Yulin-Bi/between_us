import { useEffect } from "react";
import { useRealtimeActive } from "../../lib/realtime-active";
import { watchRealtimeQueries } from "../../lib/realtime-postgres";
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
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { useMemberProfiles } from "../spaces/service";
import { fetchCalendarActiveDays } from "../../lib/calendar";
import { beijingDayRangeUtc } from "../../lib/date-groups";
export const wishMoodSchema = z.enum(["平静", "肯定", "期待", "想念"]);
export type WishMood = z.infer<typeof wishMoodSchema>;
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
  mood: wishMoodSchema.nullable().optional(),
  created_at: z.string(),
});
export type Wish = z.infer<typeof wishSchema>;
/** 关系成员的显示名（profiles.display_name），用于卡片落款等展示层。 */
export function useMemberNames(id: string) {
  return useMemberProfiles(id, (members) => {
    const names: Record<string, string> = {};
    for (const p of members)
      if (p.display_name) names[p.user_id] = p.display_name;
    return names;
  });
}
export const wishContent = z.string().trim().min(1).max(600);
export type CardFilter = "received" | "sent" | "all";
type CardCursor = { created_at: string; id: string } | undefined;
const CARD_PAGE_SIZE = 15;
const cardPageSchema = z.object({
  items: z.array(wishSchema).max(CARD_PAGE_SIZE + 1),
  waiting: z.number().int().nonnegative().nullable(),
});
type CardPage = z.infer<typeof cardPageSchema> & { next: CardCursor };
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
    staleTime: 0,
    queryFn: ({ signal }) =>
      fetchCalendarActiveDays(user, month, { source: "cards", relationshipId: id, filter }, signal),
  });
}

export function useCards(
  id: string,
  filter: CardFilter = "all",
  selectedDate?: string,
) {
  const { user } = useApp();
  const client = useQueryClient();
  const current = sessionGuard(user);
  const baseKey = ["cards", user, id];
  const active = useRealtimeActive();
  const queryKey = ["cards", user, id, filter, selectedDate ?? ""];
  const query = useInfiniteQuery({
    queryKey,
    enabled: !!user && !!id,
    initialPageParam: undefined as CardCursor,
    queryFn: async ({ pageParam, signal }): Promise<CardPage> => {
      const db = requireClient();
      const day = selectedDate ? beijingDayRangeUtc(selectedDate) : null;
      const { data, error } = await forOwner(
        db,
        user,
        db
          .rpc("wish_card_page", {
            p_relationship: id,
            p_filter: filter,
            p_start: day?.start ?? null,
            p_end: day?.end ?? null,
            p_before_at: pageParam?.created_at ?? null,
            p_before_id: pageParam?.id ?? null,
          })
          .abortSignal(signal),
      );
      if (error) throw Error("意愿卡读取失败");
      const { items: rows, waiting } = cardPageSchema.parse(data);
      if (!pageParam && waiting === null) throw Error("待回应邀请数量读取失败");
      const items = rows.slice(0, CARD_PAGE_SIZE);
      const last = items[items.length - 1];
      return {
        items,
        waiting,
        next:
          rows.length > CARD_PAGE_SIZE && last
            ? { created_at: last.created_at, id: last.id }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
  useEffect(() => {
    if (!active || !supabase || !user || !id) return;
    return watchRealtimeQueries(
      supabase,
      client,
      user,
      [
        {
          table: "relationship_wish_cards",
          filter: `relationship_id=eq.${id}`,
        },
      ],
      [
        ["cards", user, id],
        ["cards-days", user, id],
        ["agreements-page", user, id],
        ["space-summary", user],
        ["shared-memory", user, id],
        ["shared-memory-overview", user],
      ],
    );
  }, [active, id, user, client]);
  return {
    cards: query.data?.pages.flatMap((page) => page.items) ?? [],
    waitingCount: query.data?.pages[0]?.waiting,
    loading: query.isLoading,
    error: query.error,
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetching,
    fetchNextPage: () => query.fetchNextPage({ cancelRefetch: false }),
    refresh: query.refetch,
    user: user ?? "",
    send: async (
      content: string,
      requestId: string,
      confirm: boolean,
      kind: "invitation" | "message" = "invitation",
      source?: { sourceMessageId: string; draftIndex: number },
      mood?: WishMood,
    ) => {
      if (!confirm) throw Error("请先确认共享内容");
      if (!current()) throw Error("账号已切换，请重新操作。");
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
          ...(mood ? { mood } : {}),
          ...source,
        },
        user,
      );
      if (!current()) throw Error("账号已切换，请重新操作。");
      void client.invalidateQueries({ queryKey: baseKey });
      void client.invalidateQueries({ queryKey: ["cards-days", user, id] });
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
      if (!current()) throw Error("账号已切换，请重新操作。");
      const prevCards = client.getQueriesData<InfiniteData<CardPage>>({
        queryKey: baseKey,
      });
      const invitation = query.data?.pages
        .flatMap((page) => page.items)
        .find((card) => card.id === cardId);
      const answering =
        action === "reply" &&
        invitation?.recipient_id === user &&
        invitation?.kind === "invitation" &&
        invitation.status === "sent" &&
        invitation.revision === expectedRevision;

      // Every cached filter's first page carries the same unfiltered counter.
      // Keep rollback conditional so it can't overwrite newer reads or revocation.
      const rollback: (() => void)[] = [];
      if (
        action === "delete" ||
        action === "withdraw" ||
        (action === "reply" &&
          (decision === "accepted" ||
            decision === "revise" ||
            decision === "declined"))
      ) {
        for (const [key, old] of prevCards) {
          if (!old) continue;
          const optimistic = client.setQueryData<InfiniteData<CardPage>>(key, {
            ...old,
            pages: old.pages.map((p) => ({
              ...p,
              waiting:
                answering && p.waiting !== null
                  ? Math.max(0, p.waiting - 1)
                  : p.waiting,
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
          });
          rollback.push(() => {
            if (client.getQueryData(key) === optimistic)
              client.setQueryData(key, old);
          });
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
        if (!current()) throw err;
        for (const restore of rollback) restore();
        void client.invalidateQueries({ queryKey: baseKey });
        throw err;
      }
      if (!current()) throw Error("账号已切换，请重新操作。");
      void client.invalidateQueries({ queryKey: baseKey });
      void client.invalidateQueries({ queryKey: ["cards-days", user, id] });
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
