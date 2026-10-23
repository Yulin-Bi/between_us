import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { invoke } from "../../lib/api";
import { demo } from "../../lib/client";
import { Button } from "../../components/ui/button";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
export function Leave({ id }: { id: string }) {
  const confirm = useConfirm();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [error, setError] = useState("");
  return demo ? null : (
    <section className="space-leave-section">
      <Button
        className="space-leave-action"
        variant="outline"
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
        <span className="space-leave-icon"><Icon name="logout" size={22} /></span>
        <span className="space-leave-copy"><strong>退出并关闭空间</strong><small>关闭双方访问并清除该空间的私人记录 · 需确认</small></span>
        <Icon name="next" size={17} />
      </Button>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
