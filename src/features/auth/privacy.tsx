import { savePrivateExport } from "../../lib/private-export";
import { forOwner, isCurrentUser } from "../../lib/session-boundary";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useApp } from "../../app/provider";
import { requireClient } from "../../lib/api";
import { Icon } from "../../components/ui/icons";
import { useConfirm } from "../../components/confirmation";
import { Button } from "../../components/ui/button";
export function PrivacyControls() {
  const confirm = useConfirm();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const { user } = useApp();
  const client = useQueryClient();
  const pending = useQuery({
    queryKey: ["deletion-request", user],
    enabled: !!user,
    retry: false,
    queryFn: async () => {
      const { data, error } = await requireClient()
        .from("deletion_requests")
        .select("scheduled_at")
        .eq("user_id", user!)
        .maybeSingle();
      if (error) throw error;
      return (
        (data as {
          scheduled_at: string;
        } | null) ?? null
      );
    },
  });
  const daysLeft = pending.data
    ? Math.max(
        0,
        Math.ceil(
          (new Date(pending.data.scheduled_at).getTime() - Date.now()) /
            86400000,
        ),
      )
    : 0;
  const requestDeletion = async () => {
    if (
      !(await confirm(
        "申请后进入 7 天宽限期：期间不再分析或推送你的任何内容，可随时撤回。宽限期结束后，你的全部私人数据将被删除、账号将被注销，不可恢复。确认申请？",
      ))
    )
      return;
    setBusy(true);
    setMessage("");
    try {
      const db = requireClient();
      const { error } = await forOwner(db, user, db.rpc("request_account_deletion"));
      if (error) throw error;
      await client.invalidateQueries({ queryKey: ["deletion-request"] });
      await client.invalidateQueries({ queryKey: ["personal-memory"] });
      setMessage("已申请注销。7 天宽限期内可随时撤回。");
    } catch {
      setMessage("申请失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  const withdraw = async () => {
    if (
      !(await confirm(
        "撤回后恢复正常使用，所有授权回到申请前的状态。确认撤回注销申请？",
      ))
    )
      return;
    setBusy(true);
    setMessage("");
    try {
      const db = requireClient();
      const { error } = await forOwner(db, user, db.rpc("withdraw_account_deletion"));
      if (error) throw error;
      await client.invalidateQueries({ queryKey: ["deletion-request"] });
      await client.invalidateQueries({ queryKey: ["personal-memory"] });
      setMessage("已撤回注销申请，一切如常。");
    } catch {
      setMessage("撤回失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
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
          setMessage("");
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
                const { data, error } = await forOwner(db, user, db
                  .from(table)
                  .select(columns)
                  .eq(owner, user!)
                  .order(sort)
                  .range(from, from + 499));
                if (error) throw error;
                rows.push(...(data ?? []));
                if ((data?.length ?? 0) < 500) return rows;
              }
            };
            const results = await Promise.all([
              collect(
                "personal_items",
                "id,kind,content,due_at,completed_at,repeat_rule,next_occurrence_id,ai_opt_in,created_at,updated_at",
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
                "id,thread_id,relationship_id,role,content,metadata,created_at",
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
              collect(
                "relationship_advice_settings",
                "relationship_id,enabled,last_analyzed_at,created_at,updated_at",
                "owner_id",
                "id",
              ),
              collect(
                "relationship_advice",
                "id,relationship_id,source_user_id,target_user_id,title,advice,is_read,accepted,created_at",
                "target_user_id",
                "created_at",
              ),
            ]);
            const { data: personalMemory, error: memoryError } = await forOwner(db, user, db.rpc("get_personal_memory"));
            if (!isCurrentUser(user)) return;
            if (memoryError) throw memoryError;
            const result = await savePrivateExport({
              personalItems: results[0],
              notes: results[1],
              messages: results[2],
              contributions: results[3],
              insights: results[4],
              aiPermissions: results[5],
              reviews: results[6],
              reviewJobs: results[7],
              adviceSettings: results[8],
              advice: results[9],
              personalMemory,
            }, () => isCurrentUser(user));
            setMessage(result === "saved"
              ? "已保存私人明文，请妥善保管。"
              : result === "cancelled"
                ? "已取消导出。"
                : "已请求下载，请检查下载目录并妥善保管私人明文。");
          } catch {
            setMessage("导出失败，请重试");
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className="privacy-action-symbol">
          <Icon name="notes" size={20} />
        </span>
        <span className="privacy-action-copy">
          <strong>导出我的数据</strong>
          <small>保存一份你自己的记录</small>
        </span>
        <Icon name="next" size={16} />
      </button>
      {pending.isPending ? (
        <p role="status">正在核对注销状态…</p>
      ) : pending.isError ? (
        <div role="alert">
          暂时无法确认注销状态。
          <button type="button" className="text-action" disabled={pending.isFetching}
            onClick={() => void pending.refetch()}>重试</button>
        </div>
      ) : pending.data ? (
        <div className="privacy-action-card danger" role="status">
          <span className="privacy-action-symbol">
            <Icon name="trash" size={20} />
          </span>
          <span className="privacy-action-copy">
            <strong>注销已排队 · 约 {daysLeft} 天后执行</strong>
            <small>宽限期内不分析、不推送你的内容；到期后不可恢复</small>
          </span>
          <Button
            variant="ghost"
            disabled={busy}
            onClick={() => void withdraw()}
          >
            撤回
          </Button>
        </div>
      ) : (
        <button
          type="button"
          className="privacy-action-card danger"
          disabled={busy}
          onClick={() => void requestDeletion()}
        >
          <span className="privacy-action-symbol">
            <Icon name="trash" size={20} />
          </span>
          <span className="privacy-action-copy">
            <strong>删除私人数据并注销</strong>
            <small>7 天宽限 · 可随时撤回</small>
          </span>
          <Icon name="next" size={16} />
        </button>
      )}
      {message && <p role="status">{message}</p>}
    </>
  );
}
