import { useRef, useState } from "react";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "../spaces/service";

export function SharedMemorySetting() {
  const spaces = useSpaces();
  const dialog = useRef<HTMLDialogElement>(null);
  const [saved, setSaved] = useState<Set<string>>(
    () => new Set(spaces.spaces.map((s) => s.id)),
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const enabledCount = spaces.spaces.filter((s) => saved.has(s.id)).length;

  const open = () => {
    setSelected(new Set(saved));
    dialog.current?.showModal();
  };

  return (
    <>
      <button
        type="button"
        className="permission-row memory-space-setting"
        onClick={open}
      >
        <span>
          <strong>共同记忆</strong>
          <small>
            {enabledCount > 0
              ? `双方同意后整理相处模式 · 已开启 ${enabledCount} 个空间`
              : "双方同意后整理相处模式 · 点击选择空间"}
          </small>
        </span>
        <Icon name="next" size={17} />
      </button>
      <dialog
        className="native-sheet d1-cal-sheet"
        aria-labelledby="shared-memory-setting-title"
        ref={dialog}
      >
        <div className="d1-grabber" />
        <div className="form">
          <h2 id="shared-memory-setting-title" className="d1-editorial-title">
            共同记忆
          </h2>
          <p className="tiny-label">
            双方都开启后，才会分析共同可见的心意卡、约定和已达成协商。
          </p>
          <div className="d1-group">
            {spaces.spaces.map((space) => (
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
          {!spaces.spaces.length && <p>还没有关系空间。</p>}
          <div className="row negotiation-actions">
            <Button variant="ghost" onClick={() => dialog.current?.close()}>
              取消
            </Button>
            <Button
              disabled={!spaces.spaces.length}
              onClick={() => {
                setSaved(new Set(selected));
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
