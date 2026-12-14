import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { forOwner } from "../../lib/session-boundary";
import { requireClient } from "../../lib/api";
export type MemoryConsent = {
  version: number;
  purpose: string;
  relationship_id: string | null;
  enabled: boolean;
  effective_enabled: boolean;
  source_tables: string[];
  since_at: string;
};
export function useMemoryConsents() {
  const { user } = useApp();
  return useQuery<MemoryConsent[]>({
    queryKey: ["memory-consents", user],
    enabled: !!user,
    queryFn: async () => {
      const db = requireClient();
      const result = await forOwner(db, user, db.rpc("list_memory_consents"));
      if (result.error) throw result.error;
      return result.data;
    },
  });
}
