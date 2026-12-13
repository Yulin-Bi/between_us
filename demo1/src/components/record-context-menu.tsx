import {
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui/icons";

export type ContextMenuTarget = {
  id: string;
  rect: { top: number; left: number; width: number; height: number };
  preview: ReactNode;
  onEdit: () => void;
  onDelete: () => void;
};

const HOLD_MS = 380;
const ANTICIPATE_MS = 110;
const MOVE_CANCEL_PX = 8;

/**
 * 可长按触发的苹果原生感记录容器：
 * - 长按 380ms（或桌面端右键）触发：记录卡片轻柔浮起并呼出毛玻璃胶囊菜单；
 * - 轻点（< 380ms）正常触发 onTap（如待办勾选），纵向滚动自动取消长按，互不冲突。
 */
export function LongPressCard({
  onLongPress,
  onTap,
  disabled,
  className = "",
  children,
}: {
  onLongPress: (rect: ContextMenuTarget["rect"]) => void;
  onTap?: () => void;
  disabled?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [pressing, setPressing] = useState(false);

  const stateRef = useRef<{
    x: number;
    y: number;
    id: number;
    anticipateTimer: number | null;
    holdTimer: number | null;
    triggered: boolean;
    moved: boolean;
  } | null>(null);

  const clearTimers = () => {
    const s = stateRef.current;
    if (!s) return;
    if (s.anticipateTimer !== null) {
      window.clearTimeout(s.anticipateTimer);
      s.anticipateTimer = null;
    }
    if (s.holdTimer !== null) {
      window.clearTimeout(s.holdTimer);
      s.holdTimer = null;
    }
  };

  useEffect(() => clearTimers, []);

  const triggerMenu = () => {
    const el = hostRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    setPressing(false);
    try {
      navigator.vibrate?.(12);
    } catch {
      /* ignore */
    }
    onLongPress({
      top: r.top,
      left: r.left,
      width: r.width,
      height: r.height,
    });
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (disabled) return;
    // 右键留给 onContextMenu 即时打开，避免重复
    if (e.pointerType === "mouse" && e.button !== 0) return;
    if ((e.target as HTMLElement).closest("button, a, input")) return;

    clearTimers();
    const entry = {
      x: e.clientX,
      y: e.clientY,
      id: e.pointerId,
      anticipateTimer: null as number | null,
      holdTimer: null as number | null,
      triggered: false,
      moved: false,
    };
    stateRef.current = entry;

    entry.anticipateTimer = window.setTimeout(() => {
      if (stateRef.current === entry && !entry.moved && !entry.triggered) {
        setPressing(true);
      }
    }, ANTICIPATE_MS);

    entry.holdTimer = window.setTimeout(() => {
      if (stateRef.current === entry && !entry.moved) {
        entry.triggered = true;
        triggerMenu();
      }
    }, HOLD_MS);
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const s = stateRef.current;
    if (!s || s.id !== e.pointerId || s.triggered) return;
    if (
      Math.abs(e.clientX - s.x) > MOVE_CANCEL_PX ||
      Math.abs(e.clientY - s.y) > MOVE_CANCEL_PX
    ) {
      s.moved = true;
      clearTimers();
      setPressing(false);
    }
  };

  const onPointerEnd = (e: PointerEvent<HTMLDivElement>) => {
    const s = stateRef.current;
    if (!s || s.id !== e.pointerId) return;
    const wasTriggered = s.triggered;
    const wasMoved = s.moved;
    clearTimers();
    stateRef.current = null;
    setPressing(false);
    if (!wasTriggered && !wasMoved && onTap) {
      onTap();
    }
  };

  const onContextMenu = (e: MouseEvent<HTMLDivElement>) => {
    if (disabled) return;
    e.preventDefault();
    clearTimers();
    stateRef.current = null;
    triggerMenu();
  };

  return (
    <div
      ref={hostRef}
      className={`d1-longpress-host${pressing ? " is-pressing" : ""}${className ? ` ${className}` : ""}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerEnd}
      onPointerCancel={onPointerEnd}
      onContextMenu={onContextMenu}
    >
      {children}
    </div>
  );
}

/**
 * 苹果原生风格毛玻璃长按浮层菜单（Portal 至 document.body）：
 * - 背景柔和虚化；
 * - 选中记录按原位浮起放大；
 * - 紧贴卡片下方（底部空间不足时自动翻至上方）弹出两行素雅毛玻璃选项：编辑 / 删除。
 */
export function RecordContextMenu({
  target,
  onClose,
}: {
  target: ContextMenuTarget | null;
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

  const vh = window.innerHeight || 844;
  const vw = window.innerWidth || 390;
  const estimatedPreviewH = Math.max(target.rect.height, 76);
  const menuHeight = 96;
  const gap = 10;
  const safeTop = 24;
  const safeBottom = 32;

  const placeAbove =
    target.rect.top + estimatedPreviewH + gap + menuHeight > vh - safeBottom &&
    target.rect.top - gap - menuHeight > safeTop;

  const stackTop = placeAbove
    ? Math.max(
        safeTop,
        Math.min(
          target.rect.top - gap - menuHeight,
          vh - safeBottom - estimatedPreviewH - gap - menuHeight,
        ),
      )
    : Math.max(
        safeTop,
        Math.min(
          target.rect.top,
          vh - safeBottom - estimatedPreviewH - gap - menuHeight,
        ),
      );

  const clampedLeft = Math.max(
    12,
    Math.min(target.rect.left, vw - target.rect.width - 12),
  );

  const previewNode = (
    <div className="d1-ctx-preview" aria-hidden="true">
      {target.preview}
    </div>
  );

  const menuNode = (
    <div
      className={`d1-ctx-menu${placeAbove ? " is-above" : " is-below"}`}
      role="menu"
      aria-label="记录操作"
    >
      <button
        type="button"
        role="menuitem"
        className="d1-ctx-item"
        onClick={() => {
          onClose();
          target.onEdit();
        }}
      >
        <span>编辑</span>
        <Icon name="pencil" size={16} />
      </button>
      <div className="d1-ctx-divider" aria-hidden="true" />
      <button
        type="button"
        role="menuitem"
        className="d1-ctx-item is-danger"
        onClick={() => {
          onClose();
          target.onDelete();
        }}
      >
        <span>删除</span>
        <Icon name="trash" size={16} />
      </button>
    </div>
  );

  return createPortal(
    <div
      className="d1-ctx-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <div
        className="d1-ctx-stack"
        style={{
          top: stackTop,
          left: clampedLeft,
          width: target.rect.width,
        }}
      >
        {placeAbove ? (
          <>
            {menuNode}
            {previewNode}
          </>
        ) : (
          <>
            {previewNode}
            {menuNode}
          </>
        )}
      </div>
    </div>,
    document.body,
  );
}
