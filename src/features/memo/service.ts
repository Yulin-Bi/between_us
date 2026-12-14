import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { forOwner, isCurrentUser } from "../../lib/session-boundary";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import {
  beijingDateKey,
  beijingDayRangeUtc,
  beijingMonthRangeUtc,
} from "../../lib/date-groups";
import { recordContent } from "../../lib/record-content";
export type RepeatRule = "daily" | "weekly" | null;

export const personalInput = z
  .object({
    kind: z.enum(["memo", "todo"]),
    content: recordContent,
    due_at: z
      .string()
      .regex(/^\d{4}-\d{2}-\d{2}$/)
      .nullable(),
    repeat_rule: z.enum(["daily", "weekly"]).nullable().optional(),
  })
  .refine((v) => v.kind === "todo" || (!v.due_at && !v.repeat_rule));

const itemSchema = z.object({
  id: z.uuid(),
  kind: z.enum(["memo", "todo"]),
  content: z.string(),
  due_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  repeat_rule: z.enum(["daily", "weekly"]).nullable().optional().default(null),
  ai_opt_in: z.literal(false),
  created_at: z.string(),
  updated_at: z.string(),
});

const toggleRpcResultSchema = z.object({
  item: itemSchema,
  spawned: itemSchema.nullable().optional(),
});

function escapeIlikePattern(raw: string): string {
  return raw.replace(/[\\%_]/g, "\\$&");
}
export type PersonalItem = z.infer<typeof itemSchema>;
export type PersonalInput = z.infer<typeof personalInput>;
type Cursor =
  | {
      created_at: string;
      id: string;
    }
  | undefined;
type PersonalPage = {
  items: PersonalItem[];
  next: Cursor;
};

// 按条串行化快速连续切换，避免快点「勾上→取消→勾上」时并发写竞态乱序
const toggleQueues = new Map<string, Promise<unknown>>();
function enqueueItemToggle<T>(id: string, task: () => Promise<T>): Promise<T> {
  const prev = toggleQueues.get(id) ?? Promise.resolve();
  const next = prev.catch(() => {}).then(task);
  const cleanup = next.catch(() => undefined).finally(() => {
    if (toggleQueues.get(id) === cleanup) toggleQueues.delete(id);
  });
  toggleQueues.set(id, cleanup);
  return next;
}
const pageSize = 20;
export function usePersonalItem(id?: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-item", user, id],
    enabled: !!id,
    queryFn: async () => {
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
export type PersonalItemsOptions = {
  completed?: "open" | "done" | "all";
  selectedDate?: string;
  searchQuery?: string;
  enabled?: boolean;
};

export function useCompletedTodoCount(selectedDate?: string) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-items-done-count", user, selectedDate ?? ""],
    enabled: !!user,
    queryFn: async () => {
      let req = requireClient()
        .from("personal_items")
        .select("id", { count: "exact", head: true })
        .eq("owner_id", user!)
        .eq("kind", "todo")
        .not("completed_at", "is", null);
      if (selectedDate) {
        const { start, end } = beijingDayRangeUtc(selectedDate);
        req = req.or(
          `and(created_at.gte.${start},created_at.lt.${end}),due_at.eq.${selectedDate}`,
        );
      }
      const { count, error } = await req;
      if (error) return 0;
      return count ?? 0;
    },
  });
}

export function usePersonalActiveDays(
  kind: "memo" | "todo",
  month: string,
  enabled: boolean,
) {
  const { user } = useApp();
  return useQuery({
    queryKey: ["personal-items-days", user, kind, month],
    enabled: !!user && enabled && !!month,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { start, end } = beijingMonthRangeUtc(month);
      const days = new Set<string>();
      const first = month + "-01";
      const next = new Date(Date.parse(first + "T00:00:00Z") + 32 * 86400000)
        .toISOString().slice(0, 7) + "-01";
      for (let offset = 0; ; offset += 500) {
        let req = requireClient()
          .from("personal_items")
          .select("created_at,due_at")
          .eq("owner_id", user!)
          .eq("kind", kind)
          .order("created_at")
          .order("id")
          .range(offset, offset + 499);
        if (kind === "todo") {
          req = req.or(
            `and(created_at.gte.${start},created_at.lt.${end}),and(due_at.gte.${first},due_at.lt.${next})`,
          );
        } else {
          req = req.gte("created_at", start).lt("created_at", end);
        }
        const { data, error } = await req;
        if (error) throw Error("备忘日期读取失败，请重试。");
        for (const row of data ?? []) {
          const createdKey = beijingDateKey(row.created_at);
          if (createdKey.startsWith(month)) days.add(createdKey);
          if (kind === "todo" && row.due_at?.startsWith(month)) days.add(row.due_at);
        }
        if (!data || data.length < 500) break;
      }
      return days;
    },
  });
}

export function usePersonalItems(
  filter: "all" | "memo" | "todo",
  options?: PersonalItemsOptions,
) {
  const { user } = useApp();
  const client = useQueryClient();
  const completed = options?.completed ?? "all";
  const selectedDate = options?.selectedDate;
  const searchQuery = options?.searchQuery?.trim() ?? "";
  const enabled = options?.enabled ?? true;
  const query = useInfiniteQuery({
    queryKey: [
      "personal-items",
      user,
      filter,
      completed,
      selectedDate ?? "",
      searchQuery,
    ],
    enabled: !!user && enabled,
    initialPageParam: undefined as Cursor,
    queryFn: async ({ pageParam }) => {
      let items: PersonalItem[];
      {
        let request = requireClient()
          .from("personal_items")
          .select(
            "id,kind,content,due_at,completed_at,repeat_rule,ai_opt_in,created_at,updated_at",
          )
          .eq("owner_id", user!)
          .order("created_at", { ascending: false })
          .order("id", { ascending: false })
          .limit(pageSize + 1);
        if (filter !== "all") request = request.eq("kind", filter);
        if (filter === "todo" && completed === "open")
          request = request.is("completed_at", null);
        else if (filter === "todo" && completed === "done")
          request = request.not("completed_at", "is", null);
        if (searchQuery) {
          request = request.ilike(
            "content",
            `%${escapeIlikePattern(searchQuery)}%`,
          );
        }
        if (selectedDate) {
          const { start, end } = beijingDayRangeUtc(selectedDate);
          if (filter === "todo") {
            request = request.or(
              `and(created_at.gte.${start},created_at.lt.${end}),due_at.eq.${selectedDate}`,
            );
          } else {
            request = request.gte("created_at", start).lt("created_at", end);
          }
        }
        if (pageParam) {
          request = request.or(
            `created_at.lt.${pageParam.created_at},and(created_at.eq.${pageParam.created_at},id.lt.${pageParam.id})`,
          );
        }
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
    Promise.all([
      client.invalidateQueries({ queryKey: ["personal-items", user] }),
      client.invalidateQueries({
        queryKey: ["personal-items-done-count", user],
      }),
      client.invalidateQueries({ queryKey: ["personal-items-days", user] }),
      client.invalidateQueries({ queryKey: ["due-todos", user] }),
      client.invalidateQueries({ queryKey: ["life-calendar", user] }),
    ]);
  const refreshItem = async (id: string) => {
    await refresh();
    await client.invalidateQueries({ queryKey: ["personal-item", user, id] });
  };
  return {
    ...query,
    items: query.data?.pages.flatMap((page) => page.items) ?? [],
    save: async (value: PersonalInput, id: string, expectedUpdatedAt?: string) => {
      const parsed = personalInput.parse(value);
      const input = {
        kind: parsed.kind,
        content: parsed.content,
        due_at: parsed.kind === "todo" ? parsed.due_at : null,
        repeat_rule: parsed.kind === "todo" ? (parsed.repeat_rule ?? null) : null,
      };
      const db = requireClient();
      if (expectedUpdatedAt) {
        const { data, error } = await db
          .from("personal_items")
          // Conversion to a memo clears fields that only exist on a todo.
          .update(input.kind === "memo" ? { ...input, completed_at: null } : input)
          .eq("id", id)
          .eq("owner_id", user!)
          .eq("updated_at", expectedUpdatedAt)
          .select("id")
          .maybeSingle();
        if (error) throw Error("保存失败，草稿已保留，请重试。");
        if (!data) throw Error("记录已在别处修改，请核对最新记录。当前草稿已保留。");
      } else {
        const { error } = await forOwner(db, user, db.from("personal_items").insert({ ...input, id }));
        if (error?.code === "23505") {
          // The same ID may already have committed after a lost response.
          const saved = await db.from("personal_items")
            .select("content,kind,due_at,repeat_rule")
            .eq("id", id)
            .eq("owner_id", user!)
            .single();
          if (saved.error || saved.data.content !== input.content ||
              saved.data.kind !== input.kind || saved.data.due_at !== input.due_at ||
              (saved.data.repeat_rule ?? null) !== input.repeat_rule)
            throw Error("保存状态不确定，请刷新后检查；草稿已保留。");
        } else if (error) throw Error("保存失败，草稿已保留，请重试。");
      }
      const nowIso = new Date().toISOString();
      if (expectedUpdatedAt) {
        client.setQueriesData<InfiniteData<PersonalPage>>(
          { queryKey: ["personal-items", user] },
          (old) =>
            old
              ? {
                  ...old,
                  pages: old.pages.map((p) => ({
                    ...p,
                    items: p.items.map((it) =>
                      it.id === id
                        ? {
                            ...it,
                            ...input,
                            completed_at:
                              input.kind === "memo" ? null : it.completed_at,
                            updated_at: nowIso,
                          }
                        : it,
                    ),
                  })),
                }
              : old,
        );
      } else {
        const created: PersonalItem = {
          id,
          kind: input.kind,
          content: input.content,
          due_at: input.due_at,
          completed_at: null,
          repeat_rule: input.repeat_rule,
          ai_opt_in: false,
          created_at: nowIso,
          updated_at: nowIso,
        };
        client.setQueriesData<InfiniteData<PersonalPage>>(
          { queryKey: ["personal-items", user] },
          (old) => {
            if (!old || old.pages.length === 0) return old;
            return {
              ...old,
              pages: [
                {
                  ...old.pages[0],
                  items: [
                    created,
                    ...old.pages[0].items.filter((it) => it.id !== id),
                  ],
                },
                ...old.pages.slice(1),
              ],
            };
          },
        );
      }
      void refreshItem(id);
    },
    toggleCompleted: (id: string, previous: string | null) => {
      const nextCompleted = previous ? null : new Date().toISOString();
      const nowIso = new Date().toISOString();

      // 0ms 乐观更新本地所有相关查询缓存（待办列表 / 截止提醒 / 生活日历），立即触发弹簧动效
      const prevPersonal = client.getQueriesData<InfiniteData<PersonalPage>>({
        queryKey: ["personal-items", user],
      });
      const prevDue = client.getQueriesData<Array<{ id: string }>>({
        queryKey: ["due-todos", user],
      });
      const prevCal = client.getQueriesData<
        Array<{ id: string; rawId?: string; done?: boolean; completed_at?: string | null }>
      >({
        queryKey: ["life-calendar", user],
      });

      client.setQueriesData<InfiniteData<PersonalPage>>(
        { queryKey: ["personal-items", user] },
        (old) => {
          if (!old) return old;
          return {
            ...old,
            pages: old.pages.map((p) => ({
              ...p,
              items: p.items.map((it) =>
                it.id === id
                  ? { ...it, completed_at: nextCompleted, updated_at: nowIso }
                  : it,
              ),
            })),
          };
        },
      );
      if (nextCompleted) {
        client.setQueriesData<Array<{ id: string }>>(
          { queryKey: ["due-todos", user] },
          (old) => (old ? old.filter((d) => d.id !== id) : old),
        );
      }
      client.setQueriesData<
        Array<{ id: string; rawId?: string; done?: boolean; completed_at?: string | null }>
      >({ queryKey: ["life-calendar", user] }, (old) =>
        old
          ? old.map((ev) =>
              ev.rawId === id || ev.id === "item-" + id
                ? { ...ev, done: !!nextCompleted, completed_at: nextCompleted }
                : ev,
            )
          : old,
      );

      // 异步调用原子 RPC `toggle_personal_todo`（若为重复待办首次勾选完成，将原子生成下一次待办）
      return enqueueItemToggle(user + "/" + id, async (): Promise<{ spawned: PersonalItem | null }> => {
        let spawned: PersonalItem | null;
        try {
          const db = requireClient();
          const { data, error } = await forOwner(db, user, db.rpc("toggle_personal_todo", {
            p_item_id: id,
            p_done: !previous,
          }));
          if (error) throw error;
          spawned = toggleRpcResultSchema.parse(data).spawned ?? null;
        } catch {
          if (isCurrentUser(user)) {
            for (const [k, cached] of prevPersonal) client.setQueryData(k, cached);
            for (const [k, cached] of prevDue) client.setQueryData(k, cached);
            for (const [k, cached] of prevCal) client.setQueryData(k, cached);
            void refreshItem(id);
          }
          throw Error("更新失败，已恢复原状态，请重试。");
        }
        if (spawned) {
          client.setQueriesData<InfiniteData<PersonalPage>>(
            { queryKey: ["personal-items", user] },
            (old) => {
              if (!old || old.pages.length === 0) return old;
              return {
                ...old,
                pages: [
                  {
                    ...old.pages[0],
                    items: [
                      spawned,
                      ...old.pages[0].items.filter((it) => it.id !== spawned.id),
                    ],
                  },
                  ...old.pages.slice(1),
                ],
              };
            },
          );
        }
        // 后台静默刷新派生缓存（不阻塞当前交互）
        void refreshItem(id);
        return { spawned };
      });
    },
    remove: async (id: string) => {
      const prevPersonal = client.getQueriesData<InfiniteData<PersonalPage>>({
        queryKey: ["personal-items", user],
      });
      const prevDue = client.getQueriesData<Array<{ id: string }>>({
        queryKey: ["due-todos", user],
      });
      const prevCal = client.getQueriesData<Array<{ id: string; rawId?: string }>>({
        queryKey: ["life-calendar", user],
      });

      // 0ms 乐观移除，确认后卡片立即消失
      client.setQueriesData<InfiniteData<PersonalPage>>(
        { queryKey: ["personal-items", user] },
        (old) => {
          if (!old) return old;
          return {
            ...old,
            pages: old.pages.map((p) => ({
              ...p,
              items: p.items.filter((it) => it.id !== id),
            })),
          };
        },
      );
      client.setQueriesData<Array<{ id: string }>>(
        { queryKey: ["due-todos", user] },
        (old) => (old ? old.filter((d) => d.id !== id) : old),
      );
      client.setQueriesData<Array<{ id: string; rawId?: string }>>(
        { queryKey: ["life-calendar", user] },
        (old) =>
          old
            ? old.filter((ev) => ev.rawId !== id && ev.id !== "item-" + id)
            : old,
      );
      client.removeQueries({ queryKey: ["personal-item", user, id] });

      const { error } = await requireClient()
        .from("personal_items")
        .delete()
        .eq("id", id)
        .eq("owner_id", user!);
      if (error) {
        for (const [k, data] of prevPersonal) client.setQueryData(k, data);
        for (const [k, data] of prevDue) client.setQueryData(k, data);
        for (const [k, data] of prevCal) client.setQueryData(k, data);
        throw Error("删除失败，请重试。");
      }
      void refresh();
    },
  };
}
