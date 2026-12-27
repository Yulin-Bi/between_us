import { useState } from "react";
import { useConfirm } from "../../components/confirmation";
import { PreferenceAnalysisSetting } from "./analysis-setting";

export function SourceAnalysisSettings() {
  const confirm = useConfirm();
  const [enabled, setEnabled] = useState<Record<string, boolean>>({
    personal_items: true,
    private_notes: true,
  });

  const toggle = async (source: string, on: boolean) => {
    if (
      !(await confirm(
        on
          ? "从本次开启起分析该来源的新记录，画像先由你确认。"
          : "停止使用取消的来源，相关画像随授权范围更新。",
        on ? "开启来源分析" : "调整分析来源",
      ))
    )
      return;
    setEnabled((prev) => ({ ...prev, [source]: on }));
  };

  return (
    <>
      <div className="section-heading">
        <h2>个人画像分析</h2>
      </div>
      <div className="d1-group">
        <PreferenceAnalysisSetting />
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
              checked={!!enabled[key]}
              onChange={(e) => void toggle(key, e.target.checked)}
            />
          </label>
        ))}
      </div>
    </>
  );
}
