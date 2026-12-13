import { useEffect, useState } from "react";
import { Icon } from "../../components/ui/icons";
type Theme = "light" | "dark";
export function ThemeSetting() {
  const [dark, setDark] = useState(() =>
    document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches,
  );
  const [error, setError] = useState("");
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
  }, [dark]);
  return (
    <>
      <div className="theme-setting">
        <label className="theme-setting-row prototype-feature">
          <span className="feature-figure" aria-hidden="true">
            <Icon name={dark ? "moon" : "sun"} size={22} />
          </span>
          <span>
            <strong>夜间模式</strong>
            <small>
              {dark ? "已经为夜晚调暗了光线" : "为夜晚留一点柔和的光"}
            </small>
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
  try {
    const value = localStorage.getItem("zhijian-appearance") as Theme | null;
    if (value === "light" || value === "dark")
      document.documentElement.dataset.theme = value;
  } catch {
    // Storage can be unavailable in private browsing.
  }
}
