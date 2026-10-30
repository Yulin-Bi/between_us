import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { requireClient, invoke } from "../../lib/api";
import { demo, supabase } from "../../lib/client";
import { spaceInput, type Space } from "../../lib/domain";
import { useApp } from "../../app/provider";
import { addSpace } from "../demo/service";
import { z } from "zod";
/** 空间改名：任意成员可改，名称双方可见（btrim 后 1-40 字）。 */
export async function renameRelationship(id: string, name: string) {
  const { error } = await requireClient().rpc("rename_relationship", {
    p_relationship: id,
    p_name: name,
  });
  if (error) throw Error("空间改名失败，请重试");
}

export type SpaceMember = { user_id: string; name: string; avatar: number };

/** 空间成员（昵称 + 头像，来自 profiles，同伴可读）。 */
export function useSpaceMembers(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-members", user, id],
    enabled: !demo && !!user,
    queryFn: async (): Promise<SpaceMember[]> => {
      const db = requireClient();
      const { data: members, error: memberError } = await db
        .from("relationship_members")
        .select("user_id")
        .eq("relationship_id", id);
      if (memberError || !members) throw Error("成员读取失败");
      const ids = (members as { user_id: string }[]).map((m) => m.user_id);
      if (!ids.length) return [];
      const { data: profiles, error: profileError } = await db
        .from("profiles")
        .select("id,display_name,avatar")
        .in("id", ids);
      if (profileError) throw Error("资料读取失败");
      const map = new Map(
        (profiles ?? []).map((p) => [
          p.id,
          { name: p.display_name || "", avatar: p.avatar ?? 0 },
        ]),
      );
      return ids.map((uid) => ({
        user_id: uid,
        name: map.get(uid)?.name || "成员",
        avatar: map.get(uid)?.avatar ?? 0,
      }));
    },
  });
}

/** 追踪哪个 realtime 频道已被订阅，防止多组件重复订阅同一频道。 */
const spacesChannelOwners = new Set<string>();
export function useSpaces() {
  const { data, update, user } = useApp();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["spaces", user],
    enabled: !demo && !!user,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("relationships")
        .select("id,name,type")
        .order("created_at");
      if (error) throw Error("空间加载失败，请重试");
      return z.array(spaceInput.extend({ id: z.uuid() })).parse(data);
    },
  });
  useEffect(() => {
    if (!supabase || !user) return;
    const channelKey = "spaces-" + user;
    // 同一页面多个组件调用 useSpaces 时，只让第一个实例订阅 realtime 频道。
    if (spacesChannelOwners.has(channelKey)) return;
    spacesChannelOwners.add(channelKey);
    const channel = supabase
      .channel(channelKey)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "relationship_members" },
        () => {
          void client.invalidateQueries({ queryKey: ["spaces", user] });
          void client.invalidateQueries({ queryKey: ["space-members", user] });
          void client.invalidateQueries({ queryKey: ["shared-memory", user] });
          void client.invalidateQueries({ queryKey: ["shared-memory-overview", user] });
        },
      )
      .subscribe();
    return () => {
      spacesChannelOwners.delete(channelKey);
      void supabase?.removeChannel(channel);
    };
  }, [client, user]);
  return {
    spaces: demo ? data.spaces : (query.data ?? []),
    loading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    create: async (input: Pick<Space, "name" | "type">) => {
      spaceInput.parse(input);
      if (demo) {
        update(addSpace(data, input));
        return;
      }
      await invoke("relationships", { action: "create", ...input });
      await client.invalidateQueries({ queryKey: ["spaces", user] });
    },
  };
}
