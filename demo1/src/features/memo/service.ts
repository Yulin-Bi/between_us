import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { recordContent } from "../../lib/record-content";
export const personalInput = z
  .object({
    kind: z.enum(["memo", "todo"]),
    content: recordContent,
    due_at: z
      .string()
      .regex(/^\d{4}-\d{2}-\d{2}$/)
      .nullable(),
    completed_at: z.string().nullable(),
  })
  .refine((v) => v.kind === "todo" || (!v.due_at && !v.completed_at));
const itemSchema = z.object({
  id: z.uuid(),
  kind: z.enum(["memo", "todo"]),
  content: z.string(),
  due_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  ai_opt_in: z.literal(false),
  created_at: z.string(),
  updated_at: z.string(),
});
export type PersonalItem = z.infer<typeof itemSchema>;
export type PersonalInput = z.infer<typeof personalInput>;
export const memoStorageKey = "between-demo-personal-items-v1";
type Cursor =
  | {
      created_at: string;
      id: string;
    }
  | undefined;
const pageSize = 20;
function loadDemoItems() {
  const raw = localStorage.getItem(memoStorageKey);
  return raw ? z.array(itemSchema).parse(JSON.parse(raw)) : [];
}
export function usePersonalItem(id?: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-item", user, id],
    enabled: !!id,
    queryFn: async () => {
      return loadDemoItems().find((item) => item.id === id) ?? null;
    },
  });
}
export function usePersonalItems(filter: "all" | "memo" | "todo") {
  const { user } = useApp();
  const client = useQueryClient();
  const query = useInfiniteQuery({
    queryKey: ["personal-items", user, filter],
    enabled: true,
    initialPageParam: undefined as Cursor,
    queryFn: async ({ pageParam }) => {
      let items: PersonalItem[];
      {
        items = loadDemoItems()
          .filter((item) => filter === "all" || item.kind === filter)
          .sort(
            (a, b) =>
              b.created_at.localeCompare(a.created_at) ||
              b.id.localeCompare(a.id),
          );
        if (pageParam)
          items = items.filter(
            (item) =>
              item.created_at < pageParam.created_at ||
              (item.created_at === pageParam.created_at &&
                item.id < pageParam.id),
          );
        items = items.slice(0, pageSize + 1);
      }
      const visible = items.slice(0, pageSize);
      return {
        items: visible,
        next:
          items.length > pageSize
            ? {
                created_at: visible[visible.length - 1].created_at,
                id: visible[visible.length - 1].id,
              }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
  const refresh = () =>
    client.invalidateQueries({ queryKey: ["personal-items", user] });
  return {
    ...query,
    items: query.data?.pages.flatMap((page) => page.items) ?? [],
    save: async (value: PersonalInput, id: string, existing: boolean) => {
      const input = personalInput.parse(value);
      {
        const items = loadDemoItems();
        const old = items.find((item) => item.id === id);
        if (existing && !old) throw Error("记录已不存在，请刷新。");
        const now = new Date().toISOString();
        const item: PersonalItem = {
          ...input,
          id,
          created_at: old?.created_at ?? now,
          updated_at: now,
          ai_opt_in: false,
        };
        localStorage.setItem(
          memoStorageKey,
          JSON.stringify([item, ...items.filter((item) => item.id !== id)]),
        );
      }
      await refresh();
      await client.invalidateQueries({ queryKey: ["personal-item", user, id] });
    },
    remove: async (id: string) => {
      localStorage.setItem(
        memoStorageKey,
        JSON.stringify(loadDemoItems().filter((item) => item.id !== id)),
      );
      await refresh();
      client.removeQueries({ queryKey: ["personal-item", user, id] });
    },
  };
}
