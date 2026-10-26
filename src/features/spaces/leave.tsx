import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { invoke } from "../../lib/api";
import { demo } from "../../lib/client";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
export function Leave({ id }: { id: string }) {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [error, setError] = useState("");
  return demo ? null : (
    <section className="space-leave-section">
      <button
        type="button"
        className="prototype-feature space-leave-row"
        onClick={async () => {
          if (
            !(await confirm(
              "退出会关闭双方访问，取消未完成协商，并删除你在此空间的笔记和聊天。",
              "退出并关闭空间？",
            ))
          )
            return;
          try {
            await invoke("relationships", {
              action: "leave",
              relationshipId: id,
            });
            client.clear();
            navigate("/spaces");
          } catch {
            setError("退出失败，请重试");
          }
        }}
      >
        <span className="feature-figure">
          <Icon name="logout" size={24} />
        </span>
        <span>
          <strong>退出并关闭空间</strong>
          <small>退出后空间关闭 · 需确认</small>
        </span>
        <Icon name="next" size={16} />
      </button>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
