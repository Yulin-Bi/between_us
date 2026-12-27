import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { sessionGuard } from "../../lib/session-boundary";
import { useConfirm } from "../../components/confirmation";
import { memoryProvider, usePreferenceState } from "./service";

export function PreferenceAnalysisSetting() {
  const { user } = useApp();
  const query = usePreferenceState();
  const cache = useQueryClient();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const toggle = async (enabled: boolean) => {
    if (lock.current) return;
    lock.current = true;
    const active = sessionGuard(user);
    try {
      if (
        !(await confirm(
          enabled
            ? "允许 Mango 分析已填写的偏好，用于回复和协商。答案与画像仅自己可见。"
            : "停止使用并清理派生记忆，保留填写的答案。",
          enabled ? "开启个人偏好分析" : "关闭个人偏好分析",
        ))
      )
        return;
      if (!active()) return;
      setBusy(true);
      setError("");
      await memoryProvider(user).setAnalysis(enabled);
      await cache.invalidateQueries({ queryKey: ["personal-memory", user] });
    } catch (e) {
      setError(e instanceof Error ? e.message : "设置失败，请重试。");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  return (
    <>
      <label className="permission-row">
        <span>
          <strong>允许分析你的个人偏好</strong>
          <small>使用你主动填写的偏好</small>
        </span>
        <input
          type="checkbox"
          role="switch"
          aria-label="允许分析你的个人偏好"
          checked={query.data?.analysis_enabled ?? false}
          disabled={busy || !query.data || query.isError || query.data.paused}
          onChange={(e) => void toggle(e.target.checked)}
        />
      </label>
      {(error || query.isError) && (
        <p role="alert">
          {error || "设置读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
    </>
  );
}
