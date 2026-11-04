import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { useApp } from "../../app/provider";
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
  useQueryClient();
  const key = ["notes", user, id];
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
  const query = useQuery({
    queryKey: key,
    enabled: false,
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
    notes: data.notes.filter((n) => n.relationship_id === id),
    loading: query.isLoading,
    error: query.error,
    save: async (input: unknown, noteId?: string) => {
      const value = noteInput.parse(input);
      {
        update(saveNote(data, id, value, noteId));
        return;
      }
    },
    remove: async (noteId: string) => {
      {
        update({
          ...data,
          notes: data.notes.filter(
            (n) => n.id !== noteId || n.relationship_id !== id,
          ),
        });
        return;
      }
    },
  };
}
