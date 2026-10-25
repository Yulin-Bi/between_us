import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient, invoke } from "../../lib/api";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
export function CloudPrivacy() {
  const confirm = useConfirm();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const { user } = useApp();
  const client = useQueryClient();
  return (
    <>
      <button
        type="button"
        className="privacy-action-card"
        disabled={busy}
        onClick={async () => {
          if (
            !(await confirm(
              "导出仅包含你当前可访问的私人记录，其中含明文内容。确认导出？",
            ))
          )
            return;
          setBusy(true);
          try {
            const db = requireClient();
            const collect = async (
              table: string,
              columns: string,
              owner: string,
              sort: string,
            ) => {
              const rows: unknown[] = [];
              for (let from = 0; ; from += 500) {
                const { data, error } = await db
                  .from(table)
                  .select(columns)
                  .eq(owner, user!)
                  .order(sort)
                  .range(from, from + 499);
                if (error) throw error;
                rows.push(...(data ?? []));
                if ((data?.length ?? 0) < 500) return rows;
              }
            };
            const results = await Promise.all([
              collect(
                "personal_items",
                "id,kind,content,due_at,completed_at,ai_opt_in,created_at,updated_at",
                "owner_id",
                "id",
              ),
              collect(
                "private_notes",
                "id,relationship_id,content,mood,created_at",
                "owner_id",
                "id",
              ),
              collect(
                "agent_messages",
                "id,thread_id,relationship_id,role,content,created_at",
                "owner_id",
                "id",
              ),
              collect(
                "negotiation_contributions",
                "negotiation_id,private_draft,approved_brief,approved_at,revoked_at",
                "user_id",
                "negotiation_id",
              ),
              collect(
                "private_insights",
                "id,scope,relationship_id,content,source_count,created_at",
                "owner_id",
                "id",
              ),
              collect(
                "ai_permissions",
                "owner_id,scope,enabled,version,auto_enabled,cadence_days,next_run_at,updated_at",
                "owner_id",
                "scope",
              ),
              collect(
                "personal_reviews",
                "id,scope,title,summary,advice,source_count,period_start,period_end,created_at",
                "owner_id",
                "id",
              ),
              collect(
                "review_jobs",
                "id,scope,status,period_start,period_end,created_at",
                "owner_id",
                "id",
              ),
            ]);
            const url = URL.createObjectURL(
              new Blob(
                [
                  JSON.stringify(
                    {
                      personalItems: results[0],
                      notes: results[1],
                      messages: results[2],
                      contributions: results[3],
                      insights: results[4],
                      aiPermissions: results[5],
                      reviews: results[6],
                      reviewJobs: results[7],
                    },
                    null,
                    2,
                  ),
                ],
                { type: "application/json" },
              ),
            );
            const a = document.createElement("a");
            a.href = url;
            a.download = "between-private-export.json";
            a.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            setMessage("导出已下载，请妥善保存，其中含私人明文。");
          } catch {
            setMessage("导出失败，请重试");
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className="privacy-action-symbol"><Icon name="notes" size={22} /></span>
        <span className="privacy-action-copy"><strong>导出我的数据</strong><small>保存一份你自己的记录</small></span>
        <Icon name="next" size={17} />
      </button>
      <button
        type="button"
        className="privacy-action-card danger"
        disabled={busy}
        onClick={async () => {
          if (
            !(await confirm(
              "永久删除自己的备忘、笔记、聊天、授权摘要及狗猫整理结果，并关闭分析权限？进行中的授权议题将取消，不能恢复。已达成的共同约定保留。",
            ))
          )
            return;
          setBusy(true);
          try {
            await invoke("privacy", { action: "erase-private", confirm: true });
            client.clear();
            setMessage("私人数据已删除。共同约定保留。");
          } catch {
            setMessage("删除失败，请重试。");
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className="privacy-action-symbol"><Icon name="trash" size={22} /></span>
        <span className="privacy-action-copy"><strong>删除我的私人数据</strong><small>不可恢复，需再次确认</small></span>
        <Icon name="next" size={17} />
      </button>
      {message && <p role="status">{message}</p>}
      <p>
        账号注销与投诉：请联系本部署运营者。部署前需在隐私文档配置联系渠道。
      </p>
    </>
  );
}
