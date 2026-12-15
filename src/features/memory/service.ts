import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { SupabaseMemoryProvider } from "../../lib/memory/supabase-provider";
import { type MemoryProvider, type MemoryItem, type PersonalMemory } from "../../lib/memory/types";
export function memoryProvider(owner?: string | null): MemoryProvider {
  return new SupabaseMemoryProvider(requireClient(), owner);
}

type PreferenceState = Omit<PersonalMemory, "memories"> & { portrait_count: number | null };

export function usePreferenceState(mode: "startup" | "edit" | "overview" = "startup") {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-memory", user, mode],
    enabled: !!user,
    gcTime: 0,
    refetchOnWindowFocus: false,
    // The shell rechecks active personal-memory grants after a stable reconnect.
    refetchOnReconnect: false,
    queryFn: async (): Promise<PreferenceState> => {
      const { data, error } = await requireClient().rpc("personal_memory_state", {
        p_preferences: mode !== "startup",
        p_count: mode === "overview",
      });
      if (error) throw error;
      return data;
    },
  });
}

type PortraitCursor = Pick<MemoryItem, "id" | "updated_at">;
type PortraitPage = { paused: boolean; memories: MemoryItem[] };

export function usePortraits(archived: boolean, detail?: string, enabled = true) {
  const { user } = useApp();
  return useInfiniteQuery({
    queryKey: [archived ? "archived-memory" : "personal-memory", user, "portraits", detail],
    enabled: !!user && enabled,
    gcTime: 0,
    initialPageParam: null as PortraitCursor | null,
    queryFn: async ({ pageParam }): Promise<PortraitPage> => {
      const { data, error } = await requireClient().rpc("personal_portraits", {
        p_archived: archived,
        p_detail: detail ?? null,
        p_before: pageParam?.updated_at ?? null,
        p_id: pageParam?.id ?? null,
      });
      if (error) throw error;
      return data;
    },
    getNextPageParam: ({ memories }) => {
      if (detail || memories.length < 20) return;
      const { id, updated_at } = memories[memories.length - 1];
      return { id, updated_at };
    },
  });
}
