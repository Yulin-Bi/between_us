import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
import { demo } from "../../lib/client";
import { requireClient } from "../../lib/api";
import { noteInput } from "../../lib/domain";
import { saveNote } from "../demo/service";
const schema = z.array(
  noteInput.extend({
    content: z.string(),
    id: z.uuid(),
    relationship_id: z.uuid(),
    created_at: z.string(),
  }),
);
export function useNotes(id: string) {
  const { data, update, user } = useApp();
  const client = useQueryClient();
  const key = ["notes", user, id];
  const refresh = () =>
    Promise.all([
      client.invalidateQueries({ queryKey: key }),
      client.invalidateQueries({
        queryKey: ["emotion-count", user, id],
        refetchType: "all",
      }),
    ]);
  const validId =
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const query = useQuery({
    queryKey: key,
    enabled: !demo && !!user && validId,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("private_notes")
        .select("id,relationship_id,content,mood,created_at")
        .eq("relationship_id", id)
        .eq("owner_id", user!)
        .order("created_at", { ascending: false });
      if (error) throw Error("笔记读取失败");
      return schema.parse(data);
    },
  });
  return {
    notes: demo
      ? data.notes.filter((n) => n.relationship_id === id)
      : (query.data ?? []),
    loading: query.isLoading,
    error: query.error,
    save: async (input: unknown, noteId?: string) => {
      const value = noteInput.parse(input);
      if (demo) {
        update(saveNote(data, id, value, noteId));
        return;
      }
      const db = requireClient();
      const { error } = noteId
        ? await db
            .from("private_notes")
            .update({ ...value, updated_at: new Date().toISOString() })
            .eq("id", noteId)
            .eq("relationship_id", id)
            .eq("owner_id", user!)
        : await db
            .from("private_notes")
            .insert({ ...value, relationship_id: id });
      if (error) throw Error("保存失败");
      await refresh();
    },
    remove: async (noteId: string) => {
      if (demo) {
        update({
          ...data,
          notes: data.notes.filter(
            (n) => n.id !== noteId || n.relationship_id !== id,
          ),
        });
        return;
      }
      const { error } = await requireClient()
        .from("private_notes")
        .delete()
        .eq("id", noteId)
        .eq("relationship_id", id)
        .eq("owner_id", user!);
      if (error) throw Error("删除失败");
      await refresh();
    },
  };
}
