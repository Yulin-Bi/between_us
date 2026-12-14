import { useState, useSyncExternalStore } from "react";
import { MoonStars, Sun } from "@phosphor-icons/react";
import { syncNativeStatusBar } from "../../lib/native-ux";
type Theme = "light" | "dark";
/** 与 tokens.css 的 --bg 对齐：浏览器界面与 Android/iOS 原生状态栏跟随页面主题。 */
const themeColor: Record<Theme, string> = {
  light: "#f8f7f2",
  dark: "#11161f",
};
let preference: Theme | null = null;
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
export function useDarkAppearance() {
  return useSyncExternalStore(
    subscribe,
    () => document.documentElement.dataset.theme === "dark",
  );
}
function applyTheme(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", themeColor[theme]);
  void syncNativeStatusBar(theme);
  listeners.forEach((listener) => listener());
}
export function ThemeSetting() {
  const dark = useDarkAppearance();
  const ThemeIcon = dark ? MoonStars : Sun;
  const [error, setError] = useState("");
  return (
    <>
      <div className="theme-setting">
        <label className="theme-setting-row prototype-feature">
          <span className="feature-figure" aria-hidden="true">
            <ThemeIcon aria-hidden="true" size={20} />
          </span>
          <span>
            <strong>夜间模式</strong>
            <small>{dark ? "已经为夜晚调暗了光线" : "为夜晚留一点柔和的光"}</small>
          </span>
          <input
            type="checkbox"
            role="switch"
            aria-label="夜间模式"
            checked={dark}
            onChange={(e) => {
              preference = e.target.checked ? "dark" : "light";
              applyTheme(preference);
              try {
                localStorage.setItem("zhijian-appearance", preference);
                setError("");
              } catch {
                setError("当前浏览器无法保存外观偏好。");
              }
            }}
          />
        </label>
      </div>
      {error && <p role="status">{error}</p>}
    </>
  );
}
export function restoreAppearance() {
  try {
    const value = localStorage.getItem("zhijian-appearance");
    if (value === "light" || value === "dark") preference = value;
  } catch {
    /* System appearance remains available. */
  }
  const media = matchMedia("(prefers-color-scheme: dark)");
  applyTheme(preference ?? (media.matches ? "dark" : "light"));
  media.addEventListener("change", () => {
    if (!preference) applyTheme(media.matches ? "dark" : "light");
  });
}
