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
        .order("created_at", { ascending: false });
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
      // 查询自己的贡献（是否已提交想法）和投票（是否已表态）。
      const [contributions, votes] = await Promise.all([
        db
          .from("negotiation_contributions")
          .select("negotiation_id,approved_at,revoked_at")
          .eq("user_id", user!),
        db
          .from("proposal_votes")
          .select("proposal_id,user_id,decision")
          .eq("user_id", user!),
      ]);
      const approvedSet = new Set(
        (contributions.data ?? [])
          .filter((c) => c.approved_at && !c.revoked_at)
          .map((c) => c.negotiation_id),
      );
      const votedSet = new Set((votes.data ?? []).map((v) => v.proposal_id));
      // 查当前版本的提案 id，用于判断是否已投票。
      const { data: proposals } = await db
        .from("proposals")
        .select("id,negotiation_id,version")
        .in(
          "negotiation_id",
          active.map((t) => t.id),
        );
      const currentProposal = new Map(
        (proposals ?? [])
          .filter((p) =>
            active.some(
              (t) =>
                t.id === p.negotiation_id && t.status === "PROPOSAL_PENDING",
            ),
          )
          .map((p) => [p.negotiation_id, p.id]),
      );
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
