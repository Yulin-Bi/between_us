import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
type SourceRecord = {
  table: string;
  id: string;
  content: string;
  created_at: string;
};
export function MemorySourceRecords({
  memoryId,
  evidence,
}: {
  memoryId: string;
  evidence: {
    source_id: string;
    quote: string;
  }[];
}) {
  const { user } = useApp();
  useQuery<SourceRecord[]>({
    queryKey: ["memory-source-records", user, memoryId],
    enabled: false,
    staleTime: 0,
    gcTime: 0,
    queryFn: async () => {
      const { data, error } = await requireClient().rpc("get_memory_sources", {
        p_id: memoryId,
      });
      if (error) throw error;
      return data;
    },
  });
  return (
    <>
      {evidence.map((b) => (
        <blockquote key={b.source_id + b.quote}>{b.quote}</blockquote>
      ))}
    </>
  );
}
