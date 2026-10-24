import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient } from "../../lib/api";
export function useSpaceSummary(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-summary", user, id],
    enabled: !demo && !!user && !!id,
    refetchInterval: 15000,
    queryFn: async () => {      const db = requireClient();
      const [members, tasks, agreements, cards] = await Promise.all([
        db
          .from("relationship_members")
          .select("user_id")
          .eq("relationship_id", id),
        db
          .from("shared_tasks")
          .select("id,title", { count: "exact" })
          .eq("relationship_id", id)
          .eq("status", "open")
          .order("created_at", { ascending: false })
          .limit(3),
        db
          .from("lightweight_agreements")
          .select("id,title", { count: "exact" })
          .eq("relationship_id", id)
          .or("sender_done.eq.false,recipient_done.eq.false")
          .order("created_at", { ascending: false })
          .limit(3),
        db
          .from("relationship_wish_cards")
          .select("id", { count: "exact", head: true })
          .eq("relationship_id", id)
          .eq("recipient_id", user!)
          .eq("status", "sent")
          .eq("kind", "invitation"),
      ]);
      if ([members, tasks, agreements, cards].some((result) => result.error))
        throw Error("空间概览暂时不可用");
      return {
        members: members.data!.length,
        open: (tasks.count ?? 0) + (agreements.count ?? 0),
        received: cards.count ?? 0,
        upcoming: [...tasks.data!, ...agreements.data!].slice(0, 3),
      };
    },
  });
}
/**
 * 只给空间首页用的一条轻量计数：本人在这段关系里的情绪记录条数。
 * 列表页不查询它，避免每个空间卡片都多一次请求。
 */
export function useEmotionCount(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["emotion-count", user, id],
    enabled: !demo && !!user && !!id,
    refetchInterval: 60000,
    queryFn: async () => {
      const { count, error } = await requireClient()
        .from("private_notes")
        .select("id", { count: "exact", head: true })
        .eq("relationship_id", id)
        .eq("owner_id", user!);
      if (error) throw Error("情绪记录数量暂时不可用");
      return count ?? 0;
    },
  });
}
