import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { SupabaseMemoryProvider } from "../../lib/memory/supabase-provider";
import { type MemoryProvider, type MemoryItem } from "../../lib/memory/types";
export function memoryProvider(): MemoryProvider {
  return new SupabaseMemoryProvider(requireClient());
}
export function usePersonalMemory(enabled = true) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-memory", user],
    enabled: !!user && enabled,
    staleTime: 0,
    gcTime: 0,
    queryFn: () => memoryProvider().load(),
    refetchOnWindowFocus: false,
    refetchOnReconnect: "always",
  });
}
export function useArchivedMemory(enabled = true) {
  const { user } = useApp();
  return useQuery<MemoryItem[]>({
    queryKey: ["archived-memory", user],
    enabled: !!user && enabled,
    staleTime: 0,
    gcTime: 0,
    queryFn: async () => {
      const { data, error } = await requireClient().rpc(
        "get_archived_personal_memories",
      );
      if (error) throw error;
      return data;
    },
  });
}
