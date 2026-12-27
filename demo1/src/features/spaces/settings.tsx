import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import { PageIntro, FeatureRow } from "../../components/prototype";
import { Button } from "../../components/ui/button";
import { Icon } from "../../components/ui/icons";
import { useSpaces } from "./service";
import { Invite } from "./invite";
import { themes, useRelationshipTheme, type Theme } from "./theme";
import { kinds } from "../../lib/domain";
import { Loading } from "../../components/ui/loading";
import { useProfile } from "../auth/profile";
import { avatarCatalog } from "../auth/avatar-catalog";
import { spacePeer } from "./relationship-cover";
import {
  AvatarLightbox,
  type AvatarPreviewTarget,
} from "../../components/avatar-lightbox";

export function SpaceSettings({ invite = false }: { invite?: boolean }) {
  const { id = "" } = useParams();
  const { spaces, loading, error } = useSpaces();
  const space = spaces.find((item) => item.id === id);
  const { theme, setTheme } = useRelationshipTheme(id, space?.type ?? "custom");
  const myProfile = useProfile().data;
  const [failed, setFailed] = useState(false);
  const [previewAvatar, setPreviewAvatar] =
    useState<AvatarPreviewTarget | null>(null);
  const [customName, setCustomName] = useState<string | null>(null);
  const [renameOpen, setRenameOpen] = useState(false);
  const [draftName, setDraftName] = useState("");
  const renameBackdropDownRef = useRef(false);

  useEffect(() => {
    if (!renameOpen) return;
    renameBackdropDownRef.current = false;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setRenameOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [renameOpen]);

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

  const peer = spacePeer(id);

  const displayName = customName ?? space.name;

  return (
    <div className="space-settings">
      <PageIntro
        title={invite ? "邀请加入" : "空间设置"}
        description=""
        to={"/spaces/" + id}
        back={displayName}
      />
      {invite ? (
        <div className="d1-surface-card invitation-card">
          <span className="pill">{kinds[space.type]}</span>
          <h2 className="d1-editorial-title">邀请加入「{displayName}」</h2>
          <Invite id={id} />
        </div>
      ) : (
        <>
          <div className="section-heading">
            <h2>空间信息</h2>
          </div>
          <button
            type="button"
            className="d1-space-card d1-space-preview-trigger"
            aria-label={`空间「${displayName}」，点击修改空间名称`}
            onClick={() => {
              setDraftName(displayName);
              setRenameOpen(true);
            }}
          >
            <div
              className={`d1-space-hero theme-${theme}`}
              style={{ minHeight: 98 }}
            >
              <div className="d1-space-copy">
                <span className="d1-space-kind">{kinds[space.type]}</span>
                <h2 className="d1-space-name">{displayName}</h2>
              </div>
              <span className="d1-space-preview-edit" aria-hidden="true">
                <Icon name="pencil" size={14} />
                <span>改名</span>
              </span>
            </div>
          </button>

          <div className="section-heading">
            <h2>空间成员</h2>
            <small>{peer ? "2 / 2" : "1 / 2"}</small>
          </div>
          <div className="d1-group">
            <div className="d1-member-row">
              <button
                type="button"
                className="d1-plaza-avatar d1-avatar-zoom-trigger"
                aria-label={`查看${myProfile?.nickname ?? "知间朋友"}的头像`}
                onClick={() =>
                  setPreviewAvatar({
                    src: avatarCatalog[myProfile?.avatar ?? 0],
                    label: myProfile?.nickname ?? "知间朋友",
                  })
                }
              >
                <img
                  src={avatarCatalog[myProfile?.avatar ?? 0]}
                  alt=""
                  width={38}
                  height={38}
                />
              </button>
              <div>
                <strong>{myProfile?.nickname ?? "知间朋友"}（我）</strong>
                <small>已加入</small>
              </div>
            </div>
            {peer ? (
              <div className="d1-member-row">
                <button
                  type="button"
                  className="d1-plaza-avatar d1-avatar-zoom-trigger"
                  aria-label={`查看${peer.name}的头像`}
                  onClick={() =>
                    setPreviewAvatar({
                      src: avatarCatalog[peer.avatar],
                      label: peer.name,
                    })
                  }
                >
                  <img
                    src={avatarCatalog[peer.avatar]}
                    alt=""
                    width={38}
                    height={38}
                  />
                </button>
                <div>
                  <strong>{peer.name}</strong>
                  <small>已加入</small>
                </div>
              </div>
            ) : (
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
              <legend>空间配色 · 仅保存于当前设备</legend>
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
                  {theme === value ? " ✓" : ""}
                </button>
              ))}
            </fieldset>
            {failed && <p role="alert">当前浏览器无法保存配色。</p>}
          </div>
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
                renameBackdropDownRef.current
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
                  onClick={() => setRenameOpen(false)}
                >
                  ×
                </button>
              </header>
              <form
                className="d1-rename-form"
                onSubmit={(e) => {
                  e.preventDefault();
                  const trimmed = draftName.trim();
                  if (trimmed) setCustomName(trimmed);
                  setRenameOpen(false);
                }}
              >
                <input
                  value={draftName}
                  maxLength={40}
                  required
                  autoFocus
                  placeholder="给这个空间起个名字"
                  aria-label="空间名称"
                  onChange={(e) => setDraftName(e.target.value)}
                />
                <div className="d1-agreement-detail-actions">
                  <Button
                    type="button"
                    variant="outline"
                    onClick={() => setRenameOpen(false)}
                  >
                    取消
                  </Button>
                  <Button
                    type="submit"
                    disabled={
                      !draftName.trim() || draftName.trim() === displayName
                    }
                  >
                    保存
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
