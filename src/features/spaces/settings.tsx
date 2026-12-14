import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { FeatureRow } from "../../components/page-primitives";
import { renameRelationship, useSpaces, useSpaceMembers } from "./service";
import { settingsError } from "../../lib/setting-changes";
import { useAdviceSettings, saveAdviceSettings } from "../insights/advice";
import { useApp } from "../../app/provider";
import { avatarCatalog } from "../auth/avatar-catalog";
import { AvatarImage } from "../../components/avatar-image";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { Invite } from "./invite";
import { Leave } from "./leave";
import { themes, useRelationshipTheme, type Theme } from "./theme";
import { kinds } from "../../lib/domain";
import { useSpaceSummary } from "./summary";
import { Loading } from "../../components/ui/loading";
import {
  AvatarLightbox,
  type AvatarPreviewTarget,
} from "../../components/avatar-lightbox";

export function SpaceSettings({ invite = false }: { invite?: boolean }) {
  const { id = "" } = useParams();
  const { user } = useApp();
  const queryClient = useQueryClient();
  const { spaces, loading, error } = useSpaces();
  const space = spaces.find((item) => item.id === id);
  const { theme, setTheme } = useRelationshipTheme(id, space?.type ?? "custom");
  const [failed, setFailed] = useState(false);
  const [previewAvatar, setPreviewAvatar] =
    useState<AvatarPreviewTarget | null>(null);
  const summary = useSpaceSummary(id);
  const advice = useAdviceSettings();
  const members = useSpaceMembers(id);
  const [name, setName] = useState("");
  const [renameOpen, setRenameOpen] = useState(false);
  const [nameBusy, setNameBusy] = useState(false);
  const [nameError, setNameError] = useState(false);
  const [adviceBusy, setAdviceBusy] = useState(false);
  const [adviceError, setAdviceError] = useState("");
  const renameBackdropDownRef = useRef(false);

  useEffect(() => {
    if (!renameOpen) return;
    renameBackdropDownRef.current = false;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !nameBusy) setRenameOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [renameOpen, nameBusy]);

  const openRenameModal = () => {
    setName(space?.name ?? "");
    setNameError(false);
    setRenameOpen(true);
  };

  const currentAdvice = advice.data?.find((s) => s.relationship_id === id);
  const adviceOn = currentAdvice?.enabled ?? true;
  const toggleAdvice = async (enabled: boolean) => {
    setAdviceBusy(true);
    setAdviceError("");
    try {
      await saveAdviceSettings(user, [{
        relationship_id: id, enabled, expected_version: currentAdvice?.version ?? 0,
      }]);
    } catch (e) {
      setAdviceError(settingsError(e));
    } finally {
      await queryClient.invalidateQueries({ queryKey: ["advice-settings", user] });
      setAdviceBusy(false);
    }
  };
  const isCompanion = !!space?.is_companion;
  const needsInvite = !space?.pairing_locked && !isCompanion && summary.data?.members === 1;

  if (loading) return <Loading label="正在读取空间" />;
  if (error || !space)
    return (
      <div role="alert">
        空间不存在或没有访问权限。
        <Link className="back" to="/spaces">
          返回关系空间
        </Link>
      </div>
    );

  return (
    <div className="space-settings">
      <div className="prototype-top">
        <Link className="back" to={"/spaces/" + id}>
          <Icon name="back" size={17} /> {space.name}
        </Link>
      </div>
      <h1 className="d1-agreements-title">
        {invite ? "邀请加入" : "空间设置"}
      </h1>

      {invite ? (
        <div className="d1-surface-card invitation-card">
          <span className="pill">{kinds[space.type]}</span>
          <h2 className="d1-editorial-title">邀请加入「{space.name}」</h2>
          <Invite id={id} hideHeading />
        </div>
      ) : (
        <>
          <div className="section-heading">
            <h2>空间信息</h2>
          </div>
          <button
            type="button"
            className="d1-space-card d1-space-preview-trigger"
            aria-label={`空间「${space.name}」，点击修改空间名称`}
            onClick={openRenameModal}
          >
            <div
              className={`d1-space-hero theme-${theme}`}
              style={{ minHeight: 98 }}
            >
              <div className="d1-space-copy">
                <span className="d1-space-kind">{kinds[space.type]}</span>
                <h2 className="d1-space-name">{space.name}</h2>
              </div>
              <span className="d1-space-preview-edit" aria-hidden="true">
                <Icon name="pencil" size={14} />
                <span>改名</span>
              </span>
            </div>
          </button>

          <div className="section-heading">
            <h2>空间成员</h2>
            <small>
              {isCompanion
                ? "陪伴空间"
                : `${members.data?.length ?? summary.data?.members ?? 1} / 2`}
            </small>
          </div>
          <div className="d1-group">
            {members.data && members.data.length > 0 ? (
              members.data.map((m) => {
                const avatarSrc = avatarCatalog[m.avatar] ?? avatarCatalog[0];
                const isMe = m.user_id === user;
                return (
                  <div className="d1-member-row" key={m.user_id}>
                    <button
                      type="button"
                      className="d1-plaza-avatar d1-avatar-zoom-trigger"
                      aria-label={`查看${m.name}的头像`}
                      onClick={() =>
                        setPreviewAvatar({
                          src: avatarSrc,
                          label: m.name,
                        })
                      }
                    >
                      <AvatarImage src={avatarSrc} size={30} />
                    </button>
                    <div>
                      <strong>
                        {m.name}
                        {isMe ? "（我）" : ""}
                      </strong>
                      <small>已加入</small>
                    </div>
                  </div>
                );
              })
            ) : members.isError ? (
              <p className="quiet-note" style={{ padding: "12px 14px" }}>
                成员资料暂时读取失败。
                <button
                  type="button"
                  className="text-action"
                  onClick={() => void members.refetch()}
                >
                  重试
                </button>
              </p>
            ) : (
              <p className="quiet-note" style={{ padding: "12px 14px" }}>
                成员资料加载中…
              </p>
            )}
            {space.pairing_locked && (
              <p className="quiet-note">原关系已结束，历史记录仍保留。请新建空间邀请其他人。</p>
            )}
            {needsInvite && (
              <FeatureRow
                to={"/spaces/" + id + "/invite"}
                icon="custom"
                title="邀请对方加入"
                description="生成 24 小时一次性邀请链接"
              />
            )}
          </div>

          <div className="section-heading">
            <h2>空间主题</h2>
          </div>
          <div className="d1-surface-card">
            <fieldset
              className="theme-options"
              style={{ margin: 0, border: 0, padding: 0 }}
            >
              <legend>空间配色 · 仅保存于当前账号的此设备</legend>
              {Object.entries(themes).map(([value, label]) => (
                <button
                  type="button"
                  key={value}
                  aria-pressed={theme === value}
                  className={"theme-swatch theme-" + value}
                  onClick={() => setFailed(!setTheme(value as Theme))}
                >
                  <i aria-hidden="true" />
                  {label}
                  {theme === value && (
                    <Icon name="check" size={16} aria-hidden="true" />
                  )}
                </button>
              ))}
            </fieldset>
            {failed && <p role="alert">当前浏览器无法保存配色。</p>}
          </div>

          <div className="section-heading">
            <h2>成员与隐私</h2>
          </div>
          <div className="d1-group">
            {!isCompanion && (
              <label className="permission-row">
                <span>
                  <strong>关系建议</strong>
                  <small>结合此空间的情绪记录提供建议</small>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  aria-label="此空间的关系建议"
                  checked={adviceOn}
                  disabled={adviceBusy || advice.isLoading || advice.isError}
                  onChange={(e) => void toggleAdvice(e.target.checked)}
                />
              </label>
            )}
            <FeatureRow
              to="/settings/ai"
              icon="lock"
              title="授权设置"
              description="私人分析与关系建议分别管理"
            />
          </div>
          {advice.isError && <button onClick={() => void advice.refetch()}>建议设置读取失败，点击重试</button>}
          {adviceError && <p role="alert">{adviceError}</p>}
          {!isCompanion && <Leave id={id} />}
        </>
      )}
      {renameOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            className="calendar-modal-backdrop"
            role="presentation"
            onPointerDown={(e) => {
              renameBackdropDownRef.current = e.target === e.currentTarget;
            }}
            onClick={(e) => {
              if (
                e.target === e.currentTarget &&
                renameBackdropDownRef.current &&
                !nameBusy
              ) {
                renameBackdropDownRef.current = false;
                setRenameOpen(false);
              }
            }}
          >
            <div
              className="calendar-modal d1-rename-modal"
              role="dialog"
              aria-modal="true"
              aria-labelledby="space-rename-title"
            >
              <header className="calendar-modal-head">
                <h3 id="space-rename-title">修改空间名称</h3>
                <button
                  type="button"
                  className="calendar-modal-close"
                  aria-label="关闭修改名称"
                  disabled={nameBusy}
                  onClick={() => setRenameOpen(false)}
                >
                  ×
                </button>
              </header>
              <form
                className="d1-rename-form"
                onSubmit={async (e) => {
                  e.preventDefault();
                  const trimmed = name.trim();
                  if (!trimmed || trimmed === space.name) {
                    setRenameOpen(false);
                    return;
                  }
                  setNameBusy(true);
                  setNameError(false);
                  try {
                    await renameRelationship(id, trimmed);
                    setRenameOpen(false);
                    void queryClient.invalidateQueries({ queryKey: ["spaces"] });
                  } catch {
                    setNameError(true);
                  } finally {
                    setNameBusy(false);
                  }
                }}
              >
                <input
                  value={name}
                  maxLength={40}
                  required
                  autoFocus
                  placeholder="给这个空间起个名字"
                  aria-label="空间名称"
                  onChange={(e) => setName(e.target.value)}
                />
                {nameError && <p role="alert">空间改名失败，请重试。</p>}
                <div className="d1-agreement-detail-actions">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={nameBusy}
                    onClick={() => setRenameOpen(false)}
                  >
                    取消
                  </Button>
                  <Button
                    type="submit"
                    disabled={
                      nameBusy ||
                      !name.trim() ||
                      name.trim() === space.name
                    }
                  >
                    {nameBusy ? "保存中…" : "保存"}
                  </Button>
                </div>
              </form>
            </div>
          </div>,
          document.body,
        )}
      <AvatarLightbox
        target={previewAvatar}
        onClose={() => setPreviewAvatar(null)}
      />
    </div>
  );
}
