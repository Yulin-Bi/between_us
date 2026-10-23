import { useState } from "react";
import { Link } from "react-router-dom";
import { demo } from "../../lib/client";
import { useAIPermissions, type InsightScope } from "../insights/service";
import { dayKey } from "../reviews/dates";
import { useConfirm } from "../../components/confirmation";
import { Icon } from "../../components/ui/icons";
export function GlobalPermissions() {
  const confirm=useConfirm();
  const query = useAIPermissions();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async (scope: InsightScope, enabled: boolean) => {
    setBusy(true);
    setError("");
    try {
      await query.set(scope, enabled);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="permission-overview">
        <span className="permission-symbol">
          <Icon name="lock" size={26} />
        </span>
        <div>
          <strong>这里的权限由你统一决定</strong>
          <p>
            个人记录始终默认对其他人不可见。开启分析权限，不代表把原始记录公开给对方。
          </p>
        </div>
      </div>
      <section className="settings-group">
        <h2>自动回顾</h2>
        <p className="group-caption">照常生活，让回顾按自己的节奏到来。</p>
      {!demo && !query.schedulerReady && (
        <p className="permission-details" role="status">
          自动回顾暂不可用，记录和日历仍可使用。已开启的回顾仍可关闭。
        </p>
      )}
      <div className="settings-rows">
        {(
          [
            ["memo", "个人备忘分析", "最近生活 · 待办与随记"],
            ["emotion", "情绪海分析", "情绪回顾 · 本人在各空间的记录"],
          ] as const
        ).map(([scope, title, description]) => {
          const p = query.data?.find((p) => p.scope === scope);
          const days = scope === "memo" ? 7 : 5;
          return (
            <div className="schedule-setting" key={scope}>
              <label className="permission-row">
                <span>
                  <strong>{description.split(" · ")[0]}</strong>
                  <small>
                    {description.split(" · ")[1]}
                    {demo ? " · 演示不可用" : ""}
                  </small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={title}
                  checked={p?.auto_enabled ?? false}
                  disabled={
                    demo ||
                    busy ||
                    query.isLoading ||
                    !!query.error ||
                    (!query.schedulerReady && !p?.auto_enabled)
                  }
                  onChange={async (event) => {
                    const enabled = event.target.checked;
                    if (
                      !await confirm(
                        enabled
                          ? `开启每 ${days} 天一次的自动${scope === "memo" ? "生活" : "情绪"}回顾？服务端会在北京时间早晨，将上一封仍可访问的回顾和本周期本人新增或更新的全部记录发送给配置的模型供应商，即使你没有打开 App。内容较多时分批整理，历史长记录也会完整处理，结果仅你可见。关闭会取消待执行任务并删除回顾，但无法追回已发出的模型请求。`
                          : "关闭自动分析，取消待执行任务并删除已有的对应回顾与整理结果？原始记录保留。",
                      )
                    )
                      return;
                    void save(scope, enabled);
                  }}
                />
              </label>
              {p?.auto_enabled && p.next_run_at && (
                <small className="next-review">
                  下一封信预计于 {dayKey(p.next_run_at)} 到来
                </small>
              )}
            </div>
          );
        })}
        <label className="permission-row">
          <span>
            <strong>关系建议</strong>
            <small>向另一方提供建议 · 尚未开放</small>
          </span>
          <input
            type="checkbox"
            role="switch"
            aria-label="关系建议"
            checked={false}
            disabled
            readOnly
          />
        </label>
        <label className="permission-row">
          <span>
            <strong>协商时自动使用我的摘要</strong>
            <small>
              尚未开放 · 现在改为每个议题单独确认，授权只对当前版本有效
            </small>
          </span>
          <input
            type="checkbox"
            role="switch"
            aria-label="协商时自动使用我的摘要"
            checked={false}
            disabled
            readOnly
          />
        </label>
      </div>
      {(error || query.error) && (
        <p role="alert">
          {error || "权限读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}
      <details className="permission-details">
        <summary>回顾怎样到来</summary>
        <p>
          最近生活每 7 天、情绪回顾每 5 天，在北京时间 08:00 起安排，后台排队后送达；没有新增或更新的记录就跳过。原始记录和回顾仅自己可见，不自动分享给关系对象；模型建议不会替你执行任何操作。
        </p>
      </details>
      <p className="privacy-footnote">
        <Icon name="lock" size={16} />
        最近生活整理本人的待办与随记；情绪回顾汇总本人在所有仍可访问的有效空间中的情绪海记录，不读取对方的内容。回顾结合上一封仍可访问的来信与本周期新增或更新的全部记录；新写或修改正文的记录每条最多 520 字，历史原文保留。
      </p>
      <div className="card">
        <h3>关于跨用户建议</h3>
        <p className="card-caption">
          关系建议目前尚未开放。开放后首次开启只需确认一次，之后在已许可范围内低频、非归因地生成，原文不直接共享，接收方可以屏蔽提醒。
        </p>
        <p className="card-caption">
          建议仍可能间接反映偏好；关闭后停止新处理与未发布的结果，无法保证收回已经被看过的内容。
        </p>
      </div>
    </section>
    </>
  );
}
export function AISettings() {
  return (
    <div className="personal-hub">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <small className="page-kicker">DOGCAT & PRIVACY</small>
      <h1>狗猫与隐私权限</h1>
      <p className="page-intro">
        一次设置，对你账号下所有关系空间生效；日常操作无需反复授权。
      </p>
      <GlobalPermissions />
    </div>
  );
}
