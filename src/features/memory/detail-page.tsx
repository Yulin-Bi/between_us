import { useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
import { Button } from "../../components/ui/button";
import { PageHeader } from "../../components/page-primitives";
import { requireClient } from "../../lib/api";
import type { MemoryItem } from "../../lib/memory/types";
import {
  memoryProvider,
  useArchivedMemory,
  usePersonalMemory,
} from "./service";
import { useSharedMemory } from "./shared-service";
import { memoryState, memoryTypeLabels } from "./entry-card";
import { MemorySourceRecords } from "./source-records";
import { portraitUpdatedDate } from "./portrait-model";
const sourceLabels: Record<string, string> = {
  private_notes: "情绪流",
  personal_items: "个人备忘",
  profile_entries: "用户偏好",
  relationship_wish_cards: "心意卡",
  lightweight_agreements: "共同约定",
  proposals: "一起决定",
};
export function MemoryDetailPage({ shared = false }: { shared?: boolean }) {
  const { id = "", memoryId = "" } = useParams();
  const [params] = useSearchParams();
  const archived = !shared && params.get("archived") === "1";
  const personal = usePersonalMemory(!shared && !archived);
  const archive = useArchivedMemory(archived);
  const joint = useSharedMemory(shared ? id : "");
  const query = shared ? joint : archived ? archive : personal;
  const item = shared
    ? joint.data?.items.find((m) => m.id === memoryId)
    : (archived ? archive.data : personal.data?.memories)?.find(
        (m) => m.id === memoryId && m.source_kind === "inferred",
      );
  const back = shared
    ? `/settings/memory/spaces/${id}`
    : `/settings/memory/portrait${archived ? "?archived=1" : ""}`;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [correction, setCorrection] = useState("");
  const refresh = () =>
    Promise.all(
      [
        "personal-memory",
        "archived-memory",
        "memory-suppressed",
        "shared-memory",
        "shared-memory-overview",
      ].map((key) => cache.invalidateQueries({ queryKey: [key] })),
    );
  const manage = async (
    action: "confirm" | "archive" | "forget" | "replace" | "restore",
  ) => {
    if (!item || busy) return;
    const messages = {
      confirm: [
        shared
          ? "双方确认后，这条结论才会用于建议。"
          : "确认这条结论符合你的情况？",
        "确认这条记忆？",
      ],
      archive: [
        "将这条结论移出当前画像，不再用于建议。之后可在「个人画像 → 已归档」查看或恢复；新的记录仍可能形成新的分析。",
        "归档这条画像？",
      ],
      forget: [
        "停止使用这条画像，并停止从它关联的原记录中继续提炼记忆。原记录不会删除，可在「已停止记忆的来源」重新允许。",
        "不再记忆这些来源？",
      ],
      replace: [
        "这条结论会替换关联的旧分析，旧分析移入已归档。你手动填写的偏好保持原样。",
        "替换旧分析？",
      ],
      restore: [
        "将这条已归档的画像恢复到「当前画像」中继续使用。",
        "恢复这条画像？",
      ],
    };
    const destructive = action === "forget" || action === "archive";
    if (
      !(await confirm(
        messages[action][0],
        messages[action][1],
        destructive ? "danger" : undefined,
      ))
    )
      return;
    setBusy(true);
    setError("");
    try {
      if (shared) {
        const r = await requireClient().rpc("manage_shared_memory", {
          p_relationship: id,
          p_id: item.id,
          p_version: item.version,
          p_action: action,
        });
        if (r.error) throw r.error;
      } else await memoryProvider().manage(item.id, action);
      if (action === "archive" || action === "forget")
        navigate(back, { replace: true });
      else if (action === "restore")
        navigate("/settings/memory/portrait", { replace: true });
      await refresh();
    } catch {
      setError("这条记忆或来源可能已更新，请刷新后重试。");
    } finally {
      setBusy(false);
    }
  };
  const sources = new Map<string, number>();
  for (const source of item?.source_refs ?? [])
    sources.set(source.table, (sources.get(source.table) ?? 0) + 1);
  const paused = !shared && personal.data?.paused;
  const m = item as MemoryItem | undefined;
  return (
    <div className="memory-page memory-detail-page">
      <PageHeader
        className="memory-header"
        back={back}
        backLabel={shared ? "共同记忆" : "个人画像"}
        kicker="MEMORY DETAIL"
        title="记忆详情"
      />
      {query.isPending ? (
        <p role="status">加载中…</p>
      ) : query.isError ? (
        <div role="alert" className="memory-error">
          <p>暂时无法读取这条记忆。</p>
          <Button variant="outline" onClick={() => void query.refetch()}>
            重新载入
          </Button>
        </div>
      ) : !item ? (
        <div className="memory-empty-panel">
          <h2>这条记忆已更新或不可用</h2>
          <Link to={back}>返回记忆列表</Link>
        </div>
      ) : (
        <>
          <section className="memory-detail-conclusion" aria-label="记忆结论">
            <div className="memory-entry-meta">
              <span>{shared ? "相处模式" : memoryTypeLabels[item.type]}</span>
              <span>{archived ? "已归档" : memoryState(item, shared)}</span>
            </div>
            <p>{item.content}</p>
            <time dateTime={item.updated_at}>
              整理于 {portraitUpdatedDate(item.updated_at)}
            </time>
          </section>
          <section className="memory-detail-sources" aria-label="记忆来源">
            <h2>从哪些经历中发现</h2>
            <div className="memory-source-tags">
              {[...sources].map(([table, count]) => (
                <span key={table}>
                  {sourceLabels[table] ?? "获准记录"} · {count} 条
                </span>
              ))}
            </div>
            <MemorySourceRecords key={item.id} memoryId={item.id} />
          </section>
          {!archived && (
            <section className="memory-detail-management" aria-label="管理记忆">
              <h2>让这份了解更准确</h2>
              {editing ? (
                <form
                  className="form"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (
                      !correction.trim() ||
                      !(await confirm(
                        "将使用你修改后的结论，并标记为已确认。",
                        "保存这次更正？",
                      ))
                    )
                      return;
                    setBusy(true);
                    setError("");
                    try {
                      const r = await requireClient().rpc("correct_memory", {
                        p_id: item.id,
                        p_version: item.version,
                        p_content: correction.trim(),
                      });
                      if (r.error) throw r.error;
                      setEditing(false);
                      await refresh();
                    } catch {
                      setError("更正失败，输入已保留，请刷新后重试。");
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <textarea
                    aria-label="修正画像"
                    maxLength={300}
                    required
                    value={correction}
                    onChange={(e) => setCorrection(e.target.value)}
                  />
                  <div className="row">
                    <Button disabled={busy || paused || !correction.trim()}>
                      保存更正
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      disabled={busy}
                      onClick={() => setEditing(false)}
                    >
                      取消
                    </Button>
                  </div>
                </form>
              ) : (
                <div className="memory-detail-buttons">
                  {item.confirmation_state !== "confirmed" && (
                    <Button
                      disabled={
                        busy ||
                        paused ||
                        (shared &&
                          "confirmed_by_me" in item &&
                          item.confirmed_by_me)
                      }
                      onClick={() => void manage("confirm")}
                    >
                      {shared ? "符合我们的情况" : "符合我的情况"}
                    </Button>
                  )}
                  {!shared &&
                    true &&
                    m?.related_memory &&
                    m.related_memory_version != null &&
                    item.confirmation_state !== "confirmed" && (
                      <Button
                        variant="outline"
                        disabled={busy || paused}
                        onClick={() => void manage("replace")}
                      >
                        替换旧分析
                      </Button>
                    )}
                </div>
              )}
              {shared ? (
                <p className="memory-detail-note">
                  双方确认后才会用于建议。修改或删除空间中的原记录，相关记忆也会更新。
                </p>
              ) : (
                !editing && (
                  <>
                    <div className="memory-management-buttons">
                      {
                        <Button
                          variant="outline"
                          disabled={busy || paused}
                          onClick={() => {
                            setCorrection(item.content);
                            setEditing(true);
                          }}
                        >
                          更正
                        </Button>
                      }
                      <Button
                        variant="outline"
                        disabled={busy || paused}
                        onClick={() => void manage("archive")}
                      >
                        归档
                      </Button>
                      <Button
                        variant="outline"
                        className="danger-outline"
                        disabled={busy || paused}
                        onClick={() => void manage("forget")}
                      >
                        不再记忆
                      </Button>
                    </div>
                    <p className="memory-detail-note">
                      归档后仍可查看这条结论；不再记忆会同时停止从相关来源继续提炼。
                    </p>
                  </>
                )
              )}
            </section>
          )}
          {archived && (
            <section className="memory-detail-actions">
              <div className="memory-detail-buttons">
                <Button
                  disabled={busy || paused}
                  onClick={() => void manage("restore")}
                >
                  恢复使用
                </Button>
                <Button
                  variant="outline"
                  className="danger-outline"
                  disabled={busy || paused}
                  onClick={() => void manage("forget")}
                >
                  不再记忆
                </Button>
              </div>
              <p className="memory-archive-note">
                这条画像已归档，不再用于建议；若原记录仍在，可随时恢复使用。
              </p>
            </section>
          )}
          {paused && <p role="status">注销期间暂不可修改。</p>}
          {error && (
            <div role="alert" className="memory-error">
              <p>{error}</p>
              <Button variant="outline" onClick={() => void query.refetch()}>
                刷新记忆
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
