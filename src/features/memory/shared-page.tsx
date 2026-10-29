import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { useConfirm } from "../../components/confirmation";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { SuppressedSources } from "./suppressed-sources";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";
type SharedItem = {
  id: string;
  version: number;
  content: string;
  type: string;
  confirmation_state: string;
  confirmed_by_me: boolean;
  factual_basis: { quote: string }[];
};
type SharedState = {
  enabled: boolean;
  peer_enabled: boolean;
  items: SharedItem[];
};
export function SharedMemoryPage() {
  const { id = "" } = useParams(),
    { user } = useApp(),
    cache = useQueryClient(),
    confirm = useConfirm();
  const { spaces } = useSpaces();
  const space = spaces.find((s) => s.id === id);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const query = useQuery<SharedState>({
    queryKey: ["shared-memory", user, id],
    enabled: !!user && !demo,
    queryFn: async () => {
      const r = await requireClient().rpc("shared_memory_state", {
        p_relationship: id,
      });
      if (r.error) throw r.error;
      return r.data;
    },
    refetchInterval: 15000,
  });
  const refresh = () =>
    cache.invalidateQueries({ queryKey: ["shared-memory", user, id] });
  const manage = async (item: SharedItem, action: string) => {
    if (
      action === "forget" &&
      !(await confirm(
        "停止使用这条共同记忆，并阻止从这些来源重新提炼。",
        "不再记忆？",
      ))
    )
      return;
    setBusy(true);
    setError("");
    try {
      const r = await requireClient().rpc("manage_shared_memory", {
        p_relationship: id,
        p_id: item.id,
        p_version: item.version,
        p_action: action,
      });
      if (r.error) throw r.error;
      await refresh();
      await cache.invalidateQueries({ queryKey: ["memory-suppressed"] });
    } catch {
      setError("记忆已变化或操作失败，请刷新后重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-page">
      <header className="memory-header">
        <Link className="back" to="/settings/memory/spaces">
          <Icon name="back" size={16} /> 空间记忆
        </Link>
        <h1>共同记忆</h1>
        {space && <p className="tiny-label">{space.name}</p>}
      </header>
      <div className="memory-status">
        <p>
          {demo
            ? "演示不可用"
            : query.data
              ? `${query.data.enabled ? "我的授权已开启" : "我的授权未开启"} · ${query.data.peer_enabled ? "对方已授权" : "等待对方授权"}`
              : "正在读取授权状态…"}
        </p>
        <Link to="/settings/ai">前往狗猫与回顾设置</Link>
      </div>
      {(error || query.isError) && (
        <p role="alert">
          {error || "共同记忆读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
      {!demo && query.isLoading && <p role="status">加载中…</p>}
      {query.data?.items.map((item) => (
        <article className="portrait-card" key={item.id}>
          <div className="row">
            <span className="pill">
              {item.type === "pattern" ? "共同模式" : "共同事实"}
            </span>
            <small>
              {item.confirmation_state === "confirmed"
                ? "已确认"
                : item.confirmed_by_me
                  ? "等待对方确认"
                  : "待双方确认"}
            </small>
          </div>
          <p>{item.content}</p>
          <details>
            <summary>查看依据</summary>
            {item.factual_basis?.map((b, index) => (
              <p key={index}>{b.quote}</p>
            ))}
          </details>
          <div className="memory-card-actions">
            {item.confirmation_state !== "confirmed" && (
              <button
                disabled={busy || item.confirmed_by_me}
                onClick={() => void manage(item, "confirm")}
              >
                符合我们的情况
              </button>
            )}
            <button
              disabled={busy}
              onClick={() => void manage(item, "archive")}
            >
              归档
            </button>
            <button disabled={busy} onClick={() => void manage(item, "forget")}>
              不再记忆
            </button>
          </div>
        </article>
      ))}
      {!query.data?.items.length && (
        <div className="memory-empty">
          <p>{demo ? "演示模式不生成共同记忆。" : "还没有共同记忆。"}</p>
        </div>
      )}
      <SuppressedSources relationshipId={id} />
      <Button
        variant="ghost"
        onClick={() => void query.refetch()}
        disabled={demo || busy}
      >
        刷新
      </Button>
    </div>
  );
}
