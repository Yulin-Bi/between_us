import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
const alertSchema = z.object({
  id: z.uuid(),
  topic: z.string(),
  status: z.string(),
  created_by: z.uuid(),
  needsMe: z.boolean(),
});
export type NegotiationAlert = z.infer<typeof alertSchema>;
/** 空间首页的协商状态提醒：只取需要当前用户关注的活跃议题。 */
export function useNegotiationAlerts(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["negotiation-alerts", user, id],
    enabled: !!user && !!id,
    staleTime: 60_000,
    refetchInterval: 60_000,
    queryFn: async (): Promise<NegotiationAlert[]> => {
      const db = requireClient();
      const { data: topics, error } = await db
        .from("negotiations")
        .select("id,topic,status,created_by")
        .eq("relationship_id", id)
        .in("status", [
          "INVITED",
          "COLLECTING",
          "READY",
          "GENERATING",
          "PROPOSAL_PENDING",
        ])
        .order("created_at", { ascending: false })
        .limit(20);
      if (error) return [];
      const active = z
        .array(
          alertSchema.pick({
            id: true,
            topic: true,
            status: true,
            created_by: true,
          }),
        )
        .parse(topics);
      if (!active.length) return [];
      const activeIds = active.map((t) => t.id);
      // 仅针对当前活跃议题查询自己的贡献与提案，避免全表扫描历史记录。
      const [contributions, proposalsRes] = await Promise.all([
        db
          .from("negotiation_contributions")
          .select("negotiation_id,approved_at,revoked_at")
          .eq("user_id", user!)
          .in("negotiation_id", activeIds),
        db
          .from("proposals")
          .select("id,negotiation_id,version")
          .in("negotiation_id", activeIds),
      ]);
      const approvedSet = new Set(
        (contributions.data ?? [])
          .filter((c) => c.approved_at && !c.revoked_at)
          .map((c) => c.negotiation_id),
      );
      const currentProposal = new Map(
        (proposalsRes.data ?? [])
          .filter((p) =>
            active.some(
              (t) =>
                t.id === p.negotiation_id && t.status === "PROPOSAL_PENDING",
            ),
          )
          .map((p) => [p.negotiation_id, p.id]),
      );
      const proposalIds = [...currentProposal.values()];
      const votes = proposalIds.length
        ? await db
            .from("proposal_votes")
            .select("proposal_id,user_id,decision")
            .eq("user_id", user!)
            .in("proposal_id", proposalIds)
        : { data: [] };
      const votedSet = new Set((votes.data ?? []).map((v) => v.proposal_id));
      return active
        .map((t) => {
          let needsMe = false;
          if (t.status === "INVITED" && t.created_by !== user) needsMe = true;
          if (
            ["COLLECTING", "READY"].includes(t.status) &&
            !approvedSet.has(t.id)
          )
            needsMe = true;
          if (t.status === "PROPOSAL_PENDING") {
            const pid = currentProposal.get(t.id);
            if (pid && !votedSet.has(pid)) needsMe = true;
          }
          return { ...t, needsMe };
        })
        .filter((t) => t.needsMe);
    },
  });
}
