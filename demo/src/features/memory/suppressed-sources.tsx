import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { useConfirm } from "../../components/confirmation";
import { requireClient } from "../../lib/api";
export function SuppressedSources({
  relationshipId,
}: {
  relationshipId?: string;
}) {
  const { user } = useApp();
  useQueryClient();
  useConfirm();
  useQuery<
    {
      table: string;
      id: string;
      label: string;
    }[]
  >({
    queryKey: ["memory-suppressed", user, relationshipId],
    enabled: false,
    queryFn: async () => {
      const r = await requireClient().rpc("memory_suppressed_sources", {
        p_relationship: relationshipId ?? null,
      });
      if (r.error) throw r.error;
      return r.data;
    },
  });
  return null;
}
