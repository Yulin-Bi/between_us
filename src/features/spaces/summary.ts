import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { forOwner } from "../../lib/session-boundary";
import { agreementSchema } from "../cards/agreement";
import { useAgendaClock } from "../negotiation/agenda";

const spaceSummarySchema = z.object({
  members: z.number().int().nonnegative().default(0),
  open: z.number().int().nonnegative().default(0),
  received: z.number().int().nonnegative().default(0),
  upcoming: z
    .array(z.object({ id: z.string(), title: z.string() }))
    .default([]),
  emotionCount: z.number().int().nonnegative().default(0),
});

/** 一次查询返回成员数、待完成约定、未回应小邀请和情绪记录数。 */
export function useSpaceSummary(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-summary", user, id],
    enabled: !!user && !!id,
    staleTime: 60_000,
    refetchInterval: 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient().rpc("get_space_summary", {
        p_relationship: id,
      });
      if (error || !data) throw Error("空间概览暂时不可用");
      return spaceSummarySchema.parse(data);
    },
  });
}

const count = z.number().int().nonnegative();
const badge = z.object({
  members: count,
  peerAvatar: z.number().nullable(),
  alerts: count,
  received: count,
});
const spaceCardSchema = badge.extend({ open: count });
export type SpaceBadge = z.infer<typeof badge> & { open?: number | null };

export function useSpaceCards(ids: string[]) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-summary", user, "cards", ids],
    enabled: !!user && ids.length > 0,
    staleTime: 60_000,
    refetchInterval: 60_000,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("space_card_list", { p_ids: ids }).abortSignal(signal),
      );
      if (error) throw error;
      return z.record(z.string(), spaceCardSchema).parse(data);
    },
  });
}

const homeSchema = badge.extend({
  open: count.nullable(),
  emotionCount: count,
  clock: z.string(),
  items: z
    .array(
      agreementSchema.extend({
        origin: z.literal("card"),
        mine: z.boolean(),
        peer: z.boolean(),
        done: z.literal(false),
        card_id: z.uuid(),
      }),
    )
    .max(3),
});

export function useSpaceHome(id: string) {
  const { user } = useApp();
  const cache = useQueryClient();
  const query = useQuery({
    queryKey: ["space-summary", user, "home", id],
    enabled: !!user && !!id,
    staleTime: 60_000,
    refetchInterval: 60_000,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("space_home", { p_relationship: id }).abortSignal(signal),
      );
      if (error) throw Error("空间概览暂时不可用");
      return homeSchema.nullable().parse(data);
    },
  });
  const clock = query.data?.clock;
  useAgendaClock(user, id, "home", clock);
  // A scheduled refresh can notice a peer edit while the full page is inactive.
  // Mark old cursors stale without loading the whole page from the home route.
  useEffect(() => {
    if (!user || !id || query.data === undefined) return;
    const queryKey = ["agreements-page", user, id];
    if (query.data === null) {
      cache.removeQueries({ queryKey, type: "inactive" });
      return;
    }
    void cache.invalidateQueries({
      queryKey,
      type: "inactive",
      refetchType: "none",
      predicate: ({ state }) => {
        const data = state.data as
          { pages: { clock: string | null }[] } | undefined;
        return data?.pages[0]?.clock !== clock;
      },
    });
  }, [cache, clock, id, query.data, user]);
  return query;
}
