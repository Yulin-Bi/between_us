import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { sessionGuard } from "../../lib/session-boundary";
import { ownedRpc } from "../../lib/api";
import { useApp } from "../../app/provider";
import {
  changedSpaces,
  settingsError,
  type SettingSnapshot,
} from "../../lib/setting-changes";
import { useAIPermissions, type InsightScope } from "../insights/service";
import { useAdviceSettings, saveAdviceSettings } from "../insights/advice";
import { useSpaces } from "../spaces/service";
import { useConfirm } from "../../components/confirmation";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { SourceAnalysisSettings } from "../memory/source-settings";
import { SharedMemorySetting } from "../memory/shared-setting";
import { SuppressedSources } from "../memory/suppressed-sources";

export function parseMangoCareEnabled(data: unknown): boolean {
  if (typeof data === "boolean") return data;
  if (data && typeof data === "object" && "enabled" in data) {
    const val = (data as { enabled?: unknown }).enabled;
    if (typeof val === "boolean") return val;
  }
  return true;
}

function isAbsentMangoCareRpcError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const record = error as { code?: unknown; message?: unknown };
  if (record.code === "PGRST202" || record.code === "42883") return true;
  const msg = typeof record.message === "string" ? record.message : "";
  return (
    msg.includes("get_mango_care_setting") &&
    (/not found|could not find|does not exist/i.test(msg))
  );
}

/** 独立开关：控制个人陪伴空间的 Mango 主动关怀（与个人画像整理分离）。 */
export function MangoCareSetting() {
  const { user } = useApp();
  const cache = useQueryClient();
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const query = useQuery<boolean>({
    queryKey: ["mango-care-setting", user],
    enabled: !!user,
    gcTime: 0,
    queryFn: async () => {
      const result = await ownedRpc(user, "get_mango_care_setting", {});
      if (result.error) {
        if (isAbsentMangoCareRpcError(result.error)) return true;
        throw result.error;
      }
      return parseMangoCareEnabled(result.data);
    },
  });

  const toggle = async (enabled: boolean) => {
    if (lock.current) return;
    const active = sessionGuard(user);
    if (!active()) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await ownedRpc(user, "set_mango_care_setting", {
        p_enabled: enabled,
      });
      if (!active()) return;
      if (result.error) throw result.error;
      const next =
        result.data !== undefined && result.data !== null
          ? parseMangoCareEnabled(result.data)
          : enabled;
      cache.setQueryData(["mango-care-setting", user], next);
      setNotice(
        next
          ? "已开启 Mango 主动关怀"
          : "已关闭 Mango 主动关怀，个人画像整理不受影响",
      );
    } catch {
      if (active()) setError("主动关怀设置保存失败，请重试。");
    } finally {
      if (active()) {
        void cache.invalidateQueries({
          queryKey: ["mango-care-setting", user],
        });
        setBusy(false);
      }
      lock.current = false;
    }
  };

  const enabled = query.data ?? true;

  return (
    <>
      <div className="section-heading">
        <h2>陪伴关怀</h2>
      </div>
      <div className="d1-group">
        <label className="permission-row">
          <span>
            <strong>Mango 主动关怀</strong>
            <small>
              在个人陪伴空间，根据近 72 小时情绪与待办节奏，偶尔发出低压力的关心或轻邀请；关闭后不影响个人画像整理。
            </small>
          </span>
          <input
            type="checkbox"
            role="switch"
            aria-label="Mango 主动关怀"
            checked={enabled}
            disabled={busy || query.isLoading || query.isError}
            onChange={(event) => void toggle(event.target.checked)}
          />
        </label>
      </div>
      {notice && !error && (
        <p className="permission-details" role="status">
          {notice}
        </p>
      )}
      {(error || query.isError) && (
        <p role="alert">
          {error || "主动关怀设置读取失败。"}
          <button
            type="button"
            className="text-action"
            onClick={() => {
              setError("");
              void query.refetch();
            }}
          >
            重试
          </button>
        </p>
      )}
    </>
  );
}

/** 关系建议：点击打开空间选择弹窗（默认开启）。 */
function AdviceSettingsSection() {
  const { user } = useApp();
  const settings = useAdviceSettings();
  const [baseline, setBaseline] = useState<SettingSnapshot>(new Map());
  const queryClient = useQueryClient();
  const spaces = useSpaces();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const activeSpaces = (spaces.spaces ?? []).filter((s) => !s.is_companion);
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
    const versions = new Map(
      settings.data?.map((s) => [s.relationship_id, s.version]),
    );
    setBaseline(
      new Map(
        activeSpaces.map(({ id }) => [
          id,
          { enabled: current.has(id), version: versions.get(id) ?? 0 },
        ]),
      ),
    );
    setError("");
    setSelected(current);
    dialog.current?.showModal();
  };

  const saveSelection = async () => {
    setBusy(true);
    setError("");
    const changes = changedSpaces(baseline, selected);
    try {
      await saveAdviceSettings(user, changes);
      dialog.current?.close();
    } catch (e) {
      if ((e as Error)?.message === "SETTINGS_CONFLICT")
        dialog.current?.close();
      setError(settingsError(e));
    } finally {
      if (changes.length)
        await queryClient.invalidateQueries({
          queryKey: ["advice-settings", user],
        });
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
        <Icon name="next" size={17} />
      </button>
      {error && <p role="alert">{error}</p>}
      <dialog
        className="native-sheet d1-cal-sheet"
        aria-labelledby="advice-setting-title"
        ref={dialog}
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
      >
        <div className="d1-grabber" />
        <div className="form">
          <h2 id="advice-setting-title" className="d1-editorial-title">
            关系建议
          </h2>
          <p className="tiny-label">
            开启后，Mango
            会结合你在该空间的情绪记录，在需要时给对方一般性的关怀建议。原文和个人画像不会公开，你可以随时关闭。
          </p>
          {activeSpaces.length === 0 ? (
            <p className="tiny-label">
              当前还没有双人关系空间；内置「Mango 猫狗」陪伴空间不需要此开关。
            </p>
          ) : (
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
  const { user } = useApp();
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
      <SourceAnalysisSettings />
      <SuppressedSources />

      <div className="section-heading">
        <h2>自动回顾</h2>
      </div>
      {!query.schedulerReady && (
        <p className="permission-details" role="status">
          自动回顾暂不可用，记录和日历仍可使用。已开启的回顾仍可关闭。
        </p>
      )}
      <div className="d1-group">
        {(
          [
            ["memo", "最近生活", "每两周周六整理待办与随记成一封信"],
            ["emotion", "情绪回顾", "每两周周日整理情绪海中的记录"],
          ] as const
        ).map(([scope, title, description]) => {
          const p = query.data?.find((item) => item.scope === scope);
          return (
            <label className="permission-row" key={scope}>
              <span>
                <strong>{title}</strong>
                <small>{description}</small>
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
                  const active = sessionGuard(user);
                  const enabled = event.target.checked;
                  if (
                    !(await confirm(
                      enabled
                        ? `开启「${title}」？Mango 会定期读取你的记录并写一封信给你。`
                        : `关闭「${title}」？已生成的回顾会被删除，原始记录保留。`,
                    ))
                  )
                    return;
                  if (active()) void save(scope, enabled);
                }}
              />
            </label>
          );
        })}
      </div>
      {(error || query.error) && (
        <p role="alert">
          {error || "权限读取失败。"}
          <button className="text-action" onClick={() => void query.refetch()}>
            重试
          </button>
        </p>
      )}

      <MangoCareSetting key={user ?? "anon"} />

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
