import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { SourceAnalysisSettings } from "../memory/source-settings";
import { SharedMemorySetting } from "../memory/shared-setting";

/** 关系建议：点击打开空间选择弹窗（在 demo1 中完全可本地交互体验）。 */
function AdviceSettingsSection() {
  const spaces = useSpaces();
  const dialog = useRef<HTMLDialogElement>(null);
  const activeSpaces = spaces.spaces ?? [];
  const [savedIds, setSavedIds] = useState<Set<string>>(
    () => new Set(activeSpaces.map((s) => s.id)),
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const enabledCount = activeSpaces.filter((s) => savedIds.has(s.id)).length;

  const openDialog = () => {
    setSelected(new Set(savedIds));
    dialog.current?.showModal();
  };

  return (
    <>
      <button
        type="button"
        className="permission-row memory-space-setting"
        onClick={openDialog}
      >
        <span>
          <strong>关系建议</strong>
          <small>
            {enabledCount > 0
              ? `为对方提供关怀建议 · 已开启 ${enabledCount} 个空间`
              : "为对方提供关怀建议 · 点击选择空间"}
          </small>
        </span>
        <Icon name="next" size={17} />
      </button>
      <dialog
        className="native-sheet d1-cal-sheet"
        aria-labelledby="advice-setting-title"
        ref={dialog}
      >
        <div className="d1-grabber" />
        <div className="form">
          <h2 id="advice-setting-title" className="d1-editorial-title">
            关系建议
          </h2>
          <p className="tiny-label">
            开启后，Mango 会结合你在该空间的情绪记录和可用的确认偏好，在需要时给对方一般性的关怀建议。原文和个人画像不会公开。
          </p>
          <div className="d1-group">
            {activeSpaces.map((space) => (
              <label className="permission-row" key={space.id}>
                <span>
                  <strong>{space.name}</strong>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label={space.name}
                  checked={selected.has(space.id)}
                  onChange={(e) => {
                    const next = new Set(selected);
                    if (e.target.checked) next.add(space.id);
                    else next.delete(space.id);
                    setSelected(next);
                  }}
                />
              </label>
            ))}
          </div>
          <div className="row negotiation-actions">
            <Button variant="ghost" onClick={() => dialog.current?.close()}>
              取消
            </Button>
            <Button
              onClick={() => {
                setSavedIds(new Set(selected));
                dialog.current?.close();
              }}
            >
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
  const [autoState, setAutoState] = useState<{ memo: boolean; emotion: boolean }>({
    memo: true,
    emotion: true,
  });

  return (
    <>
      <SourceAnalysisSettings />

      <div className="section-heading">
        <h2>自动回顾</h2>
      </div>
      <div className="d1-group">
        {(
          [
            ["memo", "最近生活", "每两周周六整理待办与随记成一封信"],
            ["emotion", "情绪回顾", "每两周周日整理情绪海中的记录"],
          ] as const
        ).map(([scope, title, description]) => (
          <label className="permission-row" key={scope}>
            <span>
              <strong>{title}</strong>
              <small>{description}</small>
            </span>
            <input
              type="checkbox"
              role="switch"
              aria-label={title}
              checked={autoState[scope]}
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
                setAutoState((prev) => ({ ...prev, [scope]: enabled }));
              }}
            />
          </label>
        ))}
      </div>

      <div className="section-heading">
        <h2>关系空间</h2>
      </div>
      <div className="d1-group">
        <AdviceSettingsSection />
        <SharedMemorySetting />
      </div>
    </>
  );
}

export function AISettings() {
  return (
    <div className="personal-hub">
      <Link className="back" to="/settings">
        <Icon name="back" size={17} /> 我的
      </Link>
      <h1>分析与回顾</h1>
      <GlobalPermissions />
    </div>
  );
}
