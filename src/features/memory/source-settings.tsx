import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
import { settingsError } from "../../lib/setting-changes";
import { useApp } from "../../app/provider";
import { forOwner, sessionGuard } from "../../lib/session-boundary";
import { requireClient } from "../../lib/api";
import { useMemoryConsents } from "./consents";
import { ChatMemorySetting } from "./chat-memory-setting";
import { PreferenceAnalysisSetting } from "./analysis-setting";
export function SourceAnalysisSettings() {
  const cache = useQueryClient(),
    confirm = useConfirm();
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const lock = useRef(false);
  const { user } = useApp();
  const query = useMemoryConsents();
  const current = query.data?.find((c) => c.purpose === "source_memory");
  const toggle = async (source: string, on: boolean) => {
    if (lock.current) return;
    lock.current = true;
    let submitted = false;
    try {
      const active = sessionGuard(user);
      if (
        !(await confirm(
          on
            ? "从本次开启起分析该来源的新记录，画像先由你确认。"
            : "停止使用取消的来源，相关画像随授权范围更新。",
          on ? "开启来源分析" : "调整分析来源",
        ))
      )
        return;
      if (!active()) return;
      submitted = true;
      setBusy(true);
      setError("");
      const db = requireClient();
      const result = await forOwner(
        db,
        user,
        db.rpc("apply_memory_consents", {
          p_owner: user,
          p_changes: [
            {
              scope: "source_memory",
              expected_version: current?.version ?? 0,
              sources: { [source]: on },
            },
          ],
        }),
      );
      if (result.error) throw result.error;
    } catch (e) {
      setError(settingsError(e));
    } finally {
      if (submitted)
        await Promise.all([
          cache.invalidateQueries({ queryKey: ["memory-consents", user] }),
          cache.invalidateQueries({ queryKey: ["personal-memory", user] }),
        ]);
      lock.current = false;
      setBusy(false);
    }
  };
  return (
    <>
      <div className="section-heading">
        <h2>个人画像分析</h2>
      </div>
      <div className="d1-group">
        <PreferenceAnalysisSetting />
        <ChatMemorySetting key={user} />
        {[
          ["personal_items", "随记中的目标与偏好", "从随记提炼目标与偏好"],
          ["private_notes", "近期情绪模式", "从多日情绪记录中整理规律"],
        ].map(([key, title, description]) => (
          <label className="permission-row" key={key}>
            <span>
              <strong>{title}</strong>
              <small>{description}</small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label={title}
              checked={
                !!current?.enabled && current.source_tables.includes(key)
              }
              disabled={busy || !query.data || query.isError}
              onChange={(e) => void toggle(key, e.target.checked)}
            />
          </label>
        ))}
      </div>
      {(error || query.isError) && (
        <p role="alert">
          {error || "分析设置读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
    </>
  );
}
