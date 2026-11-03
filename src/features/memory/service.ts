import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient } from "../../lib/api";
import { SupabaseMemoryProvider } from "../../lib/memory/supabase-provider";
import {
  preferenceFields,
  type MemoryProvider,
  type PersonalMemory,
  type MemoryItem,
} from "../../lib/memory/types";

export const demoMemoryKey = "between-demo-personal-memory-v1";
type DemoMemory = PersonalMemory & {
  archived?: string[];
  archivedMemories?: MemoryItem[];
};
const empty = (): DemoMemory => ({
  version: 0,
  onboarding_status: "existing",
  analysis_enabled: true,
  paused: false,
  entries: [],
  memories: [],
});
function readDemo(): DemoMemory {
  return (
    (JSON.parse(localStorage.getItem(demoMemoryKey) ?? "null") as DemoMemory) ??
    empty()
  );
}
function writeDemo(next: DemoMemory) {
  localStorage.setItem(demoMemoryKey, JSON.stringify(next));
  return next;
}
function confirmedMemories(data: DemoMemory): MemoryItem[] {
  return data.entries
    .filter(
      (e) => !e.suppressed && !data.archived?.includes(e.id + ":" + e.version),
    )
    .map((e) => ({
      id: e.id,
      content: e.value,
      type: e.field === "focus" ? "goal" : "preference",
      version: e.version,
      relationship_id: null,
      confirmation_state: "confirmed",
      lifecycle_state: "active",
      updated_at: new Date().toISOString(),
      source_kind: "user_confirmed",
      source_refs: [{ table: "profile_entries", id: e.id, version: e.version }],
    }));
}
function syncDemo(data: DemoMemory) {
  data.memories = data.analysis_enabled
    ? [
        ...data.memories.filter((m) => m.source_kind === "inferred"),
        ...confirmedMemories(data),
      ]
    : [];
  return writeDemo(data);
}
const demoProvider: MemoryProvider = {
  async load() {
    return readDemo();
  },
  async saveAnswers(answers, version, complete = true) {
    const current = readDemo();
    if (current.paused) throw Error("注销期间暂不可修改。");
    if (current.version !== version)
      throw Error("偏好已更新，请重新载入后再修改。");
    current.entries = preferenceFields.flatMap(({ key }) => {
      const value = answers[key]?.trim();
      if (!value) return [];
      const prev = current.entries.find((e) => e.field === key);
      return [
        {
          id: prev?.id ?? crypto.randomUUID(),
          field: key,
          value,
          version: (prev?.version ?? 0) + (prev?.value === value ? 0 : 1),
          suppressed: prev?.suppressed ?? false,
        },
      ];
    });
    current.version++;
    if (complete) current.onboarding_status = "completed";
    return syncDemo(current);
  },
  async setAnalysis(enabled) {
    const next = readDemo();
    if (next.paused) throw Error("注销期间暂不可修改。");
    next.analysis_enabled = enabled;
    return syncDemo(next);
  },
  async skipOnboarding() {
    const next = readDemo();
    if (next.onboarding_status === "pending") {
      next.onboarding_status = "skipped";
      next.version++;
      writeDemo(next);
    }
  },
  async manage(id, action) {
    const next = readDemo();
    const item = next.memories.find((m) => m.id === id);
    if (action === "archive" && item) {
      next.archived = [...(next.archived ?? []), item.id + ":" + item.version];
      next.archivedMemories = [
        ...(next.archivedMemories ?? []),
        { ...item, lifecycle_state: "archived" },
      ];
    }
    if (action === "forget")
      next.entries = next.entries.map((e) =>
        e.id === id ? { ...e, suppressed: true } : e,
      );
    next.memories =
      action === "confirm" || action === "replace"
        ? next.memories.map((m) =>
            m.id === id ? { ...m, confirmation_state: "confirmed" } : m,
          )
        : next.memories.filter((m) => m.id !== id);
    writeDemo(next);
  },
  async restore(_table, id) {
    const next = readDemo();
    next.entries = next.entries.map((e) =>
      e.id === id ? { ...e, suppressed: false } : e,
    );
    syncDemo(next);
  },
};
export function memoryProvider(): MemoryProvider {
  return demo ? demoProvider : new SupabaseMemoryProvider(requireClient());
}
export function usePersonalMemory(enabled = true) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-memory", user],
    enabled: !!user && enabled,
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
      if (demo) return readDemo().archivedMemories ?? [];
      const { data, error } = await requireClient().rpc(
        "get_archived_personal_memories",
      );
      if (error) throw error;
      return data;
    },
  });
}
