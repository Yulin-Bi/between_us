import { useRef, useState, type ReactNode, type TouchEvent } from "react";
import { hapticSelection } from "../lib/native-ux";

const TRIGGER_PX = 54;
const MAX_PULL_PX = 76;

function isScrollAtTop(): boolean {
  return (
    typeof window !== "undefined" &&
    (window.scrollY || document.documentElement.scrollTop || 0) <= 1
  );
}

function hasOpenModal(): boolean {
  if (typeof document === "undefined") return false;
  return !!document.querySelector(
    'dialog[open], [role="dialog"][aria-modal="true"], .d1-ctx-backdrop',
  );
}

/**
 * Touch-friendly pull-to-refresh container for mobile web & Android APK lists.
 * Only activates when scrolled to the very top and dragging straight downward,
 * so horizontal carousels, swipes, and inner scroll containers remain unaffected.
 */
export function PullToRefresh({
  onRefresh,
  disabled = false,
  children,
}: {
  onRefresh: () => Promise<unknown> | void;
  disabled?: boolean;
  children: ReactNode;
}) {
  const [pullPx, setPullPx] = useState(0);
  const [refreshing, setRefreshing] = useState(false);

  const startRef = useRef<{ x: number; y: number; active: boolean; armed: boolean } | null>(
    null,
  );

  const onTouchStart = (e: TouchEvent<HTMLDivElement>) => {
    if (disabled || refreshing || e.touches.length !== 1) return;
    if (!isScrollAtTop() || hasOpenModal()) return;
    const t = e.touches[0];
    startRef.current = { x: t.clientX, y: t.clientY, active: false, armed: false };
  };

  const onTouchMove = (e: TouchEvent<HTMLDivElement>) => {
    const st = startRef.current;
    if (!st || refreshing || e.touches.length !== 1) return;
    const t = e.touches[0];
    const dx = t.clientX - st.x;
    const dy = t.clientY - st.y;

    if (!st.active) {
      if (dy < 8) {
        if (dy < -8 || Math.abs(dx) > 12) startRef.current = null;
        return;
      }
      if (Math.abs(dy) < Math.abs(dx) * 1.4 || !isScrollAtTop()) {
        startRef.current = null;
        return;
      }
      st.active = true;
    }

    if (dy <= 0) {
      setPullPx(0);
      return;
    }

    // Soft rubberband curve
    const damped = Math.min(MAX_PULL_PX, Math.round(dy * 0.44));
    if (damped >= TRIGGER_PX && !st.armed) {
      st.armed = true;
      hapticSelection();
    } else if (damped < TRIGGER_PX && st.armed) {
      st.armed = false;
    }
    setPullPx(damped);
  };

  const finishTouch = () => {
    const st = startRef.current;
    startRef.current = null;
    if (!st || !st.active) {
      setPullPx(0);
      return;
    }
    if (pullPx >= TRIGGER_PX && !refreshing) {
      setRefreshing(true);
      setPullPx(44);
      Promise.resolve(onRefresh())
        .catch(() => {})
        .finally(() => {
          window.setTimeout(() => {
            setRefreshing(false);
            setPullPx(0);
          }, 220);
        });
    } else {
      setPullPx(0);
    }
  };

  const visible = pullPx > 4 || refreshing;
  const label = refreshing
    ? "正在同步最新内容…"
    : pullPx >= TRIGGER_PX
      ? "松开即可刷新"
      : "下拉刷新";

  return (
    <div
      className="d1-ptr-wrap"
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={finishTouch}
      onTouchCancel={finishTouch}
    >
      <div
        className={`d1-ptr-indicator${visible ? " is-visible" : ""}${refreshing ? " is-refreshing" : ""}`}
        style={{
          height: visible ? `${Math.max(0, pullPx)}px` : "0px",
          opacity: visible ? Math.min(1, pullPx / 36) : 0,
        }}
        aria-live="polite"
      >
        <span className="d1-ptr-pill">
          <span className="d1-ptr-dot" aria-hidden="true" />
          <span>{label}</span>
        </span>
      </div>
      {children}
    </div>
  );
}
