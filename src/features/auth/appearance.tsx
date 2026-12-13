import { useEffect, useState } from "react";
import { Icon } from "../../components/ui/icons";
import { syncNativeStatusBar } from "../../lib/native-ux";
type Theme = "light" | "dark";
/** 与 tokens.css 的 --bg 对齐：浏览器界面与 Android/iOS 原生状态栏跟随页面主题。 */
const themeColor: Record<Theme, string> = {
  light: "#f8f7f2",
  dark: "#11161f",
};
function syncThemeColor(theme: Theme) {
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute("content", themeColor[theme]);
  void syncNativeStatusBar(theme);
}
export function ThemeSetting() {
  const [dark, setDark] = useState(() =>
    document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches,
  );
  const [error, setError] = useState("");
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    syncThemeColor(dark ? "dark" : "light");
  }, [dark]);
  return (
    <>
      <div className="theme-setting">
        <label className="theme-setting-row prototype-feature">
          <span className="feature-figure" aria-hidden="true">
            <Icon name={dark ? "moon" : "sun"} size={20} />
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
              const value = e.target.checked;
              setDark(value);
              try {
                localStorage.setItem(
                  "zhijian-appearance",
                  value ? "dark" : "light",
                );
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
  let stored: Theme | null = null;
  try {
    const value = localStorage.getItem("zhijian-appearance");
    if (value === "light" || value === "dark") stored = value;
  } catch {
    /* System appearance remains available. */
  }
  const media = matchMedia("(prefers-color-scheme: dark)");
  const current = (): Theme => stored ?? (media.matches ? "dark" : "light");
  syncThemeColor(current());
  if (stored) document.documentElement.dataset.theme = stored;
  media.addEventListener("change", () => syncThemeColor(current()));
}
