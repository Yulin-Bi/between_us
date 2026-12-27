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
import { Icon } from "../../components/ui/icons";
import { Loading } from "../../components/ui/loading";
import { useApp } from "../../app/provider";
import { ownedRpc } from "../../lib/api";
import { syncMemoryVectors } from "../../lib/agent-client";
import { sessionGuard } from "../../lib/session-boundary";
import type { MemoryItem } from "../../lib/memory/types";
import {
  memoryProvider,
  usePortraits,
} from "./service";
import { useSharedMemory } from "./shared-service";
import {
  conflictKindLabel,
  memoryState,
  memoryStateTone,
  memoryLabel,
} from "./entry-card";
import { MemorySourceRecords } from "./source-records";
import { portraitUpdatedDate } from "./portrait-model";

const sourceLabels: Record<string, string> = {
  agent_messages: "聊天原话",
  private_notes: "情绪海",
  personal_items: "个人备忘",
  profile_entries: "用户偏好",
  relationship_wish_cards: "心意卡",
  lightweight_agreements: "共同约定",
  proposals: "一起决定",
};

export function MemoryDetailPage({ shared = false }: { shared?: boolean }) {
  const { user } = useApp();
  const { id = "", memoryId = "" } = useParams();
  const [params] = useSearchParams();
  const archived = !shared && params.get("archived") === "1";
  const personal = usePortraits(archived, memoryId, !shared && !!memoryId);
  const joint = useSharedMemory(shared ? id : "");
  const query = shared ? joint : personal;
  const item = shared
    ? joint.data?.items.find((m) => m.id === memoryId)
    : personal.data?.pages[0]?.memories.find(
        (m) => m.id === memoryId && m.source_kind === "inferred",
      );
  const relatedOldId =
    !shared && item && "related_memory" in item ? item.related_memory ?? "" : "";
  const relatedOldQuery = usePortraits(false, relatedOldId, !shared && !!relatedOldId);
  const relatedOldItem = relatedOldId
    ? relatedOldQuery.data?.pages[0]?.memories.find((row) => row.id === relatedOldId)
    : undefined;
  const back = shared
    ? `/settings/memory/spaces/${id}`
    : `/settings/memory/portrait${archived ? "?archived=1" : ""}`;
  const cache = useQueryClient();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [busyAction, setBusyAction] = useState<
    "confirm" | "archive" | "forget" | "replace" | "restore" | "correct" | null
  >(null);
  const busy = busyAction !== null;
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
    const chat = !shared && "context_tag" in item && item.context_tag === "chat";
    const hasConflictTarget =
      !shared &&
      "related_memory" in item &&
      Boolean(item.related_memory && item.related_memory_version != null) &&
      item.confirmation_state !== "confirmed";
    const relatedEdited =
      hasConflictTarget &&
      (("related_user_authored" in item && item.related_user_authored === true) ||
        relatedOldItem?.user_authored === true);
    const messages = {
      confirm: hasConflictTarget
        ? [
            "将同时保留这条新结论与关联的旧分析，两者都会留在你的当前画像中。",
            "同时保留两条记忆？",
          ]
        : [
            shared
              ? "双方确认后，这条结论才会用于建议。"
              : "确认这条结论符合你的情况？",
            "确认这条记忆？",
          ],
      archive: [
        chat
          ? "这条聊天记忆将停止使用，你可以在已归档里恢复。"
          : "将这条结论移出当前画像，不再用于建议。之后可以查看或恢复，新记录仍可能形成新的分析。",
        "归档这条画像？",
      ],
      forget: [
        chat
          ? "Mango 将停止使用这条记忆，原聊天记录仍保留。"
          : "停止使用这条画像，并停止从它关联的原记录中继续提炼记忆。原记录本身不会被删除。",
        chat ? "忘记这条聊天记忆？" : "不再记忆这些来源？",
      ],
      replace: [
        relatedEdited
          ? "关联的旧记忆曾由你手动编辑过。确认后，旧分析将被新结论替代并停用（不会保留在已归档中）。"
          : "旧分析将被新结论替代并停用（不会保留在已归档中）。你手动填写的偏好保持原样。",
        "替换旧分析？",
      ],
      restore: [
        "将这条已归档的画像恢复到「当前画像」中继续使用。",
        "恢复这条画像？",
      ],
    };
    const destructive = action === "forget" || action === "archive";
    const current = sessionGuard(user);
    if (
      !(await confirm(
        messages[action][0],
        messages[action][1],
        destructive ? "danger" : undefined,
      )) || !current()
    )
      return;
    setBusyAction(action);
    setError("");
    try {
      if (shared) {
        const r = await ownedRpc(user, "manage_shared_memory", {
          p_relationship: id,
          p_id: item.id,
          p_version: item.version,
          p_action: action,
        });
        if (r.error) throw r.error;
        void syncMemoryVectors();
      } else {
        await memoryProvider(user).manage(item.id, action);
      }
      if (!current()) return;
      if (action === "archive" || action === "forget")
        navigate(back, { replace: true });
      else if (action === "restore")
        navigate("/settings/memory/portrait", { replace: true });
      await refresh();
    } catch {
      setError("这条记忆或来源可能已更新，请刷新后重试。");
    } finally {
      setBusyAction(null);
    }
  };

  const sources = new Map<string, number>();
  for (const source of item?.source_refs ?? [])
    sources.set(source.table, (sources.get(source.table) ?? 0) + 1);
  const paused = !shared && personal.data?.pages[0]?.paused;
  const m = item as MemoryItem | undefined;
  const tone = item ? memoryStateTone(item, shared, archived) : "pending";
  const statusLabel = item
    ? archived
      ? "已归档"
      : memoryState(item, shared)
    : "";
  const canConfirm =
    !archived &&
    item?.confirmation_state !== "confirmed" &&
    !(shared && item && "confirmed_by_me" in item && item.confirmed_by_me);
  const isConflictCandidate =
    !shared &&
    !archived &&
    Boolean(m?.related_memory && m.related_memory_version != null) &&
    item?.confirmation_state !== "confirmed";
  const conflictBadge = isConflictCandidate
    ? conflictKindLabel(m?.conflict_kind)
    : null;
  const relatedUserAuthored = Boolean(
    isConflictCandidate &&
      (m?.related_user_authored === true || relatedOldItem?.user_authored === true),
  );
  const preferKeepBoth =
    m?.conflict_kind === "both_valid_different_scope" ||
    m?.conflict_kind === "complementary";

  return (
    <div className="memory-page d1-mem-detail-page">
      <header className="memory-header d1-mem-header">
        <Link className="back" to={back}>
          <Icon name="back" size={16} />
          {shared ? "共同记忆" : "个人画像"}
        </Link>
        <h1>记忆详情</h1>
      </header>

      {query.isPending ? (
        <Loading variant="detail" label="正在读取记忆详情" />
      ) : query.isError ? (
        <div role="alert" className="memory-error">
          <p>暂时无法读取这条记忆。</p>
          <Button variant="outline" onClick={() => void query.refetch()}>
            重新载入
          </Button>
        </div>
      ) : !item ? (
        <div className="memory-empty-panel d1-surface-card">
          <h2>这条记忆已更新或不可用</h2>
          <Link className="text-action" to={back}>
            返回记忆列表
          </Link>
        </div>
      ) : (
        <>
          <section
            className={`d1-mem-hero${shared ? " is-shared" : " is-portrait"}`}
            aria-label="记忆结论"
          >
            <div className="d1-mem-hero-top">
              <span className="d1-mem-type">
                {memoryLabel(item, shared)}
              </span>
              <span className={`d1-mem-pill is-${tone}`}>{statusLabel}</span>
            </div>
            <p className="d1-mem-hero-quote">{item.content}</p>
            <footer className="d1-mem-hero-foot">
              <time dateTime={item.updated_at}>
                整理于 {portraitUpdatedDate(item.updated_at)}
              </time>
              {sources.size > 0 && (
                <span className="d1-mem-hero-src">
                  {[...sources]
                    .map(
                      ([table, count]) =>
                        `${sourceLabels[table] ?? "获准记录"} ${count} 条`,
                    )
                    .join(" · ")}
                </span>
              )}
            </footer>
          </section>

          <section className="d1-mem-evidence" aria-label="记忆来源">
            <header className="d1-mem-evidence-head">
              <h2>发现依据</h2>
            </header>
            <div className="d1-mem-quotes">
              <MemorySourceRecords key={item.id} memoryId={item.id} />
            </div>
          </section>

          {!archived && (editing || canConfirm || !shared || shared) && (
            <section className="d1-mem-actions" aria-label="管理记忆">
              {editing ? (
                <form
                  className="d1-journal-composer d1-mem-edit-box"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const current = sessionGuard(user);
                    if (
                      !correction.trim() ||
                      !(await confirm(
                        "将使用你修改后的结论，并标记为已确认。",
                        "保存这次更正？",
                      )) || !current()
                    )
                      return;
                    setBusyAction("correct");
                    setError("");
                    try {
                      const r = await ownedRpc(user, "correct_memory", {
                        p_id: item.id,
                        p_version: item.version,
                        p_content: correction.trim(),
                      });
                      if (r.error) throw r.error;
                      void syncMemoryVectors();
                      setEditing(false);
                      await refresh();
                    } catch {
                      setError("更正失败，输入已保留，请刷新后重试。");
                    } finally {
                      setBusyAction(null);
                    }
                  }}
                >
                  <textarea
                    aria-label="修正画像"
                    rows={3}
                    maxLength={300}
                    required
                    placeholder="用更贴合你的说法改写这条画像……"
                    value={correction}
                    onChange={(e) => setCorrection(e.target.value)}
                  />
                  <div className="d1-mem-edit-bar">
                    <span className="d1-pref-char-count">
                      {correction.length}/300
                    </span>
                    <div className="d1-mem-edit-btns">
                      <button
                        type="button"
                        className="d1-mem-ghost-btn"
                        disabled={busy}
                        onClick={() => setEditing(false)}
                      >
                        取消
                      </button>
                      <Button
                        className="d1-mem-save-btn"
                        disabled={busy || paused || !correction.trim()}
                        loading={busyAction === "correct"}
                      >
                        保存更正
                      </Button>
                    </div>
                  </div>
                </form>
              ) : (
                <>
                  {isConflictCandidate ? (
                    <>
                      <div className="d1-mem-conflict" role="region" aria-label="冲突对比说明">
                        <div className="d1-mem-conflict-head">
                          {conflictBadge ? (
                            <span className="d1-mem-conflict-badge">{conflictBadge}</span>
                          ) : (
                            <span className="d1-mem-conflict-badge">发现关联旧记忆</span>
                          )}
                          {relatedUserAuthored && (
                            <span className="d1-mem-conflict-caution">
                              旧记忆由你手动编辑过
                            </span>
                          )}
                        </div>
                        {m?.conflict_reason && (
                          <p className="d1-mem-conflict-reason">{m.conflict_reason}</p>
                        )}
                        {relatedOldItem && (
                          <div className="d1-mem-conflict-old">
                            <strong>关联的旧分析</strong>
                            <p>{relatedOldItem.content}</p>
                          </div>
                        )}
                      </div>
                      <div className="d1-mem-conflict-actions">
                        <Button
                          className="d1-mem-confirm-btn"
                          variant={preferKeepBoth ? "outline" : "default"}
                          disabled={busy || paused}
                          loading={busyAction === "replace"}
                          onClick={() => void manage("replace")}
                        >
                          <Icon name="check" size={16} />
                          替换旧分析
                        </Button>
                        <Button
                          className="d1-mem-confirm-btn"
                          variant={preferKeepBoth ? "default" : "outline"}
                          disabled={busy || paused}
                          loading={busyAction === "confirm"}
                          onClick={() => void manage("confirm")}
                        >
                          同时保留
                        </Button>
                      </div>
                    </>
                  ) : (
                    canConfirm && (
                      <Button
                        className="d1-mem-confirm-btn"
                        disabled={busy || paused}
                        loading={busyAction === "confirm"}
                        onClick={() => void manage("confirm")}
                      >
                        <Icon name="check" size={16} />
                        {shared ? "符合我们的情况" : "符合我的情况"}
                      </Button>
                    )
                  )}
                  {shared && (
                    <div className="d1-mem-secondary-row">
                      <button
                        type="button"
                        className="d1-mem-sec-btn is-danger"
                        disabled={busy || paused}
                        onClick={() => void manage("archive")}
                      >
                        停用这条共同记忆
                      </button>
                    </div>
                  )}
                  {!shared && (
                    <div className="d1-mem-secondary-row">
                      <button
                        type="button"
                        className="d1-mem-sec-btn"
                        disabled={busy || paused}
                        onClick={() => {
                          setCorrection(item.content);
                          setEditing(true);
                        }}
                      >
                        <Icon name="pencil" size={14} />
                        更正
                      </button>
                      <button
                        type="button"
                        className="d1-mem-sec-btn"
                        disabled={busy || paused}
                        onClick={() => void manage("archive")}
                      >
                        归档
                      </button>
                      <button
                        type="button"
                        className="d1-mem-sec-btn is-danger"
                        disabled={busy || paused}
                        onClick={() => void manage("forget")}
                      >
                        不再记忆
                      </button>
                    </div>
                  )}
                </>
              )}
            </section>
          )}

          {archived && (
            <section
              className="d1-mem-actions d1-mem-archived-actions"
              aria-label="管理已归档画像"
            >
              <Button
                className="d1-mem-confirm-btn"
                disabled={busy || paused}
                loading={busyAction === "restore"}
                onClick={() => void manage("restore")}
              >
                <Icon name="check" size={16} />
                恢复使用
              </Button>
              <button
                type="button"
                className="d1-mem-sec-btn is-danger is-full"
                disabled={busy || paused}
                onClick={() => void manage("forget")}
              >
                不再记忆
              </button>
              <p className="d1-mem-archive-note">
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
