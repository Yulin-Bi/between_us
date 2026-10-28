import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient } from "../../lib/api";
import { SupabaseMemoryProvider } from "../../lib/memory/supabase-provider";
import {
  preferenceFields,
  type MemoryProvider,
  type PersonalMemory,
  type PreferenceAnswers,
} from "../../lib/memory/types";

export const demoMemoryKey = "between-demo-personal-memory-v1";
type DemoMemory = PersonalMemory & { archived?: string[] };
const empty = (): PersonalMemory => ({
  version: 0,
  onboarding_status: "existing",
  analysis_enabled: false,
  paused: false,
  entries: [],
  memories: [],
});
const demoProvider: MemoryProvider = {
  async load() {
    return (
      (JSON.parse(
        localStorage.getItem(demoMemoryKey) ?? "null",
      ) as PersonalMemory) ?? empty()
    );
  },
  async save(answers: PreferenceAnswers, enabled, version) {
    const current = (await this.load()) as DemoMemory;
    if (current.version !== version)
      throw Error("偏好已更新，请重新载入后再修改。");
    const entries = preferenceFields.flatMap(({ key }) => {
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
    const next: PersonalMemory = {
      ...current,
      version: version + 1,
      onboarding_status: "completed",
      analysis_enabled: enabled,
      entries,
      memories: enabled
        ? entries
            .filter(
              (e) =>
                !e.suppressed &&
                !current.archived?.includes(e.id + ":" + e.version),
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
              source_refs: [
                { table: "profile_entries", id: e.id, version: e.version },
              ],
            }))
        : [],
    };
    localStorage.setItem(demoMemoryKey, JSON.stringify(next));
    return next;
  },
  async skipOnboarding() {
    const next = await this.load();
    next.onboarding_status = "skipped";
    next.version++;
    localStorage.setItem(demoMemoryKey, JSON.stringify(next));
  },
  async manage(id, action) {
    const next = (await this.load()) as DemoMemory;
    if (action === "archive") {
      const item = next.memories.find((m) => m.id === id);
      if (item)
        next.archived = [
          ...(next.archived ?? []),
          item.id + ":" + item.version,
        ];
    }
    if (action === "forget")
      next.entries = next.entries.map((e) =>
        e.id === id ? { ...e, suppressed: true } : e,
      );
    next.memories =
      action === "confirm"
        ? next.memories.map((m) =>
            m.id === id ? { ...m, confirmation_state: "confirmed" } : m,
          )
        : next.memories.filter((m) => m.id !== id);
    localStorage.setItem(demoMemoryKey, JSON.stringify(next));
  },
  async restore(_table, id) {
    const next = await this.load();
    next.entries = next.entries.map((e) =>
      e.id === id ? { ...e, suppressed: false } : e,
    );
    localStorage.setItem(demoMemoryKey, JSON.stringify(next));
    await this.save(
      Object.fromEntries(next.entries.map((e) => [e.field, e.value])),
      next.analysis_enabled,
      next.version,
    );
  },
};
export function memoryProvider(): MemoryProvider {
  return demo ? demoProvider : new SupabaseMemoryProvider(requireClient());
}
export function usePersonalMemory() {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-memory", user],
    enabled: !!user,
    queryFn: () => memoryProvider().load(),
    refetchOnWindowFocus: false,
  });
}
