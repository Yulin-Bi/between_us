import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { demo, supabase } from "../../lib/client";
import { invoke, requireClient } from "../../lib/api";
export const wishSchema = z.object({
  id: z.string(),
  relationship_id: z.string(),
  sender_id: z.string(),
  recipient_id: z.string(),
  public_content: z.string().min(1).max(600),
  status: z.enum(["sent", "accepted", "revise", "declined", "withdrawn"]),
  created_at: z.string(),
});
export type Wish = z.infer<typeof wishSchema>;
/** 关系成员的显示名（profiles.display_name），用于卡片落款等展示层。 */
export function useMemberNames(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["member-names", user, id],
    enabled: !demo && !!user,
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
const key = "between-demo-wishes-v1";
export const wishContent = z.string().trim().min(1).max(600);
function readDemo() {
  try {
    return z
      .array(wishSchema)
      .parse(JSON.parse(localStorage.getItem(key) ?? "[]"));
  } catch {
    return [];
  }
}
export function useCards(id: string) {
  const { user } = useApp();
  const client = useQueryClient();
  const [local, setLocal] = useState(readDemo);
  const queryKey = ["cards", user, id];
  const query = useQuery({
    queryKey,
    enabled: !demo && !!user,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationship_wish_cards")
        .select(
          "id,relationship_id,sender_id,recipient_id,public_content,status,created_at",
        )
        .eq("relationship_id", id)
        .order("created_at", { ascending: false });
      if (error) throw Error("意愿卡读取失败");
      return z.array(wishSchema).parse(data);
    },
  });
  useEffect(() => {
    if (!supabase || !user) return;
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
        () => {
          void client.invalidateQueries({ queryKey: ["cards"] });
          void client.invalidateQueries({ queryKey: ["light-agreements"] });
        },
      )
      .subscribe();
    return () => {
      void supabase?.removeChannel(channel);
    };
  }, [id, user, client]);
  const update = (cards: Wish[]) => {
    localStorage.setItem(key, JSON.stringify(cards));
    setLocal(cards);
  };
  return {
    cards: demo
      ? local.filter((c) => c.relationship_id === id)
      : (query.data ?? []),
    loading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    user: user ?? "demo",
    send: async (content: string, requestId: string, confirm: boolean) => {
      if (!confirm) throw Error("请先确认共享内容");
      const text = wishContent.parse(content);
      if (demo) {
        if (!local.some((c) => c.id === requestId))
          update([
            {
              id: requestId,
              relationship_id: id,
              sender_id: "demo",
              recipient_id: "demo-peer",
              public_content: text,
              status: "sent",
              created_at: new Date().toISOString(),
            },
            ...local,
          ]);
        return;
      }
      await invoke("wish-cards", {
        action: "send",
        relationshipId: id,
        requestId,
        content: text,
        confirm: true,
      });
      await client.invalidateQueries({ queryKey });
    },
    action: async (
      cardId: string,
      action: "reply" | "withdraw",
      decision?: string,
    ) => {
      if (demo) {
        const card = local.find((c) => c.id === cardId);
        if (!card) throw Error("卡片不存在，请刷新后重试。");
        if (action === "withdraw") {
          if (card.sender_id !== "demo")
            throw Error("只能撤回自己发出的邀请。");
          update(
            local.map((c) =>
              c.id === cardId && c.status === "sent"
                ? { ...c, status: "withdrawn" }
                : c,
            ),
          );
          return;
        }
        // 只有本人作为接收方时，本地演示才代替自己回应；不代替对方决定。
        if (card.recipient_id !== "demo" || card.status !== "sent")
          throw Error("演示模式不能代替对方回复");
        if (!decision) throw Error("请选择一种回应方式");
        update(
          local.map((c) =>
            c.id === cardId ? { ...c, status: decision as Wish["status"] } : c,
          ),
        );
        return;
      }
      await invoke("wish-cards", {
        action,
        cardId,
        ...(decision ? { decision } : {}),
      });
      await client.invalidateQueries({ queryKey });
      await client.invalidateQueries({ queryKey: ["light-agreements"] });
    },
  };
}
