import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { promo, promoSharedState } from "../demo/promo-data";
export type SharedMemoryItem = {
  id: string;
  version: number;
  content: string;
  type: string;
  confirmation_state: string;
  confirmed_by_me: boolean;
  updated_at: string;
  factual_basis: {
    source_id: string;
    quote: string;
  }[];
  source_refs: {
    table: string;
    id: string;
    version: number;
  }[];
};
export type SharedMemoryState = {
  enabled: boolean;
  peer_enabled: boolean;
  member_count: number;
  items: SharedMemoryItem[];
};
export type SharedMemoryOverview = Omit<SharedMemoryState, "items"> & {
  relationship_id: string;
  pattern_count: number;
  pending_count: number;
  updated_at: string | null;
};
const promoOverview = [
  {
    relationship_id: "garden",
    enabled: true,
    peer_enabled: true,
    member_count: 2,
    pattern_count: promoSharedState.items.length,
    pending_count: 2,
    updated_at: "2026-11-06T10:00:00.000Z",
  },
];
export function useSharedMemory(id: string) {
  const { user } = useApp();
  return useQuery<SharedMemoryState>({
    queryKey: ["shared-memory", user, id],
    enabled: false,
    initialData: promo ? promoSharedState : undefined,
    queryFn: async () => {
      const r = await requireClient().rpc("shared_memory_state", {
        p_relationship: id,
      });
      if (r.error) throw r.error;
      if (!Number.isInteger(r.data?.member_count))
        throw Error("记忆状态暂不可用");
      // Also hide old factual indices during a rolling deployment.
      return {
        ...r.data,
        items: r.data.items.filter(
          (m: SharedMemoryItem) => m.type === "pattern",
        ),
      };
    },
    refetchInterval: 15000,
  });
}
export function useSharedMemoryOverview() {
  const { user } = useApp();
  return useQuery<SharedMemoryOverview[]>({
    queryKey: ["shared-memory-overview", user],
    enabled: false,
    initialData: promo ? promoOverview : undefined,
    queryFn: async () => {
      const r = await requireClient().rpc("shared_memory_overview");
      if (r.error) throw r.error;
      return r.data;
    },
    refetchInterval: 15000,
  });
}
