import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";

const spaceSummarySchema = z.object({
  members: z.number().int().nonnegative().default(0),
  open: z.number().int().nonnegative().default(0),
  received: z.number().int().nonnegative().default(0),
  upcoming: z
    .array(z.object({ id: z.string(), title: z.string() }))
    .default([]),
  emotionCount: z.number().int().nonnegative().default(0),
});

/**
 * 单次 RPC 聚合拉取空间概览（成员数、待完成约定、未回应小邀请、情绪记录数），
 * 替代原先每张空间卡片 4 次并行 PostgREST 请求并移除对已退役表 shared_tasks 的扫描。
 */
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

const spaceCardSchema = spaceSummarySchema.extend({
  peerAvatar: z.number().nullable(),
  alerts: z.number().int().nonnegative(),
});

export function useSpaceCards(ids: string[]) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-summary", user, "cards", ids],
    enabled: !!user && ids.length > 0,
    staleTime: 60_000,
    refetchInterval: 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient().rpc("space_cards", { p_ids: ids });
      if (error) throw error;
      return z.record(z.string(), spaceCardSchema).parse(data);
    },
  });
}
