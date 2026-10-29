import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";

export type MemoryConsent = {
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
    enabled: !!user && !demo,
    queryFn: async () => {
      const result = await requireClient().rpc("list_memory_consents");
      if (result.error) throw result.error;
      return result.data;
    },
  });
}
