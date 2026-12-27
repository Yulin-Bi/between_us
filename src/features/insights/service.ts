import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { forOwner } from "../../lib/session-boundary";
import { requireClient } from "../../lib/api";
export type InsightScope = "memo" | "emotion";
const permissionsSchema = z.array(
  z.object({
    scope: z.enum(["memo", "emotion"]),
    enabled: z.boolean(),
    version: z.number(),
    auto_enabled: z.boolean(),
    cadence_days: z.union([z.literal(5), z.literal(7), z.literal(14)]),
    next_run_at: z.string().nullable(),
  }),
);
export function useAIPermissions() {
  const { user } = useApp();
  const cache = useQueryClient();
  const runtime = useQuery({
    queryKey: ["review-runtime"],
    enabled: !!user,
    staleTime: 10 * 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("review_runtime")
        .select("ready")
        .eq("id", true)
        .maybeSingle();
      if (error) throw error;
      return data?.ready === true;
    },
  });
  const query = useQuery({
    queryKey: ["ai-permissions", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("ai_permissions")
        .select("scope,enabled,version,auto_enabled,cadence_days,next_run_at");
      if (error) throw error;
      return permissionsSchema.parse(data);
    },
  });
  return {
    ...query,
    schedulerReady: runtime.data === true,
    set: async (scope: InsightScope, enabled: boolean) => {
      if (enabled && runtime.data !== true)
        throw Error("自动回顾服务尚未就绪。");
      const db = requireClient();
      const { error } = await forOwner(db, user, db.rpc("configure_review", {
        target_scope: scope,
        allow_processing: enabled,
      }));
      if (error) throw Error("回顾设置保存失败，请重试。");
      for (const key of ["personal-reviews", "review-status", "life-calendar"])
        cache.removeQueries({ queryKey: [key, user] });
      await cache.invalidateQueries({ queryKey: ["ai-permissions", user] });
    },
  };
}
