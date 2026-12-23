import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { useConfirm } from "../../components/confirmation";
import { ownedRpc } from "../../lib/api";
import { syncMemoryVectors } from "../../lib/agent-client";
import { sessionGuard } from "../../lib/session-boundary";

type ChatMemoryAccess = { enabled: boolean; version: number };

export function ChatMemorySetting() {
  const { user } = useApp();
  const cache = useQueryClient();
  const confirm = useConfirm();
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const query = useQuery<ChatMemoryAccess>({
    queryKey: ["personal-memory", user, "chat-access"],
    enabled: !!user,
    gcTime: 0,
    queryFn: async () => {
      const result = await ownedRpc(user, "chat_memory_access");
      if (result.error) throw result.error;
      return result.data;
    },
  });

  const toggle = async (enabled: boolean) => {
    if (lock.current || !query.data) return;
    const { version } = query.data;
    const active = sessionGuard(user);
    lock.current = true;
    let submitted = false;
    try {
      if (
        !(await confirm(
          enabled
            ? "开启后，Mango 会从新消息中自主挑选值得长期保留的事实和偏好，保存你的原话片段。你也可以直接让它记住，无需逐条确认。仅用于同一空间的私人对话，不参与协商。你可以在个人画像里查看、更正或忘记。"
            : "所有空间的聊天记忆（含已归档）都会清除，重新开启也不会恢复。原聊天记录和其他来源的画像会保留。",
          enabled ? "开启聊天长期记忆？" : "关闭并清除聊天记忆？",
          enabled ? undefined : "danger",
        )) || !active()
      )
        return;
      submitted = true;
      setBusy(true);
      setError("");
      const result = await ownedRpc(user, "set_chat_memory_access", {
        p_owner: user,
        p_enabled: enabled,
        p_version: version,
      });
      if (result.error) throw result.error;
      void syncMemoryVectors();
      if (active())
        cache.setQueryData(["personal-memory", user, "chat-access"], result.data);
    } catch (e) {
      if (active())
        setError(
          (e as { message?: string })?.message === "STALE_CONTEXT"
            ? "设置已在其他设备更改，请核对最新状态。"
            : "设置未能确认，请刷新后重试。",
        );
    } finally {
      if (submitted && active())
        await Promise.all(
          ["personal-memory", "archived-memory", "memory-source-records"].map(
            (key) => cache.invalidateQueries({ queryKey: [key, user] }),
          ),
        );
      lock.current = false;
      setBusy(false);
    }
  };

  return (
    <>
      <label className="permission-row">
        <span>
          <strong>聊天长期记忆</strong>
          <small>Mango 可主动记住你的长期偏好和生活习惯，仅在同一空间的私人对话中使用。</small>
        </span>
        <input
          type="checkbox"
          role="switch"
          aria-label="聊天长期记忆"
          checked={query.data?.enabled ?? false}
          disabled={busy || !query.data || query.isError}
          onChange={(event) => void toggle(event.target.checked)}
        />
      </label>
      {(error || query.isError) && (
        <p role="alert">
          {error || "聊天记忆设置读取失败。"}
          <button
            type="button"
            className="text-action"
            onClick={() => {
              setError("");
              void query.refetch();
            }}
          >
            刷新
          </button>
        </p>
      )}
    </>
  );
}
