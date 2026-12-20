import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { beijingDateKey, beijingDayRangeUtc } from "../../lib/date-groups";
import { fetchCalendarActiveDays } from "../../lib/calendar";
import { updateCalendarEvents } from "../reviews/calendar-cache";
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

export function memoSearchFilter(raw: string) {
  // Han-only keywords need no case folding, even in mixed-language notes.
  const operator = /^[\u3400-\u4dbf\u4e00-\u9fff]+$/u.test(raw) ? "like" : "ilike";
  return { operator, pattern: `%${raw.replace(/[\\%_]/g, "\\$&")}%` } as const;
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

// Mirror the list query until its authoritative refresh completes. The
// search pattern on the wire escapes LIKE metacharacters for literal matches.
function matchesList(key: readonly unknown[], item: PersonalItem) {
  const [, , kind, completed, date, keyword] = key;
  if (kind !== "all" && kind !== item.kind) return false;
  if (kind === "todo") {
    if (completed === "open" && item.completed_at !== null) return false;
    if (completed === "done" && item.completed_at === null) return false;
  }
  if (date && beijingDateKey(item.created_at) !== date &&
      !(kind === "todo" && item.due_at === date)) return false;
  return typeof keyword !== "string" || item.content.toLowerCase().includes(keyword.toLowerCase());
}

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
    queryFn: ({ signal }) =>
      fetchCalendarActiveDays(user, month, { source: kind }, signal),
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
          const { operator, pattern } = memoSearchFilter(searchQuery);
          request = request[operator]("content", pattern);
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
          request = request.lte("created_at", pageParam.created_at).or(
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
  const refresh = (includeCalendar = true) =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["personal-items", user] }),
      client.invalidateQueries({
        queryKey: ["personal-items-done-count", user],
      }),
      client.invalidateQueries({ queryKey: ["personal-items-days", user] }),
      client.invalidateQueries({ queryKey: ["due-todos", user] }),
      includeCalendar && client.invalidateQueries({ queryKey: ["life-calendar", user] }),
    ]);
  const refreshItem = async (id: string, includeCalendar = true) => {
    await refresh(includeCalendar);
    await client.invalidateQueries({ queryKey: ["personal-item", user, id] });
  };
  const updateLists = (id: string, change: PersonalItem | ((row: PersonalItem) => PersonalItem)) => {
    const lists = client.getQueriesData<InfiniteData<PersonalPage>>({
      queryKey: ["personal-items", user],
    });
    for (const [key, old] of lists) {
      if (!old?.pages.length) continue;
      if (typeof change !== "function" && !matchesList(key, change)) continue;
      const pages = old.pages.slice();
      const index = pages.findIndex((page) => page.items.some((row) => row.id === id));
      if (typeof change === "function") {
        // Absent edits have no known page position. Let the refetch place them.
        if (index < 0) continue;
        const page = pages[index];
        const items = page.items.flatMap((row) => {
          if (row.id !== id) return [row];
          const next = change(row);
          return matchesList(key, next) ? [next] : [];
        });
        pages[index] = { ...page, items };
      } else {
        // A late response or retry can already be present on an older page.
        if (index >= 0) continue;
        pages[0] = { ...pages[0], items: [change, ...pages[0].items] };
      }
      client.setQueryData(key, { ...old, pages });
    }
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
        const { data, error } = await forOwner(db, user, db
          .from("personal_items")
          // Conversion to a memo clears fields that only exist on a todo.
          .update(input.kind === "memo" ? { ...input, completed_at: null } : input)
          .eq("id", id)
          .eq("owner_id", user!)
          .eq("updated_at", expectedUpdatedAt)
          .select("id")
          .maybeSingle());
        if (error) throw Error("保存失败，草稿已保留，请重试。");
        if (!data) {
          void client.invalidateQueries({ queryKey: ["personal-item", user, id] });
          throw Error("记录已在别处修改或删除。请核对最新记录，当前草稿已保留。");
        }
      } else {
        const { error } = await forOwner(db, user, db.from("personal_items").insert({ ...input, id }));
        if (error?.code === "23505") {
          // The same ID may already have committed after a lost response.
          const saved = await forOwner(db, user, db.from("personal_items")
            .select("content,kind,due_at,repeat_rule")
            .eq("id", id)
            .eq("owner_id", user!)
            .single());
          if (saved.error || saved.data.content !== input.content ||
              saved.data.kind !== input.kind || saved.data.due_at !== input.due_at ||
              (saved.data.repeat_rule ?? null) !== input.repeat_rule)
            throw Error("保存状态不确定，请刷新后检查；草稿已保留。");
        } else if (error) throw Error("保存失败，草稿已保留，请重试。");
      }
      const nowIso = new Date().toISOString();
      if (expectedUpdatedAt) {
        updateLists(id, (it) => ({
          ...it,
          ...input,
          completed_at: input.kind === "memo" ? null : it.completed_at,
          updated_at: nowIso,
        }));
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
        updateLists(id, created);
      }
      void refreshItem(id);
    },
    toggleCompleted: (id: string, previous: string | null) => {
      // Capture the session when tapped, before waiting for the previous toggle.
      const active = sessionGuard(user);
      if (!active()) return Promise.reject(Error("账号已切换，请重新操作。"));
      const nextCompleted = previous ? null : new Date().toISOString();
      const nowIso = new Date().toISOString();

      // Animate the checkbox now. Keep reminders until the server confirms.
      const prevPersonal = client.getQueriesData<InfiniteData<PersonalPage>>({
        queryKey: ["personal-items", user],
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
      // 异步调用原子 RPC `toggle_personal_todo`（若为重复待办首次勾选完成，将原子生成下一次待办）
      return enqueueItemToggle(user + "/" + id, async (): Promise<{ spawned: PersonalItem | null }> => {
        if (!active()) throw Error("账号已切换，请重新操作。");
        let spawned: PersonalItem | null;
        try {
          const db = requireClient();
          const { data, error } = await forOwner(db, user, db.rpc("toggle_personal_todo", {
            p_item_id: id,
            p_done: !previous,
          }));
          if (error) throw error;
          const result = toggleRpcResultSchema.parse(data);
          if (result.item.id !== id) throw Error("待办已变化。");
          spawned = result.spawned ?? null;
          const completed = result.item.completed_at;
          if (completed) {
            client.setQueriesData<Array<{ id: string }>>(
              { queryKey: ["due-todos", user] },
              (old) => old?.filter((d) => d.id !== id),
            );
          }
          updateCalendarEvents(client, user, (event) =>
            event.kind === "todo" && event.id === id
              ? { ...event, completed_at: completed }
              : event,
          );
        } catch {
          if (active()) {
            // Never put back the whole list: other rows can change in flight.
            for (const [k, cached] of prevPersonal) {
              const before = cached?.pages.flatMap((p) => p.items).find((it) => it.id === id);
              if (!before) continue;
              client.setQueryData<InfiniteData<PersonalPage>>(k, (live) => live && ({
                ...live,
                pages: live.pages.map((page) => ({
                  ...page,
                  items: page.items.map((it) =>
                    it.id === id && it.updated_at === nowIso && it.completed_at === nextCompleted
                      ? { ...it, completed_at: before.completed_at, updated_at: before.updated_at }
                      : it,
                  ),
                })),
              }));
            }
            void refreshItem(id);
          }
          throw Error("更新失败，已恢复原状态，请重试。");
        }
        if (spawned) updateLists(spawned.id, spawned);
        // A plain toggle changes no date or marker. Avoid replaying every
        // loaded day page unless a new occurrence was actually created.
        void refreshItem(id, !!spawned);
        return { spawned };
      });
    },
    remove: async (id: string) => {
      const db = requireClient();
      const { error } = await forOwner(db, user, db.from("personal_items")
        .delete()
        .eq("id", id)
        .eq("owner_id", user!));
      if (error) throw Error("删除失败，请重试。");
      // Only evict a confirmed deletion. A failure must not roll back other edits.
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
      updateCalendarEvents(client, user, (event) =>
        (event.kind === "memo" || event.kind === "todo") && event.id === id
          ? null
          : event,
      );
      client.removeQueries({ queryKey: ["personal-item", user, id] });

      void refresh();
    },
  };
}
