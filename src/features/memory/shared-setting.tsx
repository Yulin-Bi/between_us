import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useApp } from "../../app/provider";
import { forOwner } from "../../lib/session-boundary";
import {
  changedSpaces,
  settingsError,
  type SettingSnapshot,
} from "../../lib/setting-changes";
import { requireClient } from "../../lib/api";
import { useSpaces } from "../spaces/service";
import { useMemoryConsents } from "./consents";
export function SharedMemorySetting() {
  const { user } = useApp();
  const query = useMemoryConsents(),
    spaces = useSpaces(),
    cache = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null),
    lock = useRef(false);
  const [baseline, setBaseline] = useState<SettingSnapshot>(new Map());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const relationshipSpaces = spaces.spaces.filter((s) => !s.is_companion);
  const consents = new Map(
    (query.data ?? [])
      .filter((c) => c.purpose === "space_memory")
      .map((c) => [c.relationship_id, c]),
  );
  const enabled = new Set(
    relationshipSpaces
      .filter((s) => consents.get(s.id)?.effective_enabled)
      .map((s) => s.id),
  );
  const failed = query.isError || !!spaces.error;
  const open = () => {
    if (failed) {
      void query.refetch();
      void spaces.refresh();
      return;
    }
    setSelected(new Set(enabled));
    setBaseline(
      new Map(
        relationshipSpaces.map(({ id }) => [
          id,
          { enabled: enabled.has(id), version: consents.get(id)?.version ?? 0 },
        ]),
      ),
    );
    setError("");
    dialog.current?.showModal();
  };
  const save = async () => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    const changes = changedSpaces(baseline, selected);
    try {
      if (changes.length) {
        const db = requireClient();
        const { error } = await forOwner(
          db,
          user,
          db.rpc("apply_memory_consents", {
            p_owner: user,
            p_changes: changes.map((change) => ({
              scope: "space_memory",
              ...change,
            })),
          }),
        );
        if (error) throw error;
      }
      dialog.current?.close();
    } catch (e) {
      if ((e as Error)?.message === "SETTINGS_CONFLICT")
        dialog.current?.close();
      setError(settingsError(e));
    } finally {
      if (changes.length)
        await Promise.all([
          cache.invalidateQueries({ queryKey: ["memory-consents", user] }),
          cache.invalidateQueries({ queryKey: ["shared-memory", user] }),
          cache.invalidateQueries({
            queryKey: ["shared-memory-overview", user],
          }),
        ]);
      setBusy(false);
      lock.current = false;
    }
  };
  return (
    <>
      <button
        type="button"
        className="permission-row memory-space-setting"
        onClick={open}
        disabled={busy || query.isLoading || spaces.loading}
      >
        <span>
          <strong>共同记忆</strong>
          <small>
            {failed
              ? "设置读取失败 · 点击重试"
              : relationshipSpaces.length === 0
                ? "建立双人关系空间后可按空间授权"
                : `整理共同记录与约定 · 已授权 ${enabled.size} 个空间`}
          </small>
        </span>
        <Icon name="next" size={16} />
      </button>
      {error && <p role="alert">{error}</p>}
      <dialog
        className="native-sheet d1-cal-sheet"
        aria-labelledby="shared-memory-setting-title"
        ref={dialog}
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
      >
        <div className="d1-grabber" />
        <div className="form">
          <h2 id="shared-memory-setting-title" className="d1-editorial-title">
            共同记忆
          </h2>
          <p className="tiny-label">
            双方都开启后，才会分析共同可见的心意卡、约定和已达成协商。
          </p>
          {relationshipSpaces.length === 0 ? (
            <p className="tiny-label">
              当前还没有双人关系空间；内置「Mango
              猫狗」陪伴空间不参与双人共同记忆。
            </p>
          ) : (
            <div className="d1-group">
              {relationshipSpaces.map((space) => (
                <label className="permission-row" key={space.id}>
                  <span>
                    <strong>{space.name}</strong>
                  </span>
                  <input
                    type="checkbox"
                    role="switch"
                    aria-label={space.name}
                    disabled={busy || !baseline.has(space.id)}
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
          )}
          {!spaces.spaces.length && <p>还没有关系空间。</p>}
          {error && <p role="alert">{error}</p>}
          <div className="row negotiation-actions">
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => dialog.current?.close()}
            >
              取消
            </Button>
            <Button
              disabled={busy || !spaces.spaces.length}
              onClick={() => void save()}
            >
              确认
            </Button>
          </div>
        </div>
      </dialog>
    </>
  );
}
