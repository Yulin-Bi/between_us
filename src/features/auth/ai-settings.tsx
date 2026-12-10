import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAIPermissions, type InsightScope } from "../insights/service";
import { useAdviceSettings, saveAdviceSettings } from "../insights/advice";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { SourceAnalysisSettings } from "../memory/source-settings";
import { BackLink, PageHeader } from "../../components/page-primitives";
import { SharedMemorySetting } from "../memory/shared-setting";
/** 关系建议：点击打开空间选择弹窗（默认开启）。 */
function AdviceSettingsSection() {
  const settings = useAdviceSettings();
  const queryClient = useQueryClient();
  const spaces = useSpaces();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const activeSpaces = (spaces.spaces ?? []).filter((s) => !s.is_companion);
  // 没有显式设置的空间默认开启。
  const disabledSet = new Set(
    (settings.data ?? [])
      .filter((s) => !s.enabled)
      .map((s) => s.relationship_id),
  );
  const enabledCount = activeSpaces.filter(
    (s) => !disabledSet.has(s.id),
  ).length;
  const openDialog = () => {
    if (settings.isError || spaces.error) {
      void settings.refetch();
      void spaces.refresh();
      return;
    }
    const current = new Set(
      activeSpaces.filter((s) => !disabledSet.has(s.id)).map((s) => s.id),
    );
    setSelected(current);
    dialog.current?.showModal();
  };
  const saveSelection = async () => {
    setBusy(true);
    setError("");
    try {
      const items = activeSpaces.map((s) => ({
        relationshipId: s.id,
        enabled: selected.has(s.id),
      }));
      await saveAdviceSettings(items);
      // P0-02：保存成功后刷新设置缓存，重开弹窗立即反映真实状态。
      await queryClient.invalidateQueries({ queryKey: ["advice-settings"] });
      dialog.current?.close();
    } catch {
      setError("保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button
        type="button"
        className="permission-row memory-space-setting"
        onClick={openDialog}
        disabled={busy || settings.isLoading || spaces.loading}
      >
        <span>
          <strong>关系建议</strong>
          <small>
            {settings.isError || spaces.error
              ? "设置状态读取失败 · 点击重试"
              : activeSpaces.length === 0
                ? "建立双人关系空间后可按空间开启"
                : enabledCount > 0
                  ? `为对方提供关怀建议 · 已开启 ${enabledCount} 个空间`
                  : "为对方提供关怀建议 · 点击选择空间"}
          </small>
        </span>
        <Icon name="next" size={16} />
      </button>
      <dialog
        className="native-sheet"
        aria-labelledby="advice-setting-title"
        ref={dialog}
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
      >
        <div className="form">
          <h2 id="advice-setting-title">关系建议</h2>
          <p className="tiny-label">
            开启后，Mango
            会结合你在该空间的情绪记录和可用的确认偏好，在需要时给对方一般性的关怀建议。
          </p>
          <p className="tiny-label">
            原文和个人画像不会公开；对方仍可能从建议推断笼统状态，你可以随时关闭。
          </p>
          {activeSpaces.length === 0 ? (
            <p className="tiny-label">
              当前还没有双人关系空间；内置「Mango 猫狗」陪伴空间不需要此开关。
            </p>
          ) : (
            activeSpaces.map((space) => (
              <label className="permission-row" key={space.id}>
                <span>
                  <strong>{space.name}</strong>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={space.name}
                  disabled={busy}
                  checked={selected.has(space.id)}
                  onChange={(e) => {
                    const next = new Set(selected);
                    if (e.target.checked) next.add(space.id);
                    else next.delete(space.id);
                    setSelected(next);
                  }}
                />
              </label>
            ))
          )}
          {error && <p role="alert">{error}</p>}
          <div className="row negotiation-actions">
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => dialog.current?.close()}
            >
              取消
            </Button>
            <Button disabled={busy} onClick={() => void saveSelection()}>
              确认
            </Button>
          </div>
        </div>
      </dialog>
    </>
  );
}
export function GlobalPermissions() {
  const confirm = useConfirm();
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
          <Icon name="lock" size={24} />
        </span>
        <div>
          <strong>这里的权限由你统一决定</strong>
          <p>
            个人记录始终默认对其他人不可见。开启分析权限，不代表把原始记录公开给对方。
          </p>
        </div>
      </div>
      <SourceAnalysisSettings />
      <section className="settings-group">
        <h2>自动回顾</h2>
        {!query.schedulerReady && (
          <p className="permission-details" role="status">
            自动回顾暂不可用，记录和日历仍可使用。已开启的回顾仍可关闭。
          </p>
        )}
        <div className="settings-rows">
          {(
            [
              ["memo", "最近生活", "整理待办与随记"],
              ["emotion", "情绪回顾", "整理情绪海中的记录"],
            ] as const
          ).map(([scope, title, description]) => {
            const p = query.data?.find((p) => p.scope === scope);
            return (
              <label className="permission-row" key={scope}>
                <span>
                  <strong>{title}</strong>
                  <small>
                    {description}
                    {""}
                  </small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={title}
                  checked={p?.auto_enabled ?? false}
                  disabled={
                    busy ||
                    query.isLoading ||
                    !!query.error ||
                    (!query.schedulerReady && !p?.auto_enabled)
                  }
                  onChange={async (event) => {
                    const enabled = event.target.checked;
                    if (
                      !(await confirm(
                        enabled
                          ? `开启「${title}」？Mango 会定期读取你的记录并写一封信给你。`
                          : `关闭「${title}」？已生成的回顾会被删除，原始记录保留。`,
                      ))
                    )
                      return;
                    void save(scope, enabled);
                  }}
                />
              </label>
            );
          })}
        </div>
        {(error || query.error) && (
          <p role="alert">
            {error || "权限读取失败。"}
            <button
              className="text-action"
              onClick={() => void query.refetch()}
            >
              重试
            </button>
          </p>
        )}
        <p className="privacy-footnote">
          <Icon name="lock" size={16} />
          最近生活整理本人待办和随记；情绪整理情绪海中的记录。
        </p>
      </section>
      <section className="settings-group">
        <h2>关系空间</h2>
        <div className="settings-rows">
          <AdviceSettingsSection />
          <SharedMemorySetting />
        </div>
      </section>
    </>
  );
}
export function AISettings() {
  return (
    <div className="personal-hub">
      <BackLink to="/settings" label="我的" />
      <PageHeader
        kicker="ANALYSIS & REVIEWS"
        title="分析与回顾"
        intro="管理你的分析、回顾与空间权限。"
      />
      <GlobalPermissions />
    </div>
  );
}
