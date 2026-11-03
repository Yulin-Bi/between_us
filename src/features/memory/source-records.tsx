import { useQuery } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { portraitUpdatedDate } from "./portrait-model";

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
  evidence: { source_id: string; quote: string }[];
}) {
  const { user } = useApp();
  const query = useQuery<SourceRecord[]>({
    queryKey: ["memory-source-records", user, memoryId],
    enabled: !!user && !demo,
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
  if (demo)
    return (
      <>
        {evidence.map((b) => (
          <blockquote key={b.source_id + b.quote}>{b.quote}</blockquote>
        ))}
      </>
    );
  if (query.isPending)
    return (
      <p className="memory-detail-note" role="status">
        正在读取来源…
      </p>
    );
  if (query.isError)
    return (
      <div className="memory-error" role="alert">
        <p>来源已更新或暂时无法读取，请重试。</p>
        <Button variant="ghost" onClick={() => void query.refetch()}>
          重新读取来源
        </Button>
      </div>
    );
  return query.data.length ? (
    <div className="memory-source-records">
      {query.data.map((record, index) => (
        <article key={record.table + record.id}>
          <div className="memory-source-record-meta">
            <span>记录 {String(index + 1).padStart(2, "0")}</span>
            <time dateTime={record.created_at}>
              {portraitUpdatedDate(record.created_at)}
            </time>
          </div>
          <p>{record.content}</p>
        </article>
      ))}
    </div>
  ) : (
    <p className="memory-detail-note">这条记忆目前没有可展示的来源正文。</p>
  );
}
