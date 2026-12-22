import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useRealtimeActive } from "../../lib/realtime-active";
import { watchRealtimeQueries } from "../../lib/realtime-postgres";
import { minutePoll } from "../../lib/realtime-timing";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { requireClient, invoke, ownedRpc } from "../../lib/api";
import { supabase } from "../../lib/client";
import { spaceInput, type Space } from "../../lib/domain";
import { spaceAttempts } from "./create-intent";
import { useApp } from "../../app/provider";
import { z } from "zod";
/** 空间改名：任意成员可改，名称双方可见（btrim 后 1-40 字）。 */
export async function renameRelationship(id: string, name: string, owner: string | null) {
  const { error } = await ownedRpc(owner, "rename_relationship", {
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
  const [attemptFor] = useState(spaceAttempts);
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
      let result = await load();
      if (current() && !signal.aborted && !result.spaces.some((s) => s.is_companion)) {
        // Share one attempt across both projections. Account changes clear the
        // cache. A successful null (e.g. pending deletion) is final, errors aren't.
        let ensuredId: unknown;
        try {
          ensuredId = await client.fetchQuery({
            queryKey: ["ensure-companion", user],
            staleTime: Infinity,
            gcTime: Infinity,
            retry: false,
            queryFn: async ({ signal: ensureSignal }) => {
              if (!current()) throw Error("账号已切换。");
              const { data, error } = await forOwner(
                db,
                user,
                db.rpc("ensure_companion_space").abortSignal(ensureSignal),
              );
              if (error) throw Error("陪伴空间加载失败。");
              return data;
            },
          });
        } catch (error) {
          if (!current() || signal.aborted) throw error;
          return { ...result, companionError: true };
        }
        if (typeof ensuredId === "string" && !signal.aborted) result = await load();
      }
      return { ...result, companionError: false };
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
    companionError: query.data?.companionError,
    loading: query.isLoading,
    error: query.error,
    refresh: query.refetch,
    create: async (input: Pick<Space, "name" | "type">) => {
      const parsed = spaceInput.safeParse(input);
      if (!parsed.success) throw Error("请输入 1 至 40 个字的空间名称。");
      if (!user) throw Error("尚未登录。");
      const current = sessionGuard(user);
      const attempt = await attemptFor(user, parsed.data.name, parsed.data.type);
      if (!current()) throw Error("账号已切换，请重新操作。");
      const result = await invoke<{ id: string }>(
        "relationships", { action: "create", ...parsed.data, requestId: attempt.id }, user,
      );
      if (!result?.id) throw Error("尚未确认创建结果，请用相同名称和关系重试。");
      attempt.acknowledge();
      await client.invalidateQueries({ queryKey: ["spaces", user] });
    },
  };
}
