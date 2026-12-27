import { useEffect } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui/icons";
import { fullAvatar } from "./avatar-image";

export interface AvatarPreviewTarget {
  src: string;
  label?: string;
  subtitle?: string;
}

/** 点击任意圆形白底头像后的高清放大预览弹窗 */
export function AvatarLightbox({
  target,
  onClose,
}: {
  target: AvatarPreviewTarget | null;
  onClose: () => void;
}) {
  useEffect(() => {
    if (!target) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [target, onClose]);

  if (!target || typeof document === "undefined") return null;

  return createPortal(
    <div
      className="d1-avatar-lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={target.label ? `${target.label}的头像` : "查看头像大图"}
      onClick={onClose}
    >
      <div
        className="d1-avatar-lightbox-card"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          className="d1-avatar-lightbox-close"
          aria-label="关闭头像预览"
          onClick={onClose}
        >
          <Icon name="close" size={18} />
        </button>
        <div className="d1-avatar-lightbox-circle">
          <img src={fullAvatar(target.src)} alt={target.label ?? "头像大图"} />
        </div>
        {target.label && (
          <strong className="d1-avatar-lightbox-name">{target.label}</strong>
        )}
        {target.subtitle && (
          <span className="d1-avatar-lightbox-sub">{target.subtitle}</span>
        )}
      </div>
    </div>,
    document.body,
  );
}
