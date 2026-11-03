import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";
import { useSharedMemory, type SharedMemoryItem } from "./shared-service";

export function SharedMemoryPage() {
  const { id = "" } = useParams();
  const { user } = useApp();
  const cache = useQueryClient();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const query = useSharedMemory(id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const state = query.data;
  const ready =
    !!state && state.member_count === 2 && state.enabled && state.peer_enabled;
  const confirmPattern = async (item: SharedMemoryItem) => {
    setBusy(true);
    setError("");
    try {
      const r = await requireClient().rpc("manage_shared_memory", {
        p_relationship: id,
        p_id: item.id,
        p_version: item.version,
        p_action: "confirm",
      });
      if (r.error) throw r.error;
      await Promise.all([
        cache.invalidateQueries({ queryKey: ["shared-memory", user, id] }),
        cache.invalidateQueries({ queryKey: ["shared-memory-overview", user] }),
      ]);
    } catch {
      setError("这条记忆可能已随原记录更新，请刷新后再确认。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-page shared-memory-page">
      <header className="memory-header">
        <Link className="back" to="/settings/memory/spaces">
          <Icon name="back" size={16} /> 空间记忆
        </Link>
        <small className="page-kicker">SHARED MEMORY</small>
        <h1>共同记忆</h1>
        <p className="memory-intro">从共同经历里，慢慢看见你们的相处习惯。</p>
        <div className="memory-kicker">
          <Icon name="spaces" size={15} />
          {space?.name ?? "属于你们的空间"}
        </div>
      </header>

      {demo ? (
        <div className="memory-empty-panel">
          <Icon name="agent" size={28} />
          <h2>共同记忆，来自真实的相处</h2>
          <p>演示模式不生成共同记忆。</p>
        </div>
      ) : query.isError ? (
        <div className="memory-empty-panel memory-error" role="alert">
          <Icon name="info" size={28} />
          <h2>暂时没能读到共同记忆</h2>
          <p>请重试，已保存的记录不会因此改变。</p>
          <Button variant="outline" onClick={() => void query.refetch()}>
            重新载入
          </Button>
        </div>
      ) : !state ? (
        <div className="memory-loading" role="status">
          <span className="memory-loading-line" />
          <span className="memory-loading-line" />
          <p>正在取回你们的共同记忆…</p>
        </div>
      ) : !ready ? (
        <div className="memory-empty-panel">
          <Icon name={state.member_count < 2 ? "partner" : "lock"} size={28} />
          <h2>
            {state.member_count < 2
              ? "等对方加入，一起留下回忆"
              : !state.enabled
                ? "共同记忆尚未开启"
                : "等对方开启共同记忆"}
          </h2>
          <p>
            {state.member_count < 2
              ? "两个人加入空间后，才能一起整理相处中的模式。"
              : "需要双方都允许，才会从共同记录中整理记忆。"}
          </p>
          <Link
            className="button outline"
            to={
              state.member_count < 2 ? `/spaces/${id}/invite` : "/settings/ai"
            }
          >
            {state.member_count < 2 ? "邀请对方" : "查看授权设置"}
            <Icon name="arrow" size={16} />
          </Link>
        </div>
      ) : (
        <>
          <div className="memory-section-heading">
            <span>
              <span className="memory-status-dot" />
              双方已开启
            </span>
            <Link to="/settings/ai">
              管理授权
              <Icon name="next" size={13} />
            </Link>
          </div>
          {state.items.length ? (
            <section aria-label="共同模式">
              {state.items.map((item) => (
                <article
                  className="portrait-card shared-pattern-card"
                  key={item.id}
                >
                  <div className="row">
                    <span className="memory-category">
                      <Icon name="waves" size={16} />
                      相处模式
                    </span>
                    <span
                      className={
                        "memory-confirmation" +
                        (item.confirmation_state === "confirmed"
                          ? " is-confirmed"
                          : "")
                      }
                    >
                      {item.confirmation_state === "confirmed"
                        ? "双方已确认"
                        : item.confirmed_by_me
                          ? "等待对方确认"
                          : "待双方确认"}
                    </span>
                  </div>
                  <p>{item.content}</p>
                  <details className="memory-evidence">
                    <summary>从哪些经历中发现</summary>
                    {item.factual_basis.map((b, index) => (
                      <blockquote key={index}>{b.quote}</blockquote>
                    ))}
                    <Link to={`/spaces/${id}`}>
                      回到空间查看原记录
                      <Icon name="arrow" size={14} />
                    </Link>
                  </details>
                  {item.confirmation_state !== "confirmed" && (
                    <div className="memory-card-actions">
                      <button
                        className="memory-primary-action"
                        disabled={busy || item.confirmed_by_me}
                        onClick={() => void confirmPattern(item)}
                      >
                        <Icon name="check" size={16} />
                        {item.confirmed_by_me ? "你已确认" : "符合我们的情况"}
                      </button>
                      <span className="memory-action-note">
                        双方确认后才会用于建议
                      </span>
                    </div>
                  )}
                </article>
              ))}
            </section>
          ) : (
            <div className="memory-empty-panel">
              <Icon name="waves" size={32} />
              <h2>相处的默契，慢慢长出来</h2>
              <p>
                有足够的共同经历后，这里会整理反复出现的相处模式。不必为了形成记忆而刻意记录。
              </p>
              <Link className="button outline" to={`/spaces/${id}`}>
                回到关系空间
                <Icon name="arrow" size={16} />
              </Link>
            </div>
          )}
          <aside className="memory-source-note">
            <Icon name="notes" size={18} />
            <div>
              <strong>记忆跟着经历更新</strong>
              <p>
                修改或删除空间中的原记录，相关记忆也会随之更新。具体约定和心意仍在原来的位置。
              </p>
            </div>
          </aside>
          <button
            className="memory-refresh"
            disabled={busy || query.isFetching}
            onClick={() => void query.refetch()}
          >
            {query.isFetching ? "正在更新…" : "刷新共同记忆"}
          </button>
        </>
      )}
      {error && (
        <p className="memory-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
