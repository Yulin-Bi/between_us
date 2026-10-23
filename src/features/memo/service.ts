import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient } from "../../lib/api";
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
type Cursor = { created_at: string; id: string } | undefined;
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
      if (demo) return loadDemoItems().find((item) => item.id === id) ?? null;
      const { data, error } = await requireClient()
        .from("personal_items")
        .select("*")
        .eq("id", id!)
        .eq("owner_id", user!)
        .maybeSingle();
      if (error) throw Error("记录读取失败");
      return data ? itemSchema.parse(data) : null;
    },
  });
}
export function usePersonalItems(filter: "all" | "memo" | "todo") {
  const { user } = useApp();
  const client = useQueryClient();
  const query = useInfiniteQuery({
    queryKey: ["personal-items", user, filter],
    enabled: demo || !!user,
    initialPageParam: undefined as Cursor,
    queryFn: async ({ pageParam }) => {
      let items: PersonalItem[];
      if (demo) {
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
      } else {
        let request = requireClient()
          .from("personal_items")
          .select(
            "id,kind,content,due_at,completed_at,ai_opt_in,created_at,updated_at",
          )
          .eq("owner_id", user!)
          .order("created_at", { ascending: false })
          .order("id", { ascending: false })
          .limit(pageSize + 1);
        if (filter !== "all") request = request.eq("kind", filter);
        if (pageParam)
          request = request.or(
            `created_at.lt.${pageParam.created_at},and(created_at.eq.${pageParam.created_at},id.lt.${pageParam.id})`,
          );
        const { data, error } = await request;
        if (error) throw Error("个人备忘读取失败，请检查网络及数据库迁移。");
        items = z.array(itemSchema).parse(data);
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
      if (demo) {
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
      } else {
        const db = requireClient();
        const result = existing
          ? await db
              .from("personal_items")
              .update(input)
              .eq("id", id)
              .eq("owner_id", user!)
              .select("id")
              .single()
          : await db
              .from("personal_items")
              .insert({ ...input, id })
              .select("id")
              .single();
        if (result.error) {
          // A retry after an uncertain insert must not create a second copy.
          if (!existing && result.error.code === "23505") {
            const saved = await db
              .from("personal_items")
              .select("content,kind,due_at,completed_at")
              .eq("id", id)
              .eq("owner_id", user!)
              .single();
            if (
              saved.error ||
              saved.data.content !== input.content ||
              saved.data.kind !== input.kind ||
              saved.data.due_at !== input.due_at ||
              saved.data.completed_at !== input.completed_at
            )
              throw Error("保存状态不确定，请刷新后检查；草稿已保留。");
          } else throw Error("保存失败，草稿已保留，请重试。");
        }
      }
      await refresh();
      await client.invalidateQueries({ queryKey: ["personal-item", user, id] });
    },
    remove: async (id: string) => {
      if (demo)
        localStorage.setItem(
          memoStorageKey,
          JSON.stringify(loadDemoItems().filter((item) => item.id !== id)),
        );
      else {
        const { error } = await requireClient()
          .from("personal_items")
          .delete()
          .eq("id", id)
          .eq("owner_id", user!);
        if (error) throw Error("删除失败，请重试。");
      }
      await refresh();
      client.removeQueries({ queryKey: ["personal-item", user, id] });
    },
  };
}
