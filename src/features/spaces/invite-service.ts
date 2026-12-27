import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { forOwner } from "../../lib/session-boundary";
const invitations = z.array(
  z.object({
    id: z.uuid(),
    created_at: z.string(),
    expires_at: z.string(),
    used_at: z.string().nullable(),
    revoked_at: z.string().nullable(),
    short_code: z.string().nullable().optional(),
    status: z.enum(["pending", "accepted", "revoked", "expired"]),
  }),
);
export function useInvitations(id: string) {
  const { user } = useApp();
  const client = useQueryClient();
  const queryKey = ["relationship-invites", user, id];
  const query = useQuery<z.infer<typeof invitations>>({
    queryKey,
    enabled: !!user && z.uuid().safeParse(id).success,
    staleTime: 60_000,
    refetchInterval: (q) =>
      q.state.data?.some((item) => item.status === "pending") ? 30_000 : false,
    queryFn: async ({ signal }) => {
      const db = requireClient();
      const { data, error } = await forOwner(
        db,
        user,
        db.rpc("list_relationship_invites", { rid: id }).abortSignal(signal),
      );
      if (error) throw Error("邀请状态读取失败，请重试。");
      return invitations.parse(data);
    },
  });
  const refreshAfterChange = async (current: () => boolean) => {
    // Both creation and revocation invalidate the previous pending code.
    // A failed or out-of-order list read must not make that code shareable.
    await client.cancelQueries({ queryKey });
    if (!current()) return;
    client.setQueryData<z.infer<typeof invitations>>(queryKey, (rows) =>
      rows?.filter((row) => row.status !== "pending"),
    );
    await client.invalidateQueries({ queryKey });
  };
  return { query, refreshAfterChange };
}
