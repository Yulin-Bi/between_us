import { useEffect, useRef, type ReactNode } from "react";
/** 折射不利于文字可读性；保留高斯模糊与安全区支持。 */
export function GlassDock({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const refresh = () => {
      document.documentElement.style.setProperty(
        "--dock-height",
        `${node.getBoundingClientRect().height}px`,
      );
    };
    const observer = new ResizeObserver(refresh);
    observer.observe(node);
    refresh();
    return () => observer.disconnect();
  }, []);
  return (
    <nav
      ref={ref}
      aria-label="空间导航"
      data-lg-role="dock"
      className="app-dock glass-dock-v18"
    >
      {children}
    </nav>
  );
}
