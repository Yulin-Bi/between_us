import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useConfirm } from "../../components/confirmation";
import { requireClient } from "../../lib/api";
import { demo } from "../../lib/client";
import { useMemoryConsents } from "./consents";
import { PreferenceAnalysisSetting } from "./analysis-setting";
export function SourceAnalysisSettings() {
  const cache = useQueryClient(),
    confirm = useConfirm();
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const lock = useRef(false);
  const query = useMemoryConsents();
  const current = query.data?.find((c) => c.purpose === "source_memory");
  const toggle = async (source: string, on: boolean) => {
    if (lock.current) return;
    lock.current = true;
    try {
      const sources = new Set(current?.enabled ? current.source_tables : []);
      if (on) sources.add(source);
      else sources.delete(source);
      if (
        !(await confirm(
          on
            ? "从本次开启起分析该来源的新记录，画像先由你确认。"
            : "停止使用取消的来源，相关画像随授权范围更新。",
          on ? "开启来源分析" : "调整分析来源",
        ))
      )
        return;
      setBusy(true);
      setError("");
      const result = await requireClient().rpc("set_memory_consent", {
        p_purpose: "source_memory",
        p_enabled: sources.size > 0,
        p_relationship: null,
        p_sources: [...sources],
        p_since: null,
      });
      if (result.error) throw result.error;
      await Promise.all([
        cache.invalidateQueries({ queryKey: ["memory-consents"] }),
        cache.invalidateQueries({ queryKey: ["personal-memory"] }),
      ]);
    } catch {
      setError("设置失败，请重试。");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return (
    <section className="settings-group">
      <h2>个人画像分析</h2>
      <div className="settings-rows">
        <PreferenceAnalysisSetting />
        {[
          ["personal_items", "随记中的目标与偏好", "从随记提炼目标与偏好"],
          ["private_notes", "近期情绪模式", "从多日情绪记录中整理规律"],
        ].map(([key, title, description]) => (
          <label className="permission-row" key={key}>
            <span>
              <strong>{title}</strong>
              <small>
                {description}
                {demo ? " · 演示不可用" : ""}
              </small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label={title}
              checked={
                demo ||
                (!!current?.enabled && current.source_tables.includes(key))
              }
              disabled={demo || busy || !query.data || query.isError}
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
    </section>
  );
}
