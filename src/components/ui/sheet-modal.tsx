import { useEffect, useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

export type SheetModalVariant = "sheet" | "center";

export type SheetModalProps = {
  open: boolean;
  onClose: () => void;
  /**
   * - "sheet": 移动端 (<=700px) 贴边全宽底抽屉（曲屏无割裂），桌面端居中浮层
   * - "center": 全端居中紧凑浮层（适合日历筛选、表情选择等）
   */
  variant?: SheetModalVariant;
  /** 处理中时锁定关闭操作（阻止点击遮罩、Esc 及关闭按钮退出） */
  busy?: boolean;
  /** 默认头部标题（自动绑定 aria-labelledby） */
  title?: ReactNode;
  /** 默认头部副标题 */
  subtitle?: ReactNode;
  /** 默认头部右侧、关闭按钮前的扩展操作 */
  headerActions?: ReactNode;
  /** 完全自定义头部（传入时替代默认标题与关闭按钮行） */
  customHeader?: ReactNode;
  /** 隐藏默认关闭按钮 */
  hideClose?: boolean;
  /** 关闭按钮无障碍文案 */
  closeLabel?: string;
  /** 未传 title 时的无障碍对话框名称 */
  ariaLabel?: string;
  /** 可选固定标题 ID */
  titleId?: string;
  /** 固定底部操作栏（不随主体内容滚动） */
  footer?: ReactNode;
  /** 附加到弹窗面板的自定义类名 */
  className?: string;
  /** 附加到遮罩层的自定义类名 */
  backdropClassName?: string;
  /** 附加到内容滚动区的自定义类名 */
  bodyClassName?: string;
  children: ReactNode;
};

/**
 * 全站统一弹窗 / 移动端全宽底抽屉基座组件：
 * - 统一 Portal 挂载、强模糊磨砂遮罩、点击遮罩退出（含按压起点校验防误关）、Esc 退出；
 * - 彻底隔离各业务页样式顺序，确保移动端 <=700px 下底抽屉左右与底部 0 缝隙铺满。
 */
export function SheetModal({
  open,
  onClose,
  variant = "sheet",
  busy = false,
  title,
  subtitle,
  headerActions,
  customHeader,
  hideClose = false,
  closeLabel = "关闭",
  ariaLabel,
  titleId,
  footer,
  className = "",
  backdropClassName = "",
  bodyClassName = "",
  children,
}: SheetModalProps) {
  const autoId = useId();
  const headingId = titleId ?? `d1-sheet-title-${autoId}`;
  const backdropDownRef = useRef(false);
  const panelRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useLayoutEffect(() => {
    const panel = panelRef.current;
    if (!open || !panel) return;
    // React may already have focused an explicit autoFocus child.
    if (!panel.contains(document.activeElement)) {
      if (document.activeElement instanceof HTMLElement)
        openerRef.current = document.activeElement;
      panel.focus({ preventScroll: true });
    }
    return () => {
      const opener = openerRef.current;
      openerRef.current = null;
      if (
        opener?.isConnected &&
        (panel.contains(document.activeElement) || document.activeElement === document.body)
      )
        opener.focus({ preventScroll: true });
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    backdropDownRef.current = false;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || (e.key !== "Escape" && e.key !== "Tab")) return;
      const panel = panelRef.current;
      const sheets = document.querySelectorAll(".d1-sheet-panel");
      if (!panel || sheets[sheets.length - 1] !== panel || document.querySelector("dialog[open]"))
        return;
      if (e.key === "Escape") {
        e.preventDefault();
        if (!busy) onCloseRef.current();
        return;
      }
      const stops = Array.from(panel.querySelectorAll<HTMLElement>(
        "a[href], button, input, select, textarea, [tabindex], [contenteditable=true]",
      )).filter((node) =>
        node.tabIndex >= 0 && !node.matches(":disabled") && !node.closest("[inert]") &&
        node.getClientRects().length && getComputedStyle(node).visibility !== "hidden",
      );
      const first = stops[0], last = stops.at(-1);
      const active = document.activeElement;
      if (!first || !panel.contains(active) || active === panel || active === (e.shiftKey ? first : last)) {
        e.preventDefault();
        ((e.shiftKey ? last : first) ?? panel).focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, busy]);

  if (!open || typeof document === "undefined") return null;

  const isSheet = variant === "sheet";
  const hasDefaultHeader =
    !customHeader && (title !== undefined || headerActions !== undefined || !hideClose);

  return createPortal(
    <div
      className={`d1-sheet-backdrop is-${variant}${backdropClassName ? ` ${backdropClassName}` : ""}`}
      role="presentation"
      onPointerDown={(e) => {
        backdropDownRef.current = e.target === e.currentTarget;
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && backdropDownRef.current && !busy) {
          backdropDownRef.current = false;
          onClose();
        }
      }}
    >
      <div
        className={`d1-sheet-panel is-${variant}${className ? ` ${className}` : ""}`}
        ref={panelRef}
        tabIndex={-1}
        onFocusCapture={(event) => {
          // Capture the opener when autoFocus moves focus before the layout effect.
          if (!openerRef.current && event.relatedTarget instanceof HTMLElement &&
              !event.currentTarget.contains(event.relatedTarget))
            openerRef.current = event.relatedTarget;
        }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title !== undefined ? headingId : undefined}
        aria-label={title === undefined ? ariaLabel : undefined}
        aria-busy={busy || undefined}
      >
        {isSheet && <div className="d1-sheet-grabber" aria-hidden="true" />}

        {customHeader ??
          (hasDefaultHeader && (
            <header className="d1-sheet-head">
              <div className="d1-sheet-head-copy">
                {title !== undefined && (
                  <h2 id={headingId} className="d1-sheet-title">
                    {title}
                  </h2>
                )}
                {subtitle !== undefined && (
                  <p className="d1-sheet-subtitle">{subtitle}</p>
                )}
              </div>
              <div className="d1-sheet-head-actions">
                {headerActions}
                {!hideClose && (
                  <button
                    type="button"
                    className="d1-sheet-close"
                    disabled={busy}
                    aria-label={closeLabel}
                    onClick={onClose}
                  >
                    <svg
                      viewBox="0 0 24 24"
                      width="15"
                      height="15"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.1"
                      strokeLinecap="round"
                      aria-hidden="true"
                    >
                      <path d="M18 6 6 18M6 6l12 12" />
                    </svg>
                  </button>
                )}
              </div>
            </header>
          ))}

        {isSheet || footer ? (
          <div
            className={`d1-sheet-body${bodyClassName ? ` ${bodyClassName}` : ""}`}
          >
            {children}
          </div>
        ) : (
          children
        )}

        {footer && <div className="d1-sheet-footer">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
