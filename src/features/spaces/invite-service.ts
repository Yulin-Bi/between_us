import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";

const invitations = z.array(z.object({
  id: z.uuid(), created_at: z.string(), expires_at: z.string(),
  used_at: z.string().nullable(), revoked_at: z.string().nullable(),
  status: z.enum(["pending", "accepted", "revoked", "expired"]),
}));
export function useInvitations(id: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["relationship-invites", user, id],
    enabled: !demo && !!user && z.uuid().safeParse(id).success,
    refetchInterval: 15000,
    queryFn: async () => {
      const { data, error } = await requireClient().rpc("list_relationship_invites", { rid: id });
      if (error) throw Error("邀请状态读取失败，请重试。");
      return invitations.parse(data);
    },
  });
}
