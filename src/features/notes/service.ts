import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import {
  beijingDateKey,
  beijingDayRangeUtc,
  beijingMonthRangeUtc,
} from "../../lib/date-groups";
import { noteInput } from "../../lib/domain";
export class NoteConflictError extends Error {}
const noteColumns = "id,relationship_id,content,mood,created_at,revision";
const schema = z.array(
  noteInput.extend({
    content: z.string(),
    id: z.uuid(),
    relationship_id: z.uuid(),
    revision: z.coerce.number().int().positive(),
    created_at: z.string(),
  }),
);
type NoteCursor = { created_at: string; id: string } | undefined;
const NOTE_PAGE_SIZE = 15;
export function useNoteActiveDays(
  id: string,
  month: string,
  enabled: boolean,
) {
  const { user } = useApp();
  const validId =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  return useQuery({
    queryKey: ["notes-days", user, id, month],
    enabled: !!user && validId && enabled && !!month,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { start, end } = beijingMonthRangeUtc(month);
      const { data, error } = await requireClient()
        .from("private_notes")
        .select("created_at")
        .eq("relationship_id", id)
        .eq("owner_id", user!)
        .gte("created_at", start)
        .lt("created_at", end);
      if (error) throw Error("情绪记录日期读取失败，请重试。");
      return new Set((data ?? []).map((r) => beijingDateKey(r.created_at)));
    },
  });
}

export function useNotes(id: string, selectedDate?: string) {
  const { user } = useApp();
  const client = useQueryClient();
  const baseKey = ["notes", user, id];
  const key = ["notes", user, id, selectedDate ?? ""];
  const refresh = () =>
    Promise.all([
      client.invalidateQueries({ queryKey: baseKey }),
      client.invalidateQueries({ queryKey: ["notes-days", user, id] }),
      client.invalidateQueries({ queryKey: ["life-calendar", user] }),
      client.invalidateQueries({ queryKey: ["space-summary", user] }),
    ]);
  const validId =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const query = useInfiniteQuery({
    queryKey: key,
    enabled: !!user && validId,
    initialPageParam: undefined as NoteCursor,
    queryFn: async ({ pageParam }) => {
      let req = requireClient()
        .from("private_notes")
        .select(noteColumns)
        .eq("relationship_id", id)
        .eq("owner_id", user!)
        .order("created_at", { ascending: false })
        .order("id", { ascending: false })
        .limit(NOTE_PAGE_SIZE + 1);
      if (selectedDate) {
        const { start, end } = beijingDayRangeUtc(selectedDate);
        req = req.gte("created_at", start).lt("created_at", end);
      }
      if (pageParam) {
        req = req.or(
          `created_at.lt.${pageParam.created_at},and(created_at.eq.${pageParam.created_at},id.lt.${pageParam.id})`,
        );
      }
      const { data, error } = await req;
      if (error) throw Error("笔记读取失败");
      const rows = schema.parse(data);
      const items = rows.slice(0, NOTE_PAGE_SIZE);
      const last = items[items.length - 1];
      return {
        items,
        next:
          rows.length > NOTE_PAGE_SIZE && last
            ? { created_at: last.created_at, id: last.id }
            : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
  });
  return {
    notes: query.data?.pages.flatMap((page) => page.items) ?? [],
    loading: query.isLoading,
    error: query.error,
    hasNextPage: query.hasNextPage,
    isFetchingNextPage: query.isFetchingNextPage,
    fetchNextPage: query.fetchNextPage,
    save: async (input: unknown, edit?: { id: string; revision: number }) => {
      const value = noteInput.parse(input);
      const db = requireClient();
      const nowIso = new Date().toISOString();
      type NoteRow = z.infer<typeof schema>[number];
      type NotePage = { items: NoteRow[]; next: NoteCursor };
      if (edit) {
        const { data, error } = await db
          .from("private_notes")
          .update({ ...value, updated_at: nowIso })
          .eq("id", edit.id)
          .eq("revision", edit.revision)
          .eq("relationship_id", id)
          .eq("owner_id", user!)
          .select(noteColumns)
          .maybeSingle();
        if (error) throw Error("保存失败");
        if (!data) {
          void refresh();
          throw new NoteConflictError("这条记录已在别处修改或删除。草稿已保留，请核对最新记录后再编辑。");
        }
        const saved = schema.element.parse(data);
        client.setQueriesData<InfiniteData<NotePage>>(
          { queryKey: baseKey },
          (old) =>
            old
              ? {
                  ...old,
                  pages: old.pages.map((p) => ({
                    ...p,
                    items: p.items.map((n) =>
                      n.id === edit.id ? saved : n,
                    ),
                  })),
                }
              : old,
        );
        void refresh();
        return saved.revision;
      } else {
        const { data, error } = await db
          .from("private_notes")
          .insert({ ...value, relationship_id: id })
          .select(noteColumns)
          .single();
        if (error) throw Error("保存失败");
        if (data) {
          const created = schema.element.parse(data);
          client.setQueriesData<InfiniteData<NotePage>>(
            {
              queryKey: baseKey,
              predicate: ({ queryKey }) => !queryKey[3] ||
                queryKey[3] === beijingDateKey(created.created_at),
            },
            (old) =>
              old && old.pages.length > 0
                ? {
                    ...old,
                    pages: [
                      { ...old.pages[0], items: [created, ...old.pages[0].items] },
                      ...old.pages.slice(1),
                    ],
                  }
                : old,
          );
        }
      }
      void refresh();
    },
    remove: async (noteId: string) => {
      type NoteRow = z.infer<typeof schema>[number];
      type NotePage = { items: NoteRow[]; next: NoteCursor };
      const prevNotes = client.getQueriesData<InfiniteData<NotePage>>({
        queryKey: baseKey,
      });
      const prevCal = client.getQueriesData<Array<{ id: string }>>({
        queryKey: ["life-calendar", user],
      });

      // 0ms 乐观移除情绪记录
      client.setQueriesData<InfiniteData<NotePage>>(
        { queryKey: baseKey },
        (old) =>
          old
            ? {
                ...old,
                pages: old.pages.map((p) => ({
                  ...p,
                  items: p.items.filter((n) => n.id !== noteId),
                })),
              }
            : old,
      );
      client.setQueriesData<Array<{ id: string }>>(
        { queryKey: ["life-calendar", user] },
        (old) => (old ? old.filter((ev) => ev.id !== "note-" + noteId) : old),
      );

      const { error } = await requireClient()
        .from("private_notes")
        .delete()
        .eq("id", noteId)
        .eq("relationship_id", id)
        .eq("owner_id", user!);
      if (error) {
        for (const [k, data] of prevNotes) client.setQueryData(k, data);
        for (const [k, data] of prevCal) client.setQueryData(k, data);
        throw Error("删除失败");
      }
      void refresh();
    },
  };
}
