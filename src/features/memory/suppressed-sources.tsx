import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { useConfirm } from "../../components/confirmation";
import { ownedRpc } from "../../lib/api";
import { sessionGuard } from "../../lib/session-boundary";
export function SuppressedSources({
  relationshipId,
}: {
  relationshipId?: string;
}) {
  const { user } = useApp(),
    cache = useQueryClient(),
    confirm = useConfirm();
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const query = useQuery<
    {
      table: string;
      id: string;
      label: string;
    }[]
  >({
    queryKey: ["memory-suppressed", user, relationshipId],
    enabled: !!user,
    queryFn: async () => {
      const r = await ownedRpc(user, "memory_suppressed_sources", {
        p_relationship: relationshipId ?? null,
      });
      if (r.error) throw r.error;
      return r.data;
    },
  });
  return (
    <>
      {!!query.data?.length && (
        <details className="memory-status">
          <summary>已停止记忆的来源</summary>
          {query.data.map((s) => (
            <div key={s.table + s.id}>
              <p>{s.label}</p>
              <button
                className="text-action"
                disabled={busy}
                onClick={async () => {
                  const current = sessionGuard(user);
                  if (
                    !(await confirm(
                      "重新允许从这条来源分析；仍需当前授权。",
                      "恢复记忆来源？",
                    )) || !current()
                  )
                    return;
                  setBusy(true);
                  setError("");
                  try {
                    const r = await ownedRpc(
                      user,
                      "restore_memory_source",
                      { p_table: s.table, p_source: s.id },
                    );
                    if (r.error) throw r.error;
                    await Promise.all([
                      cache.invalidateQueries({
                        queryKey: ["memory-suppressed"],
                      }),
                      cache.invalidateQueries({
                        queryKey: ["personal-memory"],
                      }),
                      cache.invalidateQueries({ queryKey: ["shared-memory"] }),
                    ]);
                  } catch {
                    setError("恢复失败，请重试。");
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                重新允许记忆
              </button>
            </div>
          ))}
        </details>
      )}
      {(error || query.isError) && (
        <p role="alert">
          {error || "记忆来源读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
    </>
  );
}
