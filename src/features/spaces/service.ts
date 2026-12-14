import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { onRealtimeJoin, useRealtimeActive } from "../../lib/realtime-active";
import { requireClient, invoke } from "../../lib/api";
import { supabase } from "../../lib/client";
import { spaceInput, type Space } from "../../lib/domain";
import { useApp } from "../../app/provider";
import { z } from "zod";
/** 空间改名：任意成员可改，名称双方可见（btrim 后 1-40 字）。 */
export async function renameRelationship(id: string, name: string) {
  const { error } = await requireClient().rpc("rename_relationship", {
    p_relationship: id,
    p_name: name,
  });
  if (error) throw Error("空间改名失败，请重试");
}
export type SpaceMember = {
  user_id: string;
  name: string;
  avatar: number;
};
/** 空间成员（昵称 + 头像，来自 profiles，同伴可读）。 */
export function useSpaceMembers(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["space-members", user, id],
    enabled: !!user,
    staleTime: 10 * 60_000,
    queryFn: async (): Promise<SpaceMember[]> => {
      const db = requireClient();
      const { data: members, error: memberError } = await db
        .from("relationship_members")
        .select("user_id")
        .eq("relationship_id", id);
      if (memberError || !members) throw Error("成员读取失败");
      const ids = (
        members as {
          user_id: string;
        }[]
      ).map((m) => m.user_id);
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
// Multiple mounted views share a channel until the last view leaves.
const spacesChannels = new Map<string, { refs: number; close: () => void }>();
function releaseSpaces(key: string) {
  const entry = spacesChannels.get(key);
  if (entry && --entry.refs === 0) {
    spacesChannels.delete(key);
    entry.close();
  }
}
const companionEnsuredUsers = new Set<string>();
const spaceRowSchema = spaceInput.extend({
  id: z.uuid(),
  is_companion: z.boolean().optional(),
  pairing_locked: z.boolean().optional(),
});
export function useSpaces() {
  const { user } = useApp();
  const client = useQueryClient();
  const active = useRealtimeActive();
  const paused = useRef(false);
  const query = useQuery({
    queryKey: ["spaces", user],
    enabled: !!user,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const db = requireClient();
      const load = async () => {
        const { data, error } = await db
          .from("relationships")
          .select("id,name,type,is_companion,pairing_locked")
          .order("created_at");
        if (error) throw Error("空间加载失败，请重试");
        return z.array(spaceRowSchema).parse(data);
      };
      let list = await load();
      if (
        user &&
        !companionEnsuredUsers.has(user) &&
        !list.some((s) => s.is_companion)
      ) {
        companionEnsuredUsers.add(user);
        try {
          const { data: ensuredId } = await db.rpc("ensure_companion_space");
          if (ensuredId) list = await load();
        } catch {
          /* ignore in static test fixtures without live companion RPC */
        }
      }
      return [...list].sort(
        (a, b) => Number(!!b.is_companion) - Number(!!a.is_companion),
      );
    },
  });
  useEffect(() => {
    if (!supabase || !user) return;
    if (!active) {
      paused.current = true;
      return;
    }
    const channelKey = "spaces-" + user;
    const existing = spacesChannels.get(channelKey);
    const resumed = paused.current;
    paused.current = false;
    if (existing) {
      existing.refs++;
      return () => releaseSpaces(channelKey);
    }
    let disposed = false;
    const refresh = () => {
      if (disposed) return;
      for (const key of ["spaces", "space-members", "space-summary", "shared-memory", "shared-memory-overview"]) {
        void client.invalidateQueries({ queryKey: [key, user] });
      }
    };
    const onJoin = onRealtimeJoin(resumed, refresh);
    const channel = supabase
      .channel(channelKey)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "relationship_members" },
        refresh,
      )
      .subscribe(onJoin.status);
    spacesChannels.set(channelKey, {
      refs: 1,
      close: () => {
        disposed = true;
        onJoin.dispose();
        void supabase?.removeChannel(channel);
      },
    });
    return () => releaseSpaces(channelKey);
  }, [active, client, user]);
  return {
    spaces: query.data ?? [],
    loading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    create: async (input: Pick<Space, "name" | "type">) => {
      spaceInput.parse(input);
      await invoke("relationships", { action: "create", ...input });
      await client.invalidateQueries({ queryKey: ["spaces", user] });
    },
  };
}
