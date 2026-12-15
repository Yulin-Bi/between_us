import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useRealtimeActive } from "../../lib/realtime-active";
import { watchRealtimeQueries } from "../../lib/realtime-postgres";
import { minutePoll } from "../../lib/realtime-timing";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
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
const profiles = z.array(
  z.object({
    user_id: z.uuid(),
    display_name: z.string().nullable(),
    avatar: z.number().int().nullable(),
  }),
);
// The settings sheet and card bylines share the same authorized projection.
export function useMemberProfiles<T>(
  id: string,
  select: (members: z.infer<typeof profiles>) => T,
) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["member-names", user, id],
    enabled: !!user && !!id,
    staleTime: 10 * 60_000,
    select,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db
          .rpc("space_member_profiles", { p_relationship: id })
          .abortSignal(signal),
      );
      if (error) throw Error("成员读取失败");
      return profiles.parse(data);
    },
  });
}
export function useSpaceMembers(id: string) {
  return useMemberProfiles<SpaceMember[]>(id, (members) =>
    members.map((p) => ({
      user_id: p.user_id,
      name: p.display_name || "成员",
      avatar: p.avatar ?? 0,
    })),
  );
}
let ensuredInSession: (() => boolean) | undefined;
const spaceRowSchema = spaceInput.extend({
  id: z.uuid(),
  is_companion: z.boolean().optional(),
  pairing_locked: z.boolean().optional(),
});
const count = z.number().int().nonnegative();
export const badge = z.object({
  members: count,
  peerAvatar: z.number().nullable(),
  alerts: count,
  received: count,
});
const directorySchema = z.object({
  spaces: z.array(spaceRowSchema),
  cards: z.record(z.string(), badge.extend({ open: count })),
});
export function useSpaces(withBadges = false) {
  const { user } = useApp();
  const client = useQueryClient();
  const active = useRealtimeActive();
  const [poll] = useState(minutePoll);
  const query = useQuery({
    // Keep the inexpensive relationship projection on non-directory routes.
    queryKey: withBadges ? ["spaces", user, "directory"] : ["spaces", user],
    enabled: !!user,
    staleTime: withBadges ? 60_000 : 5 * 60_000,
    refetchInterval: withBadges ? poll : false,
    refetchOnMount: withBadges ? "always" : true,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const current = sessionGuard(user);
      const load = async () => {
        if (!current()) throw Error("账号已切换。");
        if (withBadges) {
          const { data, error } = await forOwner(
            db,
            user,
            db.rpc("space_directory").abortSignal(signal),
          );
          if (error) throw Error("空间加载失败，请重试");
          return directorySchema.parse(data);
        }
        const { data, error } = await forOwner(
          db,
          user,
          db
            .from("relationships")
            .select("id,name,type,is_companion,pairing_locked")
            .order("created_at")
            .order("id")
            .abortSignal(signal),
        );
        if (error) throw Error("空间加载失败，请重试");
        const spaces = z.array(spaceRowSchema).parse(data);
        spaces.sort(
          (a, b) => Number(!!b.is_companion) - Number(!!a.is_companion),
        );
        return { spaces, cards: undefined };
      };
      const result = await load();
      if (
        current() &&
        !ensuredInSession?.() &&
        !result.spaces.some((s) => s.is_companion)
      ) {
        ensuredInSession = current;
        const { data: ensuredId } = await forOwner(
          db,
          user,
          db.rpc("ensure_companion_space").abortSignal(signal),
        );
        if (typeof ensuredId === "string") return load();
      }
      return result;
    },
  });
  useEffect(() => {
    if (!active || !supabase || !user) return;
    // The server signals both members, including a user who just left or
    // joined elsewhere. Always read the current authorized projections.
    return watchRealtimeQueries(
      supabase,
      client,
      user,
      [{ table: "membership_signals", filter: "user_id=eq." + user }],
      [
        ["spaces", user],
        ["member-names", user],
        ["space-summary", user],
        ["shared-memory", user],
        ["shared-memory-overview", user],
      ],
    );
  }, [active, client, user]);
  return {
    spaces: query.data?.spaces ?? [],
    cards: query.data?.cards,
    loading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    create: async (input: Pick<Space, "name" | "type">) => {
      spaceInput.parse(input);
      await invoke("relationships", { action: "create", ...input }, user);
      await client.invalidateQueries({ queryKey: ["spaces", user] });
    },
  };
}
